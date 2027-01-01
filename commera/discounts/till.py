# //// Neoffice — added file (no upstream equivalent). The till computes nothing: it hands its lines and typed codes to
# //// discounts/pricing.py, which the web cart and the desk run. POS Next reads this by the `pos_next_shop_discounts` hook.
import frappe
from frappe import _
from frappe.model import child_table_fields, default_fields
from frappe.utils.data import flt, today

from commera.discounts import records
from commera.discounts.allocations import get_allocations
from commera.discounts.cart_context import get_cart_context
from commera.discounts.codes import get_code_discount, get_code_owner, normalize_code
from commera.discounts.document_shares import get_codes_given
from commera.discounts.neo_codes import get_coupon
from commera.discounts.pricing import apply_code_discounts, remove_code_discounts
from commera.discounts.selection import (
	MAX_DISCOUNT_CODES,
	get_coupon_refusal,
	get_discount,
	get_unmet_reason,
	get_unusable_code_reason,
)

not_a_tax_field = {*default_fields, *child_table_fields}


def get_provider() -> dict:
	"""The functions POS Next calls, by the name it knows them."""
	return {
		"price_cart": price_cart,
		"is_shop_code": is_shop_code,
		"check_code": check_code,
		"prepare_invoice": prepare_invoice,
		"shop_total": shop_total,
		"is_shop_rule": is_shop_rule,
	}


def get_typed_codes(codes) -> list[str]:
	typed = []
	for code in codes or []:
		code = normalize_code(code)
		if code and code not in typed:
			typed.append(code)
	return typed[:MAX_DISCOUNT_CODES]


def prepare_invoice(doc, codes, walk_in: bool = False):
	"""Mark a till sale as one the shop prices: its crochets then recompute the shop's discounts on every save."""
	doc.flags.commera_till_priced = True
	# The till's customer of passage is nobody: what is kept for a first order or for one use per customer is refused.
	doc.flags.commera_anonymous = bool(walk_in)
	doc.custom_discount_codes = "\n".join(get_typed_codes(codes))


def shop_total(doc) -> float:
	"""What the shop took off a priced sale: its shares of the lines, and of the order as its codes say them (beside a
	discount of the net total, the field holds them without their tax)."""
	lines = sum(flt(row.get("custom_code_discount")) * flt(row.get("qty")) for row in doc.get("items") or [])
	return flt(lines + (get_codes_given(doc) or flt(doc.get("custom_code_order_discount"))), 2)


def is_shop_code(code: str) -> bool:
	"""Whether a typed code is one of the shop's (then the shop answers for it, not the ERP's coupon)."""
	return bool(get_code_owner(normalize_code(code)))


def is_shop_rule(name: str) -> bool:
	"""Whether a Pricing Rule is one of the shop's: the shop prices it, so the till's list of the ERP's offers leaves it out."""
	return bool(name) and bool(frappe.get_cached_value("Pricing Rule", name, records.SHOP))


def check_code(code: str, customer: str | None, walk_in: bool = False) -> dict:
	"""Whether a typed code can join a sale, before the cart is looked at (what the cart gives is `price_cart`'s to say)."""
	code = normalize_code(code)
	name = get_code_discount(code)
	if not name:
		return {"valid": False, "code": code, "message": _("{0} is not a valid discount code.").format(code)}
	reason = get_coupon_refusal(code)
	coupon = get_coupon(code)
	if not reason and coupon and coupon.customer and (walk_in or coupon.customer != customer):
		reason = _("{0} is kept for another customer.").format(code)
	discount = get_discount(name)
	reason = reason or discount.get_unusable_reason()
	return {
		"valid": not reason,
		"code": code,
		"title": discount.title,
		"discount": name,
		"message": reason,
	}


def price_cart(cart: dict) -> dict:
	"""The shop's discounts on the till's cart (company, currency, customer, walk_in, codes, items); nothing is saved.

	Gives the discounted lines, the order discount, the allocations and, per typed code, whether it gave anything."""
	typed = get_typed_codes(cart.get("codes"))
	doc, positions = build_cart(cart, typed)
	remove_code_discounts(doc)
	doc.calculate_taxes_and_totals()
	apply_code_discounts(doc)

	allocations = get_allocations(doc)
	lines = [
		{
			"index": positions[item.idx - 1],
			"qty": flt(item.qty),
			"unit_discount": flt(item.custom_code_discount),
			"discount": item.custom_discount,
		}
		for item in doc.items
		if flt(item.get("custom_code_discount")) > 0
	]
	order_discount = flt(doc.get("custom_code_order_discount"))
	taken = {row.get("code") for row in allocations if row.get("code") and flt(row["amount"])}
	return {
		"lines": lines,
		"order_discount": order_discount,
		"apply_discount_on": doc.apply_discount_on if order_discount else None,
		"allocations": allocations,
		"codes": [
			{"code": code, "applied": code in taken, "message": None if code in taken else explain(doc, code)}
			for code in typed
		],
	}


def build_cart(cart: dict, codes: list[str]):
	"""A sale that is never saved, in the shape the shop's pricing reads; and where each of its lines was in the cart."""
	currency = cart.get("currency")
	doc = frappe.new_doc("Sales Invoice")
	doc.update(
		{
			"is_pos": 1,
			"company": cart.get("company") or records.get_company(),
			"currency": currency,
			"conversion_rate": 1,
			"price_list_currency": currency,
			"plc_conversion_rate": 1,
			"customer": cart.get("customer"),
			"posting_date": today(),
			"custom_discount_codes": "\n".join(codes),
		}
	)
	doc.flags.ignore_mandatory = True
	doc.flags.commera_till_priced = True
	doc.flags.commera_anonymous = bool(cart.get("walk_in"))

	# The VAT the till works in decides what an order discount is taken from (net or gross); read as the system: a cashier has no right on the template.
	if template := cart.get("taxes_and_charges"):
		for row in frappe.get_cached_doc("Sales Taxes and Charges Template", template).get("taxes"):
			doc.append(
				"taxes", {key: value for key, value in row.as_dict().items() if key not in not_a_tax_field}
			)

	positions = []
	for index, row in enumerate(cart.get("items") or []):
		qty = flt(row.get("qty"))
		if qty <= 0 or not row.get("item_code"):
			continue
		rate = flt(row.get("rate"))
		list_rate = max(flt(row.get("price_list_rate")), rate)
		item = frappe.get_cached_value(
			"Item", row["item_code"], ["item_name", "item_group", "brand", "stock_uom"], as_dict=True
		)
		doc.append(
			"items",
			{
				"item_code": row["item_code"],
				"item_name": item.item_name,
				"item_group": item.item_group,
				"brand": item.brand,
				"uom": item.stock_uom,
				"stock_uom": item.stock_uom,
				"qty": qty,
				"conversion_factor": 1,
				"price_list_rate": list_rate,
				"base_price_list_rate": list_rate,
				"discount_amount": flt(list_rate - rate, 6),
				"rate": rate,
				"base_rate": rate,
				"amount": flt(rate * qty, 6),
			},
		)
		positions.append(index)
	return doc, positions


def explain(doc, code: str) -> str:
	"""Why a typed code gave nothing."""
	name = get_code_discount(code)
	if not name:
		return _("{0} is not a valid discount code.").format(code)
	cart = get_cart_context(doc)
	discount = get_discount(name)
	reason = get_unusable_code_reason(doc, code) or get_unmet_reason(discount, cart)
	if reason:
		return reason
	if not discount.gives_anything(cart):
		return _("{0} takes nothing off this sale.").format(code)
	return _("{0} cannot be combined with the other discounts of this sale.").format(code)
