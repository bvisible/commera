# //// Neoffice — added file (no upstream equivalent)
"""The discounts of an order typed at the desk, and the code a till or a cart carries."""

import frappe
from frappe import _
from frappe.utils.data import flt, fmt_money

from commera.discounts import document_shares, records
from commera.discounts import pricing as upstream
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
from commera.doc_events.cart_totals import hold_after_the_lines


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


def before_the_codes(doc):
	"""Before a document loses its codes, to be given them again."""
	take_shop_coupon(doc)
	drop_codes_of_gifts(doc)
	document_shares.share_copied_discount(doc)
	if document_shares.is_on_lines(doc):
		doc.custom_code_order_discount = 0  # not in the total: nothing to take off it


# Upstream counts from the list price, as in a cart. At the desk an article without one is sold at the price typed: counted
# from 0, the second save billed it 0.00.
def get_rate_before_codes(item) -> float:
	if listed := flt(item.rate_with_margin) or flt(item.price_list_rate):
		return listed - flt(item.discount_amount)
	return flt(item.rate) + flt(item.custom_code_discount)


def drop_codes_of_gifts(doc):
	"""0 typed on a line that was sold gives it away: what the code had taken off is not put back on it."""
	saved = doc.get_doc_before_save() if is_typed_at_the_desk(doc) else None
	sold = {row.name for row in saved.items if flt(row.rate)} if saved else ()
	for item in doc.items:
		if item.name in sold and not flt(item.rate):
			item.update({"custom_code_discount": 0, "custom_discount": None})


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


# neoffice_theme counts the payment fee in before_validate, where the codes are off or not typed yet: which of the two
# apps comes first depends on the order they were installed in.
def count_the_fee_again(doc, method=None):
	"""doc_event, once the codes are back on the document, or gone from it."""
	from commera.commera_b2b.method_rules import fee_engine

	count_again = getattr(fee_engine(), "count_again", None)
	if count_again and count_again(doc):
		upstream.set_amounts_from_grand_total(doc)


def put_on_the_total(doc, order_rows: list[dict]) -> list[float]:
	"""The order's codes, back on a document that bears a part of them: what each row of them takes. Upstream's own lines
	did it for a document made from one order."""
	if not order_rows:
		return []
	source = document_shares.get_source(doc)
	on_lines = document_shares.count_on_lines(doc, order_rows, source)
	if on_lines:
		return on_lines
	shares = document_shares.get_shares(doc, order_rows, source)
	by_codes = document_shares.count_as(doc, source, sum(shares))
	set_discount(doc, upstream.get_other_order_discount(doc, source) + by_codes)
	doc.additional_discount_percentage = 0
	doc.custom_code_order_discount = by_codes
	doc.calculate_taxes_and_totals()
	return shares


def hold_the_rule(doc, allocations: list[dict]) -> None:
	if allocations:
		hold_after_the_lines(doc)


def get_goods_left(doc) -> float:
	"""What a code may still take off the goods. A rule on the net total is counted without the tax inside the prices, the total with
	it: a rule that took all of 100, 92.51 without tax, seemed to leave 7.49, and the code took them off the delivery."""
	if (worth := document_shares.get_worth_without_tax(doc)) != 1:
		return max(flt(flt(doc.net_total) / worth, doc.precision("discount_amount")), 0)
	left = flt(doc.total) - flt(doc.discount_amount)
	if flt(doc.discount_amount) and doc.apply_discount_on == "Net Total":
		left = min(left, flt(doc.net_total))
	return max(left, 0)


def add_the_codes(doc, amount: float) -> None:
	"""The codes join the discount as it is counted: 16.00 off prices with their tax, beside 90 off the net total, took
	16.95 from the buyer. What each code gives stays the sum it says (allocations)."""
	held = document_shares.count_without_tax(doc, amount)
	set_discount(doc, flt(doc.discount_amount) + held)
	doc.custom_code_order_discount = held


def set_discount(doc, amount: float):
	"""To the cent: 7.98 and 31.92 are 39.900000000000006 for a computer, and ERPNext refuses that on goods worth 39.90."""
	doc.discount_amount = flt(amount, doc.precision("discount_amount"))


# A credit note whose lines are chosen is counted before it is saved (delivery_note.py).
def get_code_part(credit_note) -> float:
	"""What the codes will take of this credit note once it is saved."""
	rows = [row for row in get_allocations(credit_note) if row["discount_class"] == ORDER]
	source = document_shares.get_source(credit_note)
	shares = upstream.get_order_discount_shares(credit_note, rows, source)
	return abs(document_shares.count_as(credit_note, source, sum(shares)))
