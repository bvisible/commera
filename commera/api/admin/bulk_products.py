# //// Neoffice — added file (no upstream equivalent)
"""The actions on the ticked rows of the products list: what each would do, then the work in the background."""

import frappe
from frappe import _
from frappe.utils import cint, cstr

from commera import merchant_feed_rules as feed
from commera import shop_catalogue
from commera.api.admin.shop_listings import read_products
from commera.api.admin.shops import check_write, read_json
from commera.catalog import bulk_prices, bulk_products
from commera.catalog.completeness import TO_COMPLETE, VARIANT, get_pages, get_points, get_sizes
from commera.catalog.publish import get_product_titles, get_publish_blockers

SEARCH_LIMIT = 20
MAX_LABELS_EACH = 100
MAX_LABELS = 1000


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def preview_publish(item_codes: list | str) -> dict:
	"""What would go online, what stays aside and why, and the shops these products are in."""
	check_write()
	products = read_products(item_codes)
	titles = get_product_titles(products)
	filters = {"name": ["in", products], "disabled": 1}
	archived = set(frappe.get_all("Item", filters=filters, pluck="name"))
	pages = get_pages(products)
	blockers = get_publish_blockers([page.name for own in pages.values() for page in own])
	points = get_points(products)
	ready, aside = [], []
	for product in products:
		own = pages.get(product, [])
		reason, fix = "", ""
		if product in archived:
			reason = _("It is archived.")
		elif not (blocked := [blockers[page.name] for page in own]):
			reason, fix = _("It has no variant to sell."), "variant"
		elif all(blocked):
			reason = bulk_products.say_blockers([{"blockers": found} for found in blocked])
			fix = VARIANT if VARIANT in [row["point"] for row in points[product]] else "price"
		if reason:
			aside.append({"item": product, "title": titles[product], "reason": reason, "fix": fix})
		else:
			ready.append(product)
	shops = shop_catalogue.get_shops()
	sold = shop_catalogue.get_sold_in(ready, shops)
	return {
		"selected": len(products),
		"ready": len(ready),
		"aside": aside,
		"to_complete": sum(any(row["weight"] == TO_COMPLETE for row in points[product]) for product in ready),
		"for_google": feed.get_settings()["on"],
		"shops": [
			{
				"shop": row.name,
				"title": row.title,
				"already_in": sum(row.name in names for names in sold.values()),
			}
			for row in shops
		],
	}


@frappe.whitelist(methods=["POST"])
def preview_prices(item_codes: list | str, mode: str, value: float | str) -> dict:
	"""Each price before and after; nothing is written."""
	check_write()
	products = read_products(item_codes)
	return bulk_prices.preview(products, cstr(mode), value, get_product_titles(products))


@frappe.whitelist(methods=["POST"])
def start(action: str, item_codes: list | str | None = None, values: dict | str | None = None) -> dict:
	"""Begin the action in the background. The prices take their products from the preview."""
	check_write()
	products = [] if action == "price" else read_products(item_codes)
	return bulk_products.start(cstr(action), products, read_json(values, dict))


@frappe.whitelist(methods=["POST"])
def resume(job: str) -> dict:
	"""Go on with an action that was stopped on the way."""
	check_write()
	return bulk_products.resume(cstr(job))


@frappe.whitelist(methods=["GET", "POST"])
def get_status(job: str) -> dict:
	check_write()
	return bulk_products.read_status(cstr(job))


@frappe.whitelist()
@frappe.read_only()
def get_brand_choices(search_text: str | None = None) -> list:
	check_write()
	return search_names("Brand", "name", search_text)


@frappe.whitelist()
@frappe.read_only()
def get_google_category_choices(search_text: str | None = None) -> list:
	"""The Google categories the shop already uses, on its categories and its products."""
	check_write()
	found = []
	for doctype, fieldname in (("Item Group", feed.CATEGORY), ("Item", feed.ITEM_CATEGORY)):
		if feed.has_field(doctype, fieldname):
			found += search_names(doctype, fieldname, search_text)
	return sorted(set(found))[:SEARCH_LIMIT]


def search_names(doctype: str, fieldname: str, search_text) -> list:
	filters = [[fieldname, "is", "set"]]
	if text := cstr(search_text).strip():
		filters.append([fieldname, "like", f"%{text}%"])
	return frappe.get_all(
		doctype,
		filters=filters,
		pluck=fieldname,
		distinct=True,
		order_by=f"{fieldname} asc",
		limit=SEARCH_LIMIT,
	)


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_labels(item_codes: list | str) -> dict:
	"""The label designs of the ERP, and how many variants the products count."""
	check_write()
	engine = get_label_engine()
	return {
		"designs": [row.name for row in engine.list_label_printers()] if engine else [],
		"variants": len(get_label_codes(item_codes)),
	}


@frappe.whitelist(methods=["POST"])
def print_labels(item_codes: list | str, design: str, quantity: int | str = 1) -> dict:
	"""A PDF of `quantity` labels for each variant, by the ERP's own label engine."""
	check_write()
	engine = get_label_engine()
	if not engine:
		frappe.throw(_("Labels need the Neoffice theme."))
	quantity = cint(quantity)
	if not 1 <= quantity <= MAX_LABELS_EACH:
		frappe.throw(_("Choose between 1 and {0} labels each.").format(MAX_LABELS_EACH))
	codes = get_label_codes(item_codes)
	if not codes:
		frappe.throw(_("These products have no variant to label."))
	if len(codes) * quantity > MAX_LABELS:
		frappe.throw(_("At most {0} labels at a time.").format(MAX_LABELS))
	made = engine.generate_labels_for_products(
		{"label_print": design, "type": "QR", "label_quantity": quantity}, codes
	)
	return {"pdf": made.get("pdf"), "left_out": len(made.get("errors") or [])}


def get_label_codes(item_codes) -> list:
	"""The variants that are sold, product after product: a label is stuck on a piece, not on its family."""
	products = read_products(item_codes)
	pages = get_pages(products)
	sizes = get_sizes([page.name for own in pages.values() for page in own])
	return list(
		dict.fromkeys(
			code
			for product in products
			for page in pages.get(product, [])
			for code in sizes.get(page.name, [])
		)
	)


def get_label_engine():
	if "neoffice_theme" not in frappe.get_installed_apps():
		return None
	from neoffice_theme import label_engine

	return label_engine
