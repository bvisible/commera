# //// Neoffice — added file (no upstream equivalent)
"""An item of the ERP goes on sale: it gets its Website Item, and its product on the shop's screens.

`make_website_item` came from the webshop on 2026-12-24 (its doctype/website_item/website_item.py), whose web method of the
same name calls this one. It stays there as a method of its own, not a name of this one: on a site where Commera sleeps,
a method that lives in Commera answers no web call (dormant.hide_methods)."""

import json

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils import cstr

# What a Website Item takes over from its Item.
COPIED_FIELDS = (
	"item_code",
	"item_name",
	"item_group",
	"stock_uom",
	"brand",
	"has_variants",
	"variant_of",
	"description",
)
IMAGE_EXTENSIONS = (".png", ".jpg", ".jpeg", ".gif", ".webp", ".svg")
CONFIGURATOR = "Style Attribute Configurator"
SITES_FIELD = "neo_website_profiles"


def make_website_item(doc: str | dict | Document, save: bool = True):
	"""The Website Item of an Item (the document, its fields, or their JSON). Saved, answers [name, title]; `save` off, the
	document as it stands, for a caller that sets more before the insert."""
	if not doc:
		return None
	if isinstance(doc, str):
		doc = json.loads(doc)
	# As text: a JSON body could otherwise pass a filter operator to the reads below.
	item_code = cstr(doc.get("item_code"))
	if frappe.db.exists("Website Item", {"item_code": item_code}):
		frappe.throw(
			_("Website Item already exists against {0}").format(frappe.bold(item_code)),
			title=_("Already Published"),
		)

	website_item = frappe.new_doc("Website Item")
	website_item.web_item_name = doc.get("item_name")
	# Read without a right on the stock: whoever publishes from a server path may hold none, and nothing of it is answered.
	if stocked := stock_by_warehouse(item_code):
		website_item.website_warehouse = stocked[0].warehouse
	website_item.update({field: doc.get(field) for field in COPIED_FIELDS})
	if doc.get("image") and not frappe.flags.in_migrate:
		website_item.website_image = doc.get("image")
	if slideshow := make_slideshow(doc, item_code):
		website_item.slideshow = slideshow

	if not save:
		return website_item
	website_item.save()
	return [website_item.name, website_item.web_item_name]


def stock_by_warehouse(item_code: str) -> list:
	"""The warehouses holding the item, the fullest first."""
	return frappe.get_all(
		"Bin",
		filters={"item_code": item_code, "actual_qty": [">", 0]},
		fields=["warehouse", "actual_qty"],
		order_by="actual_qty desc",
	)


def get_item_images(doc, item_code: str) -> list[str]:
	"""The item's own image first, then the public images attached to it."""
	attached = frappe.get_all(
		"File",
		filters={"attached_to_doctype": "Item", "attached_to_name": item_code, "is_private": 0},
		pluck="file_url",
	)
	images = [doc.get("image"), *(url for url in attached if cstr(url).lower().endswith(IMAGE_EXTENSIONS))]
	return list(dict.fromkeys(filter(None, images)))


def make_slideshow(doc, item_code: str) -> str | None:
	"""The slideshow of an item with several images, made again when it is there. A failure never stops the publication."""
	said_before = list(frappe.local.message_log)
	try:
		images = get_item_images(doc, item_code)
		if len(images) < 2:
			return None
		name = f"item-{item_code}-slideshow"
		if frappe.db.exists("Website Slideshow", name):
			slideshow = frappe.get_doc("Website Slideshow", name)
		else:
			slideshow = frappe.new_doc("Website Slideshow")
			slideshow.slideshow_name = name
		words = {"heading": doc.get("item_name"), "description": doc.get("description")}
		slideshow.set(
			"slideshow_items",
			[{"image": image, **(words if position == 0 else {})} for position, image in enumerate(images)],
		)
		# Whoever puts an item online holds the right on Website Items, asked by the caller, and often none on slideshows.
		slideshow.save(ignore_permissions=True)
		return slideshow.name
	except Exception:
		# The item goes online all the same: a refusal on the screen would say the contrary.
		frappe.local.message_log = said_before
		frappe.log_error("Website Item: its slideshow was not made", f"{item_code}\n{frappe.get_traceback()}")
		return None


def put_item_online(item_code: str, sites: list | None = None) -> dict:
	"""The gesture of the Item form: the product exists on the shop's screens, its Website Items too, and the one asked for
	is ticked. The rules of the publish button apply: a product that may not go online stays a draft, and the person is told
	why. `sites`: the shops the person chose, [] for all of them, None when nothing was asked."""
	from commera.webshop_catalog import website_items

	item = frappe.get_doc("Item", item_code)
	item.check_permission("read")
	name = frappe.db.get_value("Website Item", {"item_code": item.name})
	if name:
		frappe.has_permission("Website Item", "write", doc=name, throw=True)
	else:
		frappe.has_permission("Website Item", "create", throw=True)

	product = item.variant_of or item.name
	refuse_unsellable({item.name, product})
	is_new = not frappe.db.exists(CONFIGURATOR, {"item_template": product})
	if is_new:
		add_product(product)
	website_items.ensure_website_items(product)

	website_item = frappe.get_doc("Website Item", {"item_code": item.name})
	if website_item.published and is_new:
		# Ticked before its product had a page: ticked anew, the pages just made follow.
		website_item.db_set("published", 0)
	if not website_item.published:
		siblings_off = get_siblings_off(item.name, product)
		keep_to_sites(website_item, product, sites)
		website_item.published = 1
		# The right was asked above; on_update publishes the pages (website_items.apply_publication).
		website_item.flags.ignore_permissions = True
		website_item.save()
		# A page going online ticks every variant it sells: only the one asked for was put online.
		if siblings_off:
			frappe.db.set_value("Website Item", {"name": ["in", siblings_off]}, "published", 0)
		say_if_sold_elsewhere(product, sites)
	return get_shop_place(item.name)


