import frappe
from frappe import _
from frappe.query_builder import DocType  # //// Neoffice
from frappe.utils import cint, cstr

from commera.api.permission import has_app_permission
from commera.b2b.card import get_card, get_effective_list, get_shop_name  # //// Neoffice
from commera.b2b.quotes import (
	decline_quote as decline_quote_doc,
)
from commera.b2b.quotes import (
	format_quote_detail,
	list_admin_quotes,
	revise_admin_quote,
	save_admin_quote_pricing,
	send_admin_quote,
)
from commera.b2b.settings import is_b2b_enabled, validate_wholesale_list
from commera.base_prices import get_public_rates  # //// Neoffice
from commera.commera_b2b.refused_accounts import note_answer  # //// Neoffice


def check_access(customer: str, permission: str):
	if not has_app_permission() or not is_b2b_enabled():
		raise frappe.PermissionError
	frappe.has_permission("Customer", doc=customer, ptype=permission, throw=True)


def check_quote_access(quote: str | None = None, permission: str = "read"):
	if not has_app_permission():
		raise frappe.PermissionError
	frappe.has_permission("Quotation", doc=quote, ptype=permission, throw=True)


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_customer_b2b(customer: str):
	check_access(customer, "read")
	doc = frappe.get_doc("Customer", customer)
	return {
		"customer": doc.name,
		"customer_name": doc.customer_name,
		"b2b_status": doc.commera_b2b_status or "",
		"company_name": doc.commera_b2b_company_name or "",
		"notes": doc.commera_b2b_notes or "",
		"price_list": doc.commera_b2b_price_list or "",
		"default_price_list": frappe.get_cached_doc("Commera Settings").b2b_default_price_list or "",
		# As on the Markets screen, staff may choose active selling lists without reading their prices.
		"price_list_options": frappe.get_all(
			"Price List", filters={"enabled": 1, "selling": 1}, pluck="name", order_by="name"
		),
		**get_card(
			doc
		),  # //// Neoffice — what their group and the shop give them, their first order, their credit
	}


@frappe.whitelist(methods=["POST"])
def save_customer_b2b(customer: str, b2b_status: str | None = None, price_list: str | None = None):
	check_access(customer, "write")
	doc = frappe.get_doc("Customer", customer, for_update=True)
	if b2b_status is not None:
		if b2b_status not in ("Approved", "Rejected", doc.commera_b2b_status or ""):
			frappe.throw(_("Choose a valid wholesale status."))
		# //// Neoffice — the day a request was refused, for the list of requests
		note_answer(doc, b2b_status)
		doc.commera_b2b_status = b2b_status
	if price_list is not None:
		doc.commera_b2b_price_list = cstr(price_list).strip() or None
		validate_wholesale_list(doc.commera_b2b_price_list)
	if doc.commera_b2b_status == "Approved":
		name = doc.commera_b2b_price_list or frappe.get_cached_doc("Commera Settings").b2b_default_price_list
		# //// Neoffice — upstream knows no other list: here the one of their group sells to them too (settings.get_own_lists).
		if not name and doc.customer_group:
			name = frappe.db.get_value("Customer Group", doc.customer_group, "default_price_list")
		# //// Neoffice — the list the card named to the merchant is enough too: the one of their record, of their shop.
		if not name and (charged := get_effective_list(doc, get_shop_name(doc))):
			name = charged["name"]
		if not name or doc.disabled:
			frappe.throw(_("Select a price list and enable this customer before approving wholesale access."))
		validate_wholesale_list(name)
	doc.save()
	return get_customer_b2b(customer)


# //// Neoffice — upstream sells a wholesale buyer only what their list prices, and tells the admin nothing.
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
	products = {row.name for row in rows}
	orderable = {row.name for row in rows if row.item_code in priced}
	return {"price_list": name, "unpriced": len(products - orderable), "total": len(products)}


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_quotes(
	status: str | None = None,
	search: str | None = None,
	start: int = 0,
	page_length: int = 20,
	sort_by: str = "default",
	sort_order: str = "desc",
	conditions: list | str | None = None,
):
	check_quote_access(permission="read")
	return list_admin_quotes(
		status=status,
		search=search,
		start=start,
		page_length=page_length,
		sort_by=sort_by,
		sort_order=sort_order,
		conditions=conditions,
	)


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_quote(quote: str):
	check_quote_access(quote=quote, permission="read")
	doc = frappe.get_doc("Quotation", quote)
	if not cint(doc.get("commera_is_b2b_quote")):
		# //// Neoffice — any buyer's, not only wholesale
		frappe.throw(_("This quotation was not asked for in the shop."), frappe.DoesNotExistError)
	return format_quote_detail(doc, for_buyer=False)


@frappe.whitelist(methods=["POST"])
def save_quote_pricing(
	quote: str,
	items: list[dict] | str | None = None,
	shipping_charge: float | None = None,
	valid_till: str | None = None,
	merchant_note: str | None = None,
	preview_only: int | bool = 0,
):
	check_quote_access(quote=quote, permission="read" if cint(preview_only) else "write")
	parsed_items = frappe.parse_json(items) if isinstance(items, str) else items
	return save_admin_quote_pricing(
		quote,
		items=parsed_items,
		shipping_charge=shipping_charge,
		valid_till=valid_till,
		merchant_note=merchant_note,
		preview_only=bool(cint(preview_only)),
	)


@frappe.whitelist(methods=["POST"])
def send_quote(
	quote: str,
	items: list[dict] | str | None = None,
	shipping_charge: float | None = None,
	valid_till: str | None = None,
	merchant_note: str | None = None,
):
	check_quote_access(quote=quote, permission="submit")
	parsed_items = frappe.parse_json(items) if isinstance(items, str) else items
	return send_admin_quote(
		quote,
		items=parsed_items,
		shipping_charge=shipping_charge,
		valid_till=valid_till,
		merchant_note=merchant_note,
	)


@frappe.whitelist(methods=["POST"])
def revise_quote(quote: str):
	check_quote_access(quote=quote, permission="write")
	return revise_admin_quote(quote)


@frappe.whitelist(methods=["POST"])
def decline_quote(quote: str, reason: str | None = None):
	check_quote_access(quote=quote, permission="write")
	doc = frappe.get_doc("Quotation", quote)
	if not cint(doc.get("commera_is_b2b_quote")):
		# //// Neoffice — any buyer's, not only wholesale
		frappe.throw(_("This quotation was not asked for in the shop."), frappe.DoesNotExistError)
	if cint(doc.docstatus) == 1:
		# Declining a sent quote cancels it.
		check_quote_access(quote=quote, permission="cancel")
	return decline_quote_doc(doc, reason=reason, by_buyer=False)
