# //// Neoffice — added file (no upstream equivalent)
"""A frozen, disabled or indebted customer does not order. The order is submitted with the shop's rights, which hold
every role: ERPNext's two rules are asked here, in the buyer's own session, before anything is placed."""

import frappe
from erpnext.accounts.party import validate_party_frozen_disabled
from erpnext.selling.doctype.customer.customer import check_credit_limit
from frappe.utils import cint, flt

from commera.commera_b2b.offline import GIFT_CARD, LOYALTY, is_offline
from commera.core import is_cod


def check_buyer_standing(quotation, payment_mode: str) -> None:
	if quotation.quotation_to != "Customer" or not quotation.party_name:
		return
	validate_party_frozen_disabled("Customer", quotation.party_name)
	if not is_paid_later(payment_mode) or bypasses_credit_limit(quotation.party_name, quotation.company):
		return
	check_credit_limit(quotation.party_name, quotation.company, extra_amount=flt(quotation.base_grand_total))


def is_paid_later(payment_mode: str) -> bool:
	"""Money the shop does not have when it takes the order: on delivery, by transfer, on account."""
	return is_cod(payment_mode) or (is_offline(payment_mode) and payment_mode not in (GIFT_CARD, LOYALTY))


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
