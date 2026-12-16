# //// Neoffice — added file (no upstream equivalent)
"""Every product of the store has its Website Item, as in the ERP (the cart refuses an item without one), and the
publish switch and the `published` flag are one thing, whichever side is ticked."""

import frappe
from frappe import _
from frappe.utils import cint, create_batch

from commera.utils import IN_CLAUSE_CHUNK_SIZE

# The imports of the publish rules are inside the functions: the admin API, which creates the products, imports this
# module, and those rules import the admin API.
PAGE = "Style Attribute Variant"
# What a Website Item can say about its product on its own. An empty one, as made here, replaces nothing.
OWN_CONTENT_FIELDS = (
	"website_image",
	"slideshow",
	"short_description",
	"web_long_description",
	"website_content",
	"neoffice_video_url",
	"seo_title",
	"seo_description",
)
OWN_CONTENT_TABLES = ("videos", "tabs", "offers", "website_specifications")
# What the webshop's make_website_item copies from the Item.
WEBSITE_ITEM_SOURCES = (
	"item_code",
	"item_name",
	"item_group",
	"stock_uom",
	"brand",
	"has_variants",
	"variant_of",
	"description",
	"image",
)


def has_website_items() -> bool:
	"""Whether the webshop app, which owns the Website Item, is on this site."""
	return bool(frappe.db.exists("DocType", "Website Item"))


def ensure_website_items(product: str) -> list:
	"""A Website Item, not online yet, for the product and for each of its variants that has none."""
	if not has_website_items():
		return []
	codes = [product, *frappe.get_all("Item", filters={"variant_of": product}, pluck="name", order_by="name")]
	have = set()
	for chunk in create_batch(codes, IN_CLAUSE_CHUNK_SIZE):
		have.update(frappe.get_all("Website Item", filters={"item_code": ["in", chunk]}, pluck="item_code"))
	missing = [code for code in codes if code not in have]
	if not missing:
		return []

	from webshop.webshop.doctype.website_item.website_item import make_website_item

	sources = frappe.get_all("Item", filters={"name": ["in", missing]}, fields=list(WEBSITE_ITEM_SOURCES))
	made = []
	for source in sources:
		website_item = make_website_item(source, save=False)
		# The field defaults to 1: the product is a draft until the seller publishes it.
		website_item.published = 0
		# Who may create the Item may give it its Website Item; a shop role need not hold rights on the latter.
		website_item.insert(ignore_permissions=True)
		made.append(website_item.name)
	return made


def get_product_code(item_code: str) -> str:
	"""The product an item belongs to: the template of a variant, else the item itself."""
	return frappe.db.get_value("Item", item_code, "variant_of") or item_code


def sync_published(page_names: list) -> None:
	"""Tick or untick the Website Items behind these pages, as the pages are now: the product's own is online while
	any page is, a variant's while its page is. Written without a save, so the shop does not rebuild for it."""
	if not page_names or not has_website_items():
		return
	products = set(
		frappe.get_all(PAGE, filters={"name": ["in", page_names]}, pluck="item_style", distinct=True)
	)
	for product in filter(None, products):
		pages = dict(
			frappe.get_all(
				PAGE, filters={"item_style": product}, fields=["name", "is_published"], as_list=True
			)
		)
		online = {product: any(pages.values())}
		for row in frappe.get_all(
			"Color Size Item",
			filters={"parent": ["in", list(pages)], "parenttype": PAGE},
			fields=["parent", "item_code"],
		):
			if row.item_code and row.item_code != product:
				online[row.item_code] = online.get(row.item_code) or bool(pages[row.parent])
		for website_item in frappe.get_all(
			"Website Item",
			filters={"item_code": ["in", list(online)]},
			fields=["name", "item_code", "published"],
		):
			wanted = cint(online[website_item.item_code])
			if website_item.published != wanted:
				frappe.db.set_value("Website Item", website_item.name, "published", wanted)


def take_offline(item_codes: list) -> None:
	"""Untick the Website Items of variants the product no longer sells."""
	if not item_codes or not has_website_items():
		return
	for chunk in create_batch(item_codes, IN_CLAUSE_CHUNK_SIZE):
		frappe.db.set_value("Website Item", {"item_code": ["in", chunk]}, "published", 0)


