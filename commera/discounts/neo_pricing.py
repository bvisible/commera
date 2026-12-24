# //// Neoffice — added file (no upstream equivalent)
"""The discounts of an order typed at the desk, and the code a till or a cart carries."""

import frappe
from frappe import _
from frappe.utils.data import flt, fmt_money

from commera.discounts import pricing as upstream
from commera.discounts import records
from commera.discounts.allocations import get_allocations
from commera.discounts.cart_context import get_cart_context
from commera.discounts.codes import get_code_discount, normalize_code
from commera.discounts.selection import (
	get_automatic_discount_names,
	get_discount,
	get_discount_codes,
	get_unmet_reason,
	get_unusable_code_reason,
)
from commera.discounts.shop_discount import ORDER


# Upstream prices carts only; the ERP's own engine skips shop rules (records.NEVER), so this does.
def is_desk_priced(doc) -> bool:
	return is_typed_at_the_desk(doc) and bool(
		get_discount_codes(doc) or get_allocations(doc) or get_automatic_discount_names()
	)


# Not a return, a till sale, an amendment or what continues a cart, a quotation or an order.
def is_typed_at_the_desk(doc) -> bool:
	if doc.docstatus != 0 or doc.get("is_return") or doc.get("is_pos") or doc.get("ignore_pricing_rule"):
		return False
	# An amendment is the same placement: it keeps what was given.
	if doc.get("amended_from") or doc.get("order_type") == "Shopping Cart":
		return False
	# Another company of the same ERP is not the shop's to discount.
	if doc.get("company") != records.get_company():
		return False
	if doc.doctype in ("Quotation", "Sales Order"):
		sources = ("prevdoc_docname",)
	elif doc.doctype == "Sales Invoice":
		sources = ("sales_order", "delivery_note")
	else:
		return False
	return not any(item.get(source) for item in doc.items for source in sources)


# A shop code typed in the ERP's "Coupon Code" field joins the shop's codes.
def take_shop_coupon(doc):
	coupon = doc.get("coupon_code")
	# Only on what is priced here: elsewhere (the till) the ERP keeps its coupon and counts its use.
	if not coupon or not (upstream.is_storefront_cart(doc) or is_typed_at_the_desk(doc)):
		return
	code = normalize_code(frappe.db.get_value("Coupon Code", coupon, "coupon_code"))
	if not code or not get_code_discount(code):
		return  # a coupon of the ERP's own: the ERP applies and counts it
	codes = get_discount_codes(doc)
	if code not in codes:
		doc.custom_discount_codes = "\n".join([*codes, code])
	doc.coupon_code = None
	doc.flags.commera_typed_code = code


# The code left the ERP's field, so what it did is said; one that gave nothing is not kept.
def report_typed_code(doc, allocations: list[dict]):
	code = doc.flags.pop("commera_typed_code", None)
	if not code:
		return
	taken = sum(flt(row["amount"]) for row in allocations if row.get("code") == code)
	if taken:
		amount = fmt_money(taken, currency=doc.currency)
		frappe.msgprint(_("{0} is applied: {1} off.").format(code, amount), alert=True, indicator="green")
		return
	doc.custom_discount_codes = "\n".join(kept for kept in get_discount_codes(doc) if kept != code)
	reason = get_unusable_code_reason(doc, code) or get_unmet_reason(
		get_discount(get_code_discount(code)), get_cart_context(doc)
	)
	frappe.msgprint(reason or _("{0} takes nothing off this document.").format(code), indicator="orange")


# A credit note whose lines are chosen is counted before it is saved (delivery_note.py).
def set_discount(doc, amount: float):
	"""To the cent: 7.98 and 31.92 are 39.900000000000006 for a computer, and ERPNext refuses that on goods worth 39.90."""
	doc.discount_amount = flt(amount, doc.precision("discount_amount"))


def get_code_part(credit_note) -> float:
	"""What the codes will take of this credit note once it is saved."""
	rows = [row for row in get_allocations(credit_note) if row["discount_class"] == ORDER]
	return abs(
		sum(upstream.get_order_discount_shares(credit_note, rows, upstream.get_discount_source(credit_note)))
	)
