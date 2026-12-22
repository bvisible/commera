# //// Neoffice — added file (no upstream equivalent)
"""The sales tax ERPNext's Tax Rules put on a cart that has no address yet, for the pages that come before the cart."""

import frappe

from commera.cart_taxes import get_tax_rule_template
from commera.localization import get_localization


def get_rule_template(company: str) -> str | None:
	"""Asked of the cart's own code, so a page never tells another tax. A market beside the primary one has its own."""
	market = get_localization().market
	if market and not market.is_primary:
		return None
	customer = get_customer()
	return get_tax_rule_template(
		frappe._dict(
			company=company,
			quotation_to="Customer" if customer else None,
			party_name=customer and customer.name,
		)
	)


def get_rule_key() -> tuple:
	"""What the Tax Rules read of a shopper: visitors share one answer, a buyer has the one of their group."""
	localization, customer = get_localization(), get_customer()
	market = localization.market.handle if localization.market else None
	buyer = (customer.name, customer.customer_group, customer.tax_category) if customer else ()
	return market, localization.country, *buyer


def get_customer():
	from commera.b2b.settings import get_buyer_customer

	return get_buyer_customer()
