# //// Neoffice — added file (no upstream equivalent)
"""The shop's own charges on a cart: their VAT, the rule of the delivery option, a cart with nothing to ship."""

import frappe
from frappe import _
from frappe.model.document import Document
from frappe.utils.data import cstr, flt

from commera.checkout import charges as upstream
from commera.shipping.fee_vat import has_fee_vat
from commera.shipping.rule_price import get_option_rule


def has_nothing_to_ship(quotation) -> bool:
	"""Gift cards, and what another app hands over itself: a course, a class (shipping/not_shipped.py)."""
	from commera.shipping.not_shipped import get_items_not_shipped

	codes = {row.item_code for row in quotation.get("items") or []}
	return bool(codes) and codes == get_items_not_shipped(codes).keys()


def get_first_words(order) -> str:
	"""What the letter and the printed sheet of an order no parcel carries begin with: how it comes to its buyer."""
	from commera.shipping.not_shipped import say_how_it_comes

	return say_how_it_comes(row.item_code for row in order.items) or _("We've received your order.")


def is_delivery_settled(quotation) -> bool:
	"""No delivery to choose: nothing to ship, or a quote, whose delivery the merchant typed. The options of the carts
	have no say in it: a quote sent where none of them goes had no way to be paid."""
	if has_nothing_to_ship(quotation):
		return True
	if not quotation.get("commera_is_b2b_quote"):
		return False
	from commera.b2b.neo_quotes import get_quoted_country, quote_ships_to

	return quote_ships_to(get_quoted_country(quotation))


# The options of a cart, which may be a summary of it read without loading it.
def get_cart_rule_options(quotation) -> list[dict] | None:
	from commera.checkout import delivery  # it reads this module

	if not quotation.shipping_address_name:
		return None
	if not isinstance(quotation, Document):
		quotation = frappe.get_doc("Quotation", quotation.name)
	return delivery.get_delivery_options(quotation)


def keeps_its_stored_price(quotation) -> bool:
	"""Whether the chosen option, quoted no longer, still costs what it did. Not one an ERP rule prices, which is gone
	outside its brackets, nor one now kept to other shops or groups."""
	from commera.shipping.audience import is_kept_from

	option = quotation.custom_delivery_option
	return not get_option_rule(option) and not is_kept_from(quotation, option)


# What sits on top of the goods, read in one place by the cart's summary and by the discount test
# cart: both give the goods on the basis their prices are written in (a tax-inclusive price holds its tax).
def get_added_charges(charge_lines: dict) -> float:
	charges = charge_lines["shipping"] + charge_lines["cod_charge"]
	charges += sum(
		line["amount"]
		for line in charge_lines["taxes"] + charge_lines["plugin_fees"]
		if not line.get("included")
	)
	charges += charge_lines["loyalty"]  # below zero: the subtotal stays before the points
	return charges


def get_goods_total(quotation) -> float:
	"""The goods after every discount, before delivery, fees and the tax their prices do not hold."""
	charge_lines = upstream.get_charge_lines(quotation.taxes, quotation.shipping_rule, quotation)
	return flt(
		flt(quotation.grand_total) - get_added_charges(charge_lines), quotation.precision("grand_total")
	)


# The VAT lines a buyer reads
def tax_label(description) -> str:
	"""The rate alone: an account name such as "2200 - VAT 8.1% - Due" reads "VAT 8.1%"."""
	name = cstr(description).strip()
	# a Swiss chart names its accounts by their number first
	named_rates = (part for part in name.split(" - ") if "%" in part and any(map(str.isalpha, part)))
	return next(named_rates, name)


def add_tax_line(lines: list[dict], label: str, amount: float, included: bool) -> None:
	"""None for a rate that takes nothing, one line for the rows of one rate."""
	if not flt(amount, 2):
		return
	for line in lines if "%" in label else []:
		if line["description"] == label and line.get("included", False) == included:
			line["amount"] = flt(line["amount"] + amount, 2)
			return
	lines.append({"description": label, "amount": amount, **({"included": True} if included else {})})


def read_tax_lines(order, included: bool) -> list[dict]:
	"""The taxes and fees of an order, as its letter and its sheet list them: a VAT that takes nothing is not one of them."""
	from commera.discounts.neo_allocations import get_tax_as_read

	return [
		{"label": tax_label(row.description or row.account_head), "amount": get_tax_as_read(row, order)}
		for row in order.taxes
		if bool(row.included_in_print_rate) == included
		and (row.charge_type == "Actual" or flt(row.tax_amount_after_discount_amount, 2))
	]


# A fee for paying on delivery waits for the VAT of a Shipping Rule.
def is_cod_chargeable(quotation) -> bool:
	if not quotation or has_fee_vat():
		return True
	# Only then is the cart read: it can be a summary of it, and a sale abroad needs no VAT.
	if not isinstance(quotation, Document):
		quotation = frappe.get_doc("Quotation", quotation.name)
	return has_fee_vat(quotation) or not upstream.get_cod_charge(quotation)
