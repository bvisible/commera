# //// Neoffice — added file (no upstream equivalent)
"""The discounts of an order typed at the desk, and the code a till or a cart carries."""

import frappe
from erpnext.accounts.doctype.pricing_rule.utils import validate_coupon_code
from frappe import _
from frappe.utils.data import flt, fmt_money

from commera.checkout.prices import MARKET_FIELD
from commera.discounts import document_shares, records
from commera.discounts import pricing as upstream
from commera.discounts.allocations import get_allocations
from commera.discounts.cart_context import get_cart_context
from commera.discounts.codes import get_code_discount, get_code_owner, normalize_code
from commera.discounts.neo_codes import get_coupon
from commera.discounts.selection import (
	get_automatic_discount_names,
	get_discount,
	get_discount_codes,
	get_unmet_reason,
	get_unusable_code_reason,
)
from commera.discounts.shop_discount import ORDER
from commera.orders.cart_totals import hold_after_the_lines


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


def was_ordered(quotation: str) -> bool:
	"""The draft the former shop asks a payment on is no order (webshop's pending_order.py): the codes go to the one it makes."""
	filters = {"prevdoc_docname": quotation, "parent": ["not like", "PENDING-%"]}
	return bool(frappe.db.exists("Sales Order Item", filters))


def before_the_codes(doc):
	"""Before a document loses its codes, to be given them again."""
	give_the_coupon_back(doc)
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
	# Only on what is priced here: elsewhere (the till) the ERP keeps its coupon and counts its use. So does what the former
	# shop sold with it: a cart being ordered keeps the price its buyer paid (doc_events/web_cart.py).
	is_open = is_typed_at_the_desk(doc) or (upstream.is_storefront_cart(doc) and doc.docstatus == 0)
	if not coupon or not (is_open or doc.doctype == "Sales Order"):
		return
	code = normalize_code(frappe.db.get_value("Coupon Code", coupon, "coupon_code"))
	codes = get_discount_codes(doc)
	if not is_open:
		keep_the_price_of_the_cart(doc, code, code in codes)
		return
	if not code or not get_code_discount(code):
		return  # a coupon of the ERP's own: the ERP applies and counts it
	if code not in codes:
		doc.custom_discount_codes = "\n".join([*codes, code])
	doc.coupon_code = None
	doc.flags.commera_typed_code = code


def keep_the_price_of_the_cart(order, code: str, was_given_here: bool) -> None:
	"""webshop's place_order writes the code of the cart on the order, and its discount as one of the total, tax included: the
	ERP's rule put it back on the net total. No rule does for a code of this shop, and one the cart was given here is given."""
	coupon = order.coupon_code
	if was_given_here:
		order.coupon_code = None  # the ERP would apply it and count it a second time
	elif not code or not get_code_discount(code):
		return
	name = next((row.prevdoc_docname for row in order.items if row.get("prevdoc_docname")), None)
	if not name or not order.is_new() or order.get("amended_from"):
		return
	cart = frappe.get_doc("Quotation", name)
	if not upstream.is_storefront_cart(cart) or not (was_given_here or cart.coupon_code == coupon):
		return
	# Another discount is not the cart's: typed by a colleague, or without the gift card, which that shop books as a payment. A
	# percentage is compared as one: an app may have counted it on the total before this, and its amount is then another.
	share = "additional_discount_percentage"
	compared = share if flt(order.get(share)) else "discount_amount"
	if flt(order.get(compared)) == flt(cart.get(compared)):
		order.apply_discount_on = cart.apply_discount_on


def give_the_coupon_back(doc) -> None:
	"""A cart of the former shop saved while its code was one of this shop, which has given it back since (way_back.py)."""
	if doc.docstatus != 0 or doc.get(MARKET_FIELD) or not upstream.is_storefront_cart(doc):
		return
	codes = get_discount_codes(doc)
	given_back = {
		code: held.name for code in codes if not get_code_owner(code) and (held := get_coupon(code))
	}
	if not given_back:
		return
	doc.custom_discount_codes = "\n".join(code for code in codes if code not in given_back)
	# That shop's own field, empty once its buyer has taken the code off. A gift card added since is there in its place.
	if doc.get("coupon_code") or not (kept := doc.get("temp_coupon_code")):
		return
	coupon = next(iter(given_back.values()))
	try:
		validate_coupon_code(coupon)
		doc.coupon_code = coupon
	except frappe.ValidationError:
		frappe.clear_last_message()  # spent or run out since: the cart goes on without it, and so does its order
		if kept == coupon:
			doc.temp_coupon_code = None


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
