# //// Neoffice — added file (no upstream equivalent). A gateway's money goes to the provider's own clearing account
# //// (payments.setup.clearing_accounts), not to the company's cash account as upstream falls back to.
import frappe

from commera.commera_swiss_payments.gateway import has_payments


def wire_clearing_account(mode_of_payment: str):
	"""Point the gateway's Mode of Payment at its provider's clearing account, unless the merchant chose one."""
	if not has_payments():
		return
	from payments.setup import clearing_accounts
	from payments.setup.provider_setup import ensure_clearing_account

	from commera.commera_payment_gateways.payment_modes import get_shop_company

	provider = clearing_accounts.provider_named_first(mode_of_payment)
	company = get_shop_company()
	if not provider or not company:
		return
	account = ensure_clearing_account(company, clearing_accounts.label(provider), gateway=provider)
	if not account:
		return

	if not frappe.db.exists("Mode of Payment", mode_of_payment):
		frappe.get_doc(
			{"doctype": "Mode of Payment", "mode_of_payment": mode_of_payment, "enabled": 1, "type": "Bank"}
		).insert(ignore_permissions=True)
	mode = frappe.get_doc("Mode of Payment", mode_of_payment)
	row = next((row for row in mode.accounts if row.company == company), None)
	default_cash = frappe.get_cached_value("Company", company, "default_cash_account")
	if not row:
		mode.append("accounts", {"company": company, "default_account": account})
	elif row.default_account == default_cash:
		row.default_account = account
	else:
		return
	mode.save(ignore_permissions=True)
