# //// Neoffice — added file (no upstream equivalent)
"""Upstream sells a wholesale buyer only what their list prices, and tells the admin nothing: what a list leaves out."""

import frappe
from frappe.query_builder import DocType
from frappe.utils import cstr

from commera.b2b.settings import is_b2b_enabled, validate_wholesale_list
from commera.catalog.base_prices import get_public_rates
from commera.commera_loyalty.card_price import get_card_rate
from commera.platform.roles import has_app_permission


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_wholesale_price_gap(price_list: str | None = None) -> dict:
	"""Published products with no price on a wholesale list (the store's default without one)."""
	if not has_app_permission():
		raise frappe.PermissionError
	name = cstr(price_list).strip() or frappe.get_cached_doc("Commera Settings").b2b_default_price_list
	if not is_b2b_enabled() or not name:
		return {"price_list": None, "unpriced": 0, "total": 0}
	validate_wholesale_list(name)
	variant = DocType("Style Attribute Variant")
	size = DocType("Color Size Item")
	rows = (
		frappe.qb.from_(variant)
		.inner_join(size)
		.on((size.parent == variant.name) & (size.parenttype == "Style Attribute Variant"))
		.select(variant.name, size.item_code)
		.where(variant.is_published == 1)
		.run(as_dict=True)
	)
	priced = {row.item_code for row in get_public_rates([row.item_code for row in rows], [name])}
	if card := get_card_rate([name], personal=True):
		priced.add(card[0])
	products = {row.name for row in rows}
	orderable = {row.name for row in rows if row.item_code in priced}
	return {"price_list": name, "unpriced": len(products - orderable), "total": len(products)}
