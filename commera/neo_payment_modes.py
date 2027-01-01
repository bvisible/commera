# //// Neoffice — added file (no upstream equivalent)
"""The account each payment method of the shop books to. Upstream wires every gateway to the cash drawer: money paid online
waits on an account of its own until the payout, a transfer lands on the bank, only cash on delivery is cash."""

import frappe
from frappe import _

from commera import frappe15
from commera.commera_b2b.offline import GIFT_CARD, LOYALTY, OFFLINE_METHODS
from commera.commera_swiss_payments.accounting import wire_clearing_account
from commera.commera_swiss_payments.gateway import has_payments

# An order its gift card, or its points, pay in full (commera_loyalty)
WITHOUT_MONEY = {GIFT_CARD: "General", LOYALTY: "General"}


def choose_account(
	company: str, cash_drawer: str | None, mode_of_payment: str, payment_type: str
) -> str | None:
	"""The account `mode_of_payment` books to. A mode that stands on the cash drawer is moved there."""
	if payment_type != "Bank":
		return cash_drawer
	wire_clearing_account(mode_of_payment)  # a Swiss provider keeps its clearing account
	account = None
	if has_payments() and mode_of_payment not in OFFLINE_METHODS:
		from payments.setup.provider_setup import ensure_clearing_account

		account = ensure_clearing_account(company, _("{0} clearing account").format(mode_of_payment))
	bank = None if account else frappe15.get_default_bank_cash_account(company, "Bank", fetch_balance=False)
	account = account or (bank or {}).get("account")
	if account and cash_drawer and account != cash_drawer:
		leave_the_cash_drawer(company, cash_drawer, mode_of_payment, account)
	return account


def leave_the_cash_drawer(company: str, cash_drawer: str, mode_of_payment: str, account: str):
	on_the_drawer = {
		"parenttype": "Mode of Payment",
		"parent": mode_of_payment,
		"company": company,
		"default_account": cash_drawer,
	}
	if not frappe.db.exists("Mode of Payment Account", on_the_drawer):
		return
	mode = frappe.get_doc("Mode of Payment", mode_of_payment, for_update=True)
	for row in mode.accounts:
		if row.company == company and row.default_account == cash_drawer:
			row.default_account = account
	mode.save(ignore_permissions=True)
