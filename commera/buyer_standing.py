# //// Neoffice — added file (no upstream equivalent)
"""A frozen, disabled or indebted customer does not order. The order is submitted with the shop's rights, which hold
every role: ERPNext's two rules are asked here, in the buyer's own session, before anything is placed."""

import inspect

import frappe
from erpnext.accounts.party import validate_party_frozen_disabled
from erpnext.selling.doctype.customer.customer import check_credit_limit
from frappe.query_builder.functions import Sum
from frappe.utils import cint, flt

from commera.commera_b2b.offline import FREE, GIFT_CARD, LOYALTY, is_offline
from commera.core import is_cod


def check_buyer_standing(quotation, payment_mode: str) -> None:
	if quotation.quotation_to != "Customer" or not quotation.party_name:
		return
	ask_if_frozen_or_disabled(quotation.party_name, quotation.company)
	if not is_paid_later(payment_mode) or bypasses_credit_limit(quotation.party_name, quotation.company):
		return
	# //// Neoffice — ERPNext's limit counts submitted orders only: the partner API's draft orders count here too,
	# for the cart as for the API (one calculation, `waiting_total`).
	extra = flt(quotation.base_grand_total) + waiting_total(quotation.party_name, quotation.company)
	check_credit_limit(quotation.party_name, quotation.company, extra_amount=extra)


# //// Neoffice — added function (no upstream equivalent): what the partner API's draft orders weigh on the limit.
def waiting_total(customer: str, company: str) -> float:
	"""What the customer's partner API orders still waiting as drafts come to, in this company."""
	from commera.commera_b2b.customizations import VIA_API_FIELD

	if not frappe.get_meta("Sales Order").has_field(VIA_API_FIELD):
		return 0.0
	order = frappe.qb.DocType("Sales Order")
	found = (
		frappe.qb.from_(order)
		.select(Sum(order.base_grand_total))
		.where(
			(order.customer == customer)
			& (order.company == company)
			& (order.docstatus == 0)
			& (order[VIA_API_FIELD] == 1)
		)
		.run()
	)
	return flt(found[0][0]) if found else 0.0


def ask_if_frozen_or_disabled(customer: str, company: str) -> None:
	"""ERPNext's own rule, called as the installed ERPNext takes it: Frappe 16 names the company first (its role
	for frozen entries is set per company). To simplify when the fleet runs Frappe 16."""
	if "company" in inspect.signature(validate_party_frozen_disabled).parameters:
		validate_party_frozen_disabled(company, "Customer", customer)
	else:
		validate_party_frozen_disabled("Customer", customer)


def is_paid_later(payment_mode: str) -> bool:
	"""Money the shop does not have when it takes the order: on delivery, by transfer, on account."""
	return is_cod(payment_mode) or (
		is_offline(payment_mode) and payment_mode not in (GIFT_CARD, LOYALTY, FREE)
	)


def bypasses_credit_limit(customer: str, company: str) -> bool:
	return bool(
		cint(
			frappe.db.get_value(
				"Customer Credit Limit",
				{"parent": customer, "parenttype": "Customer", "company": company},
				"bypass_credit_limit_check",
			)
		)
	)
