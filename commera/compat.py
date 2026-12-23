import frappe

try:
	from erpnext.stock.doctype.shipment.shipment import is_linked_to_party
except ImportError:

	def is_linked_to_party(doctype, name, party_type, party):
		return bool(
			frappe.db.exists(
				"Dynamic Link",
				{"parenttype": doctype, "parent": name, "link_doctype": party_type, "link_name": party},
			)
		)


# ERPNext moved its transaction mappers to a sibling `mapper` module; both layouts are in the wild.
try:
	from erpnext.selling.doctype.quotation.mapper import _make_sales_order
except ImportError:
	from erpnext.selling.doctype.quotation.quotation import _make_sales_order

try:
	from erpnext.selling.doctype.sales_order.mapper import make_delivery_note, make_sales_invoice
except ImportError:
	from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note, make_sales_invoice

try:
	from erpnext.accounts.doctype.sales_invoice.mapper import make_sales_return
except ImportError:
	from erpnext.accounts.doctype.sales_invoice.sales_invoice import make_sales_return

# //// Neoffice — a shopper's return is mapped by ERPNext, so it keeps the unit, batch and serials sold.
try:
	from erpnext.stock.doctype.delivery_note.mapper import make_sales_return as make_delivery_return
except ImportError:
	from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_return as make_delivery_return


# ERPNext 16 keeps these checks on the document; the validator class exists from 17.
try:
	from erpnext.accounts.services.party_validation import PartyValidator
except ImportError:

	def PartyValidator(invoice):
		return invoice


try:
	from erpnext.accounts.services.payment_schedule import PaymentScheduleService

	def set_payment_schedule(doc):
		PaymentScheduleService(doc).set_payment_schedule()

except ImportError:

	def set_payment_schedule(doc):
		doc.set_payment_schedule()


def build_dated_xlsx(rows, name, date_column):
	"""//// Neoffice — a spreadsheet with a column of real dates, shown as days: Frappe 15 does it alone, Frappe 16
	adds « 00:00 » to a day unless it is given the style of the column."""
	import frappe.utils.xlsxutils as xlsx

	if not hasattr(xlsx, "XLSXStyleBuilder"):
		return xlsx.build_xlsx_response(rows, name)
	day = {"num_format": xlsx.XLSXStyleBuilder.get_date_format()}
	styles = {"styles": [day, {"bold": True}], "column_styles": {date_column: [0]}, "row_styles": {0: [1]}}
	return xlsx.build_xlsx_response(rows, name, styles=styles)
