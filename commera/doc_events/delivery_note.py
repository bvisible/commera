import frappe
from frappe.utils import flt

from commera.compat import make_sales_return
from commera.core import system_user_session


def on_submit(delivery_note, method=None):
	if delivery_note.is_return:
		create_credit_notes(delivery_note)


def create_credit_notes(return_note):
	returned_qty = {}
	for item in return_note.items:
		if item.so_detail:
			returned_qty[item.so_detail] = returned_qty.get(item.so_detail, 0) + abs(flt(item.qty))
	if not returned_qty:
		return

	# //// Neoffice — a line billed on two invoices was credited on each: every invoice takes what is left.
	for invoice_name in get_invoices_for_order_lines(list(returned_qty)):
		if not any(returned_qty.values()):
			break
		with system_user_session():
			save_credit_note(invoice_name, returned_qty)


def get_invoices_for_order_lines(so_details: list) -> list:
	sales_invoice = frappe.qb.DocType("Sales Invoice")
	sales_invoice_item = frappe.qb.DocType("Sales Invoice Item")
	rows = (
		frappe.qb.from_(sales_invoice_item)
		.join(sales_invoice)
		.on(sales_invoice.name == sales_invoice_item.parent)
		.select(sales_invoice.name)
		.distinct()
		.where(sales_invoice_item.so_detail.isin(so_details))
		.where(sales_invoice.docstatus == 1)
		.where(sales_invoice.is_return == 0)
		.orderby(sales_invoice.creation)  # //// Neoffice — the oldest invoice is credited first
	).run(as_dict=True)
	return [row.name for row in rows]


def save_credit_note(invoice_name: str, returned_qty: dict):
	"""Credits this invoice and takes what it credited out of `returned_qty`."""  # //// Neoffice
	invoice = frappe.get_doc("Sales Invoice", invoice_name)
	# //// Neoffice — an invoice with nothing left to credit on these lines is skipped before ERPNext is asked.
	if not get_lines_left_to_credit(invoice, returned_qty):
		return None
	credit_note = make_sales_return(invoice_name)

	# //// Neoffice — an invoice with nothing left is not credited again.
	credit_note.items = [item for item in credit_note.items if returned_qty.get(item.so_detail)]
	for item in credit_note.items:
		item.qty = -min(returned_qty[item.so_detail], abs(flt(item.qty)))
	if not credit_note.items:
		return

	credit_note.shipping_rule = None
	credit_note.taxes = [tax for tax in credit_note.taxes if tax.charge_type != "Actual"]
	for index, tax in enumerate(credit_note.taxes, start=1):
		tax.idx = index

	credit_note.calculate_taxes_and_totals()
	if flt(invoice.discount_amount) and not flt(invoice.get("custom_code_order_discount")):
		share = abs(flt(credit_note.total)) / flt(invoice.total)
		credit_note.additional_discount_percentage = 0
		credit_note.discount_amount = -flt(
			flt(invoice.discount_amount) * share, credit_note.precision("discount_amount")
		)
		credit_note.calculate_taxes_and_totals()

	credit_note.flags.ignore_permissions = True
	credit_note.insert()
	credit_note.submit()
	# //// Neoffice
	for item in credit_note.items:
		returned_qty[item.so_detail] = flt(returned_qty[item.so_detail] + flt(item.qty), 6)
	return credit_note


# //// Neoffice
def get_lines_left_to_credit(invoice, returned_qty: dict) -> list:
	rows = [row for row in invoice.items if returned_qty.get(row.so_detail)]
	if not rows:
		return []
	credited = frappe.get_all(
		"Sales Invoice Item",
		filters={"sales_invoice_item": ("in", [row.name for row in rows]), "docstatus": 1},
		fields=["sales_invoice_item", "qty"],
	)
	back = {}
	for line in credited:
		back[line.sales_invoice_item] = back.get(line.sales_invoice_item, 0) + abs(flt(line.qty))
	return [row for row in rows if flt(row.qty) - back.get(row.name, 0) > 0]