def on_page_update(doc, method=None) -> None:
	"""A page saved online or taken off, from the store's screens or the ERP form."""
	before = doc.get_doc_before_save()
	was_published = cint(before.is_published) if before else 0
	if cint(doc.is_published) != was_published:
		sync_published([doc.name])


def apply_publication(website_item) -> None:
	"""The `published` flag changed on a Website Item: the pages of its product follow it, under the rules of the
	publish button. A product that may not go online is unticked again, and the person is told why."""
	before = website_item.get_doc_before_save()
	published = cint(website_item.published)
	if published == (cint(before.published) if before else 0):
		return

	product = get_product_code(website_item.item_code)
	pages = frappe.get_all(PAGE, filters={"item_style": product}, pluck="name")
	if not pages:
		return
	if website_item.item_code != product:
		pages = get_pages_selling(pages, website_item.item_code, keep_if_another_is_online=not published)
	if not pages:
		return

	from commera.api.admin.catalog import get_publish_blockers
	from commera.commera_ecommerce.doctype.bulk_publish_variants.bulk_publish_variants import publish_variants

	publish_variants(published, names=pages)
	if published:
		blocked = {name: reasons for name, reasons in get_publish_blockers(pages).items() if reasons}
		if len(blocked) == len(pages):
			website_item.db_set("published", 0)
		if blocked:
			frappe.msgprint(
				_("The store keeps this product offline: {0}").format(
					", ".join(sorted({reason for reasons in blocked.values() for reason in reasons}))
				),
				title=_("Not published"),
				indicator="orange",
			)
	sync_published(pages)


def get_pages_selling(pages: list, item_code: str, keep_if_another_is_online: bool) -> list:
	"""The pages that sell this variant; when it goes off, a page stays while another of its variants is online."""
	selling = frappe.get_all(
		"Color Size Item",
		filters={"parent": ["in", pages], "parenttype": PAGE, "item_code": item_code},
		pluck="parent",
	)
	if not keep_if_another_is_online or not selling:
		return selling
	others = frappe.get_all(
		"Color Size Item",
		filters={"parent": ["in", selling], "parenttype": PAGE, "item_code": ["!=", item_code]},
		fields=["parent", "item_code"],
	)
	online = (
		set(
			frappe.get_all(
				"Website Item",
				filters={"item_code": ["in", [row.item_code for row in others]], "published": 1},
				pluck="item_code",
			)
		)
		if others
		else set()
	)
	kept = {row.parent for row in others if row.item_code in online}
	return [page for page in selling if page not in kept]


def has_own_content(name: str) -> bool:
	"""Whether this Website Item says something that replaces what is set on the store's screens."""
	website_item = frappe.get_doc("Website Item", name)
	if any(website_item.get(field) for field in OWN_CONTENT_FIELDS):
		return True
	if any(website_item.get(table) for table in OWN_CONTENT_TABLES):
		return True
	description = frappe.db.get_value("Item", website_item.item_code, "description")
	return bool(website_item.description) and website_item.description != description


def copy_to_website_item(item_code: str, before: dict, after: dict) -> None:
	"""A title, description or category changed on the item reaches the fields of its Website Item that were still
	the item's own copy; what someone wrote on the Website Item stays."""
	if not has_website_items():
		return
	name = frappe.db.get_value("Website Item", {"item_code": item_code})
	if not name:
		return
	website_item = frappe.db.get_value(
		"Website Item", name, ["web_item_name", "item_name", "description", "item_group"], as_dict=True
	)
	values = {}
	for target, source in (
		("web_item_name", "item_name"),
		("item_name", "item_name"),
		("description", "description"),
		("item_group", "item_group"),
	):
		if before[source] != after[source] and website_item[target] == before[source]:
			values[target] = after[source]
	if values:
		frappe.db.set_value("Website Item", name, values)


def get_website_item_names(item_codes: list) -> list:
	if not has_website_items():
		return []
	names = []
	for chunk in create_batch(item_codes, IN_CLAUSE_CHUNK_SIZE):
		names += frappe.get_all("Website Item", filters={"item_code": ["in", chunk]}, pluck="name")
	return names
