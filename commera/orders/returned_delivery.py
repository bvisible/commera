# //// Neoffice — added file (no upstream equivalent)
"""The delivery the buyer paid stays due when the goods come back, unless the merchant gives it back too, a box of the
ERP's returns window: what is left of it on an invoice, and its rows on the credit note."""

import frappe
from frappe.utils.data import cstr, flt

from commera.checkout.charges import get_charge_line_kind, get_shipping_rule_accounts


def read_delivery_left(invoice) -> float:
	"""What the invoice bills for the delivery, its VAT included, that no credit note gave back. The delivery of an
	invoice for several orders is no one order's: the merchant credits it by hand, as when one of them is cancelled."""
	if len({row.sales_order for row in invoice.items if row.sales_order}) > 1:
		return 0
	billed = sum(flt(row.tax_amount) for row in get_delivery_rows(invoice, invoice))
	return max(flt(billed + sum(read_given_back(invoice).values()), 2), 0)


def take_delivery_rows(credit_note, invoice) -> list:
	"""The delivery rows of an unsaved credit note, each for what the earlier ones left of it."""
	given, rows = read_given_back(invoice), []
	for row in get_delivery_rows(credit_note, invoice):
		already = max(flt(row.tax_amount), given.get(row.account_head, 0))  # both are below zero
		given[row.account_head] = given.get(row.account_head, 0) - already
		row.tax_amount = flt(flt(row.tax_amount) - already, row.precision("tax_amount"))
		if row.tax_amount < 0:
			rows.append(row)
	return rows


def restore_delivery_rows(credit_note, invoice):
	"""The charges of the invoice on its unsaved credit note, the delivery among them. ERPNext applies the Shipping Rule
	again on the return it draws, whose total is below zero: its rows leave the table, or come back above zero."""
	if not invoice.shipping_rule:
		return
	credit_note.shipping_rule = None  # applied again when the note is saved
	credit_note.set("taxes", [])
	for row in invoice.taxes:
		values = row.as_dict(no_default_fields=True, no_child_table_fields=True)
		if row.charge_type == "Actual":
			values["tax_amount"] = -flt(row.tax_amount)
		credit_note.append("taxes", values)
	credit_note.run_method("calculate_taxes_and_totals")


def read_given_back(invoice) -> dict[str, float]:
	"""{account: what the submitted credit notes of this invoice gave back of its delivery}, below zero."""
	filters = {"return_against": invoice.name, "is_return": 1, "docstatus": 1}
	given = {}
	for name in frappe.get_all("Sales Invoice", filters=filters, pluck="name"):
		for row in get_delivery_rows(frappe.get_doc("Sales Invoice", name), invoice):
			given[row.account_head] = given.get(row.account_head, 0) + flt(row.tax_amount)
	return given


def get_delivery_rows(document, invoice) -> list:
	"""The fee and the VAT it includes; the rule is the invoice's, a credit note names none."""
	rule = get_shipping_rule_accounts(invoice.shipping_rule)

	def is_fee(row) -> bool:
		return row.charge_type == "Actual" and get_charge_line_kind(row, rule) == "shipping"

	# Our ERPNext writes the VAT of a rule's fee on a row of its own, named after the fee: "<fee> - <VAT account>".
	fees = tuple(
		f"{cstr(row.description).strip()} - " for row in invoice.taxes if is_fee(row) and row.description
	)

	def is_its_vat(row) -> bool:
		kind = row.charge_type == "Actual" and get_charge_line_kind(row, rule)
		return kind == "tax" and cstr(row.description).strip().startswith(fees)

	return [row for row in document.taxes if is_fee(row) or is_its_vat(row)]
