# //// Neoffice — added file (no upstream equivalent)
"""A line at 0.00 in an open cart is given by something: the list of the shop, a rule, a code, another app, a colleague. When the
buyer orders, a copy of the cart is weighed again to ask it. A line that finds a price had lost it: the buyer reads the new total
first. One that stays at 0.00 and that nothing gives is refused."""

import frappe
from erpnext.accounts.doctype.pricing_rule.utils import get_applied_pricing_rules
from frappe import _
from frappe.utils import flt

from commera.checkout.charges import get_charge_amount
from commera.checkout.item_price_guard import skip_auto_item_price
from commera.checkout.prices import describe_items, get_line_price, price_regular_lines
from commera.checkout.refusals import CheckoutPriceChangedError
from commera.checkout.session import (
	get_pending_cart_payment_requests,
	release_cart_payment_requests,
	save_cart_quotation,
)
from commera.commera_loyalty.product import price_gift_card_lines
from commera.discounts.selection import get_discount_codes, get_unusable_code_reason
from commera.line_choices import price_choice_lines
from commera.localization.formatter import email_money
from commera.localization.market_prices import MarketPrices
from commera.orders.given_lines import get_note, is_open_cart
from commera.orders.web_cart import get_rules_without_a_price
from commera.platform.session import system_user_session

NOT_WEIGHED = {
	"price_list_rate": None,
	"rate": None,
	"discount_percentage": 0,
	"discount_amount": 0,
	"custom_code_discount": 0,
	"custom_discount": None,
}


def refuse_lost_prices(cart) -> None:
	if not is_open_cart(cart) or not (at_zero := get_sold_at_zero(cart)):
		return
	if any(get_unusable_code_reason(cart, code) for code in get_discount_codes(cart)):
		return  # `drop_refused_codes`, asked next, says which code is over and shows the new total
	names = {row.name for row in at_zero}
	names -= {row.name for row in weigh_a_copy(cart, names).items if is_given(cart, row)}
	if not names:
		return
	codes = ", ".join(sorted({row.item_code for row in at_zero if row.name in names}))
	frappe.log_error("A line of a cart lost its price", f"{cart.name}: {codes}", defer_insert=True)
	# Opened for a total without these lines: paid, it would order them for nothing.
	release_cart_payment_requests(get_pending_cart_payment_requests(cart.name), keep_synced_payment=True)
	put_back_on_the_scale(cart, names)
	save_cart_quotation(cart)
	if not cart.flags.partner_order:  # its caller undoes what it made
		# nosemgrep: frappe-manual-commit  # kept past the throw below, or every retry would refuse again
		frappe.db.commit()
	if lost := {row.item_code for row in cart.items if row.name in names and flt(row.rate) <= 0}:
		message = _("{0} is not available in this market. Remove it from your cart to check out.")
		frappe.throw(message.format(describe_items(lost)), title=_("Not Available"))
	message = _("Your order total has changed to {0}. Please review it before placing your order.")
	total = email_money(get_charge_amount(cart), currency=cart.currency)
	frappe.throw(message.format(total), title=_("Order Total Changed"), exc=CheckoutPriceChangedError)


def weigh_a_copy(cart, names: set):
	"""What a save would answer, nothing written."""
	copy = frappe.get_doc(cart.as_dict())
	put_back_on_the_scale(copy, names)
	with system_user_session(), skip_auto_item_price():
		copy.flags.ignore_permissions = True
		copy._action = "save"
		copy.load_doc_before_save()
		copy.run_before_save_methods()
	return copy


def put_back_on_the_scale(cart, names: set) -> None:
	for row in cart.items:
		if row.name in names:
			row.update(NOT_WEIGHED)
	price_regular_lines(cart, MarketPrices.current())


def get_sold_at_zero(cart) -> list:
	"""Without what the ERP adds as a gift, nor what a colleague gave."""
	lines = [row for row in cart.items if flt(row.rate) <= 0 and not row.is_free_item]
	if not lines:
		return []
	noted = {**get_note(cart), "subject": ["in", [row.name for row in lines]]}
	given = set(frappe.get_all("Comment", noted, pluck="subject"))
	return [row for row in lines if row.name not in given and is_sold_for_money(cart, row)]


def is_sold_for_money(cart, row) -> bool:
	"""By the app that sells it, else by the lists of the shop. A line without a price is a reduction a colleague wrote."""
	line = {**row.as_dict(), "price_list_rate": None, "rate": None}
	asked = frappe.get_doc({**cart.as_dict(), "items": [line]})
	price_gift_card_lines(asked)
	price_choice_lines(asked)
	price = asked.items[0].price_list_rate
	if price is None:
		_price_list, price = get_line_price(cart, row, MarketPrices.current())
	return flt(price, row.precision("rate")) > 0


def is_given(cart, row) -> bool:
	"""A line weighed again that costs nothing still. The theme prices the options of a reservation itself: some are free."""
	if flt(row.rate) > 0:
		return False
	rules = set(get_applied_pricing_rules(row.pricing_rules))
	by_a_code = flt(row.get("custom_code_discount"))
	return bool(by_a_code or row.get("booking_extra_of") or rules - get_rules_without_a_price(cart, rules))
