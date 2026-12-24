# //// Neoffice — added file (no upstream equivalent)
"""What one business customer is given, for their page: the list they are charged, what they may pay and be delivered
with, their first order and their credit. Each answer comes from the rule the cart itself asks."""

import frappe
from erpnext.accounts.party import get_payment_terms_template
from erpnext.selling.doctype.customer.customer import get_credit_limit, get_customer_outstanding

from commera import shop
from commera.b2b import groups
from commera.b2b.neo_settings import get_default_wholesale_list, get_own_lists, is_reseller, sells_in
from commera.buyer_standing import bypasses_credit_limit, waiting_total
from commera.commera_b2b import method_rules
from commera.commera_b2b.customer_list import get_customer_list
from commera.commera_b2b.offline import ACCOUNT, TRANSFER, get_method_settings
from commera.discounts.records import get_company
from commera.localization.market_prices import MarketPrices
from commera.shipping import audience as shipping_audience
from commera.shipping.pricing import get_enabled_services


def get_shop_name(customer) -> str | None:
	"""The shop of their latest web order (one that names none is the main shop's), else the first shop for businesses
	that admits their group."""
	if frappe.get_meta("Sales Order").has_field(shop.STAMP_FIELD):
		filters = {"customer": customer.name, "order_type": "Shopping Cart", "docstatus": ["<", 2]}
		fields = ["name", shop.STAMP_FIELD]
		if last := frappe.db.get_value(
			"Sales Order", filters, fields, order_by="creation desc", as_dict=True
		):
			return last.get(shop.STAMP_FIELD) or shop.get_default_name() or None
	admitted = groups.get_admitted()
	shops = [
		name
		for group in method_rules.get_group_lineage(customer.customer_group)
		for name in admitted.get(group, [])
	]
	return min(shops, default=None) or shop.get_default_name() or None


def get_effective_list(customer, stamp: str | None) -> dict | None:
	"""The list they are charged and where it comes from, in the order of MarketPrices.for_buyer; None: public price.
	A request that waits is answered with the list they would be charged once approved: the merchant decides on it."""
	if customer.get("commera_b2b_status") == "Pending":
		customer = frappe._dict(customer.as_dict(), commera_b2b_status="Approved")
	store = MarketPrices.of(None)
	currency = store.currency
	for source, name in get_own_lists(customer):
		if sells_in(name, currency):
			return {"name": name, "from": source} if name != store.sale_price_list else None
	if sells_in(name := shop.get_price_list_of(stamp), currency):
		return {"name": name, "from": "shop"}
	if is_reseller(customer, stamp) and not get_customer_list(customer):
		if name := get_default_wholesale_list(currency):
			return {"name": name, "from": "default"}
	return None


def get_terms(customer: str, company: str, methods: list) -> str | None:
	"""The terms of their next order: those of the method when it has some (on an invoice if it is offered, else by
	transfer), else theirs as ERPNext finds them (their record, their group, the company)."""
	method = next((name for name in (ACCOUNT, TRANSFER) if name in methods), None)
	own = method and get_method_settings(method).payment_terms_template
	return own or get_payment_terms_template(customer, "Customer", company)


def get_paid_on(customer: str, company: str):
	"""The day of their first paid invoice; None for who reads no invoice."""
	if not frappe.has_permission("Sales Invoice", ptype="read"):
		return None
	paid = {"customer": customer, "company": company, "docstatus": 1, "is_return": 0, "status": "Paid"}
	return frappe.db.get_value("Sales Invoice", paid, "posting_date", order_by="posting_date asc")


def get_credit(customer: str, company: str) -> dict | None:
	"""What they owe as the cart counts it (buyer_standing.py), and their limit; None for who reads no invoice."""
	if not frappe.has_permission("Sales Invoice", ptype="read"):
		return None
	limit = None if bypasses_credit_limit(customer, company) else get_credit_limit(customer, company)
	return {
		"owed": get_customer_outstanding(customer, company) + waiting_total(customer, company),
		"limit": limit or None,
		"currency": frappe.get_cached_value("Company", company, "default_currency"),
	}


def get_card(customer) -> dict:
	company, stamp = get_company(), get_shop_name(customer)
	cart = frappe._dict(
		{
			"quotation_to": "Customer",
			"party_name": customer.name,
			"company": company,
			"customer_address": customer.get("customer_primary_address"),
			shop.STAMP_FIELD: stamp,
		}
	)
	payments = [row for row in groups.read_payments() if method_rules.is_offered(cart, row["name"])]
	deliveries = shipping_audience.keep_offered(cart, get_enabled_services())
	methods = [row["name"] for row in payments]
	on_account = ACCOUNT in methods
	by_transfer = method_rules.pays_first_order_by_transfer(method_rules.get_customer_lineage(cart))
	return {
		"group": customer.customer_group or None,
		"shop": stamp,
		"price_list_effective": get_effective_list(customer, stamp),
		"payments": [row["title"] for row in payments],
		"payment_label": groups.read_terms(get_terms(customer.name, company, methods))[1],
		"deliveries": [service["title"] for service in deliveries],
		"first_order": {
			"rule": "transfer_first" if by_transfer else "invoice_now",
			"paid_on": get_paid_on(customer.name, company),
			"on_account": on_account,
		},
		"credit": get_credit(customer.name, company),
	}