def refuse_unsellable(item_codes: set) -> None:
	"""The publish rules read the pages, not the items: a disabled item that has its pages would go back online."""
	rows = frappe.get_all(
		"Item", filters={"name": ["in", list(item_codes)]}, fields=["disabled", "is_sales_item"]
	)
	if any(row.disabled or not row.is_sales_item for row in rows):
		frappe.throw(_("It is disabled, or is not an item you sell."), title=_("Not published"))


def get_siblings_off(item_code: str, product: str) -> list:
	"""The Website Items of the product's other variants that are not online; none to keep off when the whole product goes."""
	if item_code == product:
		return []
	others = frappe.get_all("Item", filters={"variant_of": product, "name": ["!=", item_code]}, pluck="name")
	filters = {"item_code": ["in", others or [""]], "published": 0}
	return frappe.get_all("Website Item", filters=filters, pluck="name")


def keep_to_sites(website_item, product: str, sites: list | None) -> None:
	"""The shops chosen, on the Website Item about to be saved. The product's own says it too while it is not online: a
	product that names no shop is sold in all of them (shop_listing.get_listed_shops)."""
	if sites is None or not website_item.meta.has_field(SITES_FIELD):
		return
	rows = [{"website_profile": site} for site in sites]
	website_item.set(SITES_FIELD, rows)
	filters = {"item_code": product, "published": 0}
	if website_item.item_code != product and (name := frappe.db.get_value("Website Item", filters)):
		of_product = frappe.get_doc("Website Item", name)
		of_product.set(SITES_FIELD, rows)
		of_product.flags.ignore_permissions = True
		of_product.save()


def say_if_sold_elsewhere(product: str, sites: list | None) -> None:
	"""A variant joins a product already online: the shops are the product's, not the ones chosen for the variant."""
	from commera.webshop_catalog import shop_listing

	if sites and shop_listing.has_source() and sorted(sites) != shop_listing.get_page_shops(product):
		frappe.msgprint(
			_("This product is already on sale: its variants are sold on the same sites as the product."),
			indicator="orange",
		)


def get_sites_to_choose() -> list:
	"""The shops the person chooses among; none with a single one, or where a Website Item names no shop."""
	from commera import shop_catalogue
	from commera.webshop_catalog import shop_listing

	if not shop_listing.has_source():
		return []
	sites = [
		{"name": row.name, "title": row.title, "is_default": row.is_default}
		for row in shop_catalogue.get_shops()
		if row.enabled
	]
	return sites if len(sites) > 1 else []


def add_product(product: str) -> None:
	"""The product of an item, as a draft, made as the importer makes it. Under the shop's own authority, like the follow of
	a saved Website Item (follow.follow_website_item): who may publish an item may hold no right on the shop's pages."""
	from commera.importers import erpnext_items as erpnext_import
	from commera.webshop_catalog.stock import as_administrator

	erpnext_import.check_import_settings()
	if reason := get_refusal(product):
		frappe.throw(reason, title=_("Not published"))
	with as_administrator():
		make_product(product)


def get_refusal(product: str) -> str | None:
	"""Why the importer would leave this item aside, or None."""
	from commera.importers import erpnext_items as erpnext_import

	importable, skipped = erpnext_import.get_importable_items(product)
	if any(row.item_code == product for row in importable):
		return None
	reasons = [row["reason"] for row in skipped if row["item_code"] == product]
	return reasons[0] if reasons else _("It is disabled, or is not an item you sell.")


def make_product(product: str) -> None:
	"""The importer's own steps (erpnext_import.import_batch) for one item, at once and without an import's log."""
	from commera.importers import erpnext_items as importer

	importer.ensure_attribute_exists(importer.DEFAULT_OPTION_ATTRIBUTE, importer.DEFAULT_OPTION_VALUE, "STD")
	plans = importer.plan_products([product])
	created = [(plan, importer.add_product(plan)) for plan in plans]
	importer.add_option_images(created)
	importer.add_first_collections(plans)
	importer.add_to_item_group_collections(created)


def tell_the_form(doc, method=None) -> None:
	"""Item onload: whether the shop sells it, read on its Website Item. The Item itself holds nothing of the shop."""
	online = {"item_code": doc.name, "published": 1}
	doc.set_onload("is_online", bool(frappe.db.exists("Website Item", online)))


def get_shop_place(item_code: str) -> dict:
	"""Where the item is in the shop: its Website Item, and its product's screen for who may open it."""
	from commera.platform.roles import is_commera_admin

	product = frappe.db.get_value("Item", item_code, "variant_of") or item_code
	has_screen = is_commera_admin() and frappe.db.exists(CONFIGURATOR, {"item_template": product})
	return {
		"website_item": frappe.db.get_value("Website Item", {"item_code": item_code}),
		"product": product if has_screen else None,
	}
