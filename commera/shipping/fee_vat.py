# //// Neoffice — added file (no upstream equivalent)
"""The VAT inside a fee the buyer pays for delivery, as the store's Shipping Rule writes it on a sales document.

A fee priced by an ERP rule carries its own VAT rows. Every other fee (a rate of the shop, a carrier's quote,
cash on delivery, a plugin's fee) reached the books whole, on the charge account, with no VAT.
"""

import frappe
from frappe.utils.data import cstr, flt

from commera.shipping.coverage import get_store_shipping_rule


def split_fee_row(quotation, row: dict) -> list[dict]:
	"""The fee without its VAT, then one row per rate: the buyer pays what was shown."""
	rates = get_fee_vat_rates(quotation)
	total_rate = sum(rate for _account, rate in rates)
	if not total_rate:
		return [row]
	precision = quotation.precision("grand_total")
	net = flt(row["tax_amount"]) / (1 + total_rate / 100)
	vat_rows = [
		{
			**row,
			"account_head": account,
			"description": f"{cstr(row['description']).strip()} - {get_account_label(account)} ({rate}%)",
			"tax_amount": flt(net * rate / 100, precision),
		}
		for account, rate in rates
	]
	amount = flt(flt(row["tax_amount"]) - sum(vat["tax_amount"] for vat in vat_rows), precision)
	return [{**row, "tax_amount": amount}, *vat_rows]


def get_fee_vat_rates(quotation) -> list[tuple[str, float]]:
	"""(VAT account, rate) pairs of the template on the store's Shipping Rule, none for a sale abroad."""
	rule_name = get_store_shipping_rule()
	if not rule_name:
		return []
	rule = frappe.get_cached_doc("Shipping Rule", rule_name)
	template = rule.get("taxable_account")  # a field of our ERPNext fork
	if not template or rule.company != quotation.company or is_sale_abroad(quotation):
		return []
	rows = frappe.get_cached_doc("Item Tax Template", template).taxes
	return [(row.tax_type, flt(row.tax_rate)) for row in rows if flt(row.tax_rate) > 0]


def is_sale_abroad(quotation) -> bool:
	"""Transport that goes with an export is exempt, as our fork's Shipping Rule has it (maintenance#969)."""
	category = quotation.get("tax_category")
	if not category or not frappe.get_meta("Tax Category").has_field("vat_foreign"):
		return False
	return bool(frappe.db.get_value("Tax Category", category, "vat_foreign"))


def get_account_label(account: str) -> str:
	return cstr(frappe.get_cached_value("Account", account, "account_name")) or account
