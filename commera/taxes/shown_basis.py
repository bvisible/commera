# //// Neoffice — added file (no upstream equivalent)
"""The sales tax ERPNext's Tax Rules put on a cart that has no address yet, for the pages that come before the cart."""

import frappe

from commera.checkout.taxes import get_default_template, get_tax_rule_template, is_primary, is_usable
from commera.localization import get_localization


def get_cart_template(company: str) -> str | None:
	"""Asked of the cart's own code and in its order (cart_taxes.set_market_taxes), so a page never tells another tax: the
	Tax Rule of this buyer, else the template of the market, else, beside the primary one, the company's default."""
	market, customer = get_localization().market, get_customer()
	cart = frappe._dict(
		company=company,
		quotation_to="Customer" if customer else None,
		party_name=customer and customer.name,
	)
	if template := get_tax_rule_template(cart, market):
		return template
	# The cart refuses a sale whose market template no longer holds; a page only has nothing to tell.
	if market and market.tax_template and is_usable(market.tax_template, company):
		return market.tax_template
	return get_default_template(cart, market)


def in_primary_market() -> bool:
	return is_primary(get_localization().market)


def get_rule_key() -> tuple:
	"""What the Tax Rules read of a shopper: visitors share one answer, a buyer has the one of their group."""
	localization, customer = get_localization(), get_customer()
	market = localization.market.handle if localization.market else None
	buyer = (customer.name, customer.customer_group, customer.tax_category) if customer else ()
	return market, localization.country, *buyer


def get_customer():
	from commera.b2b.neo_settings import get_buyer_customer

	return get_buyer_customer()
