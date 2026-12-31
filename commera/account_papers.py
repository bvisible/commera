# //// Neoffice — added file (no upstream equivalent): the invoices and the delivery notes of the shop's account.
"""The papers a signed-in customer reads in the shop's account: invoices, credit notes, delivery notes. Theirs, or
those of the customer they order for, never anyone else's. Another's paper answers as one that does not exist."""

from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.query_builder import DocType
from frappe.translate import print_language
from frappe.utils import cint, cstr, flt, getdate
from pypika import Order

from commera.neo_order_access import get_customer_order_condition, get_portal_customers
from commera.order_access import (
	OWNER_ACCESS,
	get_order_access,
	get_shopper_order_condition,
)

INVOICE, DELIVERY = "Sales Invoice", "Delivery Note"
RETURN_RECORD = "Customer Return"
ORDER_FIELDS = {INVOICE: "sales_order", DELIVERY: "against_sales_order"}
DOWNLOADS = {
	INVOICE: "commera.api.storefront.papers.download_invoice",
	DELIVERY: "commera.api.storefront.papers.download_delivery_note",
}
# The account's pages read the newest papers: a customer of many years is not a reason for a slow page.
MAX_SCAN = 200
CENT = 0.005


def get_amount_due(invoice) -> float:
	"""What is still owed, in the currency of the invoice: ERPNext keeps it in the customer account's."""
	due = flt(invoice.outstanding_amount)
	if invoice.party_account_currency and invoice.party_account_currency != invoice.currency:
		due = due / (flt(invoice.conversion_rate) or 1)
	return flt(due, 2)


def is_past(day) -> bool:
	return bool(day) and getdate(day) < getdate()


def read_kept_credit(notes: list[str]) -> set[str]:
	"""The credit notes the office keeps for the customer's next purchase: the returns window of the desk says so."""
	if not notes or not frappe.db.exists("DocType", RETURN_RECORD):
		return set()
	return set(
		frappe.get_all(
			RETURN_RECORD, {"credit_note": ["in", notes], "money": "Kept as credit"}, pluck="credit_note"
		)
	)


def read_refunded_notes(names: list[str]) -> set[str]:
	"""The credit notes whose money went back to the customer, by a payment or by a gift card's journal."""
	from commera.orders.neo_payments import read_note_journals

	if not names:
		return set()
	filters = {"reference_doctype": INVOICE, "reference_name": ["in", names], "docstatus": 1}
	by_journal = {note for note, uses in read_note_journals(names).items() if not all(uses)}
	return by_journal | set(frappe.get_all("Payment Entry Reference", filters, pluck="reference_name"))


def get_visible_orders(user: str, *, own: bool = False) -> list[str]:
	"""The newest orders of the account, with their customer's unless only their `own` are asked."""
	order = DocType("Sales Order")
	condition = get_shopper_order_condition(user)
	if not own:
		condition = condition | get_customer_order_condition(user)
	query = frappe.qb.from_(order).select(order.name).where(condition)
	return [
		cstr(name) for name in query.orderby(order.creation, order=Order.desc).limit(MAX_SCAN).run(pluck=True)
	]


def get_papers_of_own_orders(doctype: str, user: str) -> set[str]:
	"""The submitted papers of the orders this account placed. One that also bills an order it may not read is left
	out: an invoice can cover the orders of two people."""
	field = ORDER_FIELDS[doctype]
	mine = get_visible_orders(user, own=True)
	if not mine:
		return set()
	line = {"parenttype": doctype, "docstatus": 1}
	names = set(frappe.get_all(f"{doctype} Item", {**line, field: ["in", mine]}, pluck="parent"))
	if not names:
		return set()
	rows = frappe.get_all(
		f"{doctype} Item",
		{**line, "parent": ["in", list(names)], field: ["is", "set"]},
		["parent", field],
	)
	known = set(mine)
	return names - {row.parent for row in rows if cstr(row[field]) not in known}


def get_paper_condition(doctype: str, user: str):
	"""The papers this account lists, as a condition on `doctype`."""
	paper = DocType(doctype)
	names = get_papers_of_own_orders(doctype, user)
	customers = get_portal_customers(user, doctype)
	condition = paper.name.isin(list(names)) if names else paper.name.isnull()
	if customers:
		condition = condition | paper.customer.isin(customers)
	return (paper.docstatus == 1) & condition


def may_read_paper(doctype: str, name: str) -> bool:
	user = frappe.session.user
	if user == "Guest" or doctype not in ORDER_FIELDS:
		return False
	paper = frappe.db.get_value(doctype, name, ["customer", "docstatus"], as_dict=True)
	if not paper or cint(paper.docstatus) != 1:
		return False
	if paper.customer in get_portal_customers(user, doctype):
		return True
	field = ORDER_FIELDS[doctype]
	orders = set(
		frappe.get_all(
			f"{doctype} Item",
			{"parent": name, "parenttype": doctype, field: ["is", "set"]},
			pluck=field,
		)
	)
	return bool(orders) and all(get_order_access(order) == OWNER_ACCESS for order in orders)


def require_own_paper(doctype: str, name: str) -> None:
	if frappe.session.user == "Guest":
		frappe.throw(_("Not Permitted"), frappe.PermissionError)
	if not may_read_paper(doctype, name):
		frappe.throw(_("Document {0} not found").format(name), frappe.DoesNotExistError)


def get_pdf_url(doctype: str, name: str) -> str:
	return f"/api/method/{DOWNLOADS[doctype]}?{urlencode({'name': name})}"


def download_pdf(doctype: str, name: str) -> None:
	"""Puts the PDF of the account's own paper in the response. Frappe's own download knows the customer's portal
	accounts only: it refuses the buyer whose order was placed before their account."""
	require_own_paper(doctype, name)
	doc = frappe.get_doc(doctype, name)
	flags = frappe.local.flags
	before, flags.ignore_print_permissions = flags.ignore_print_permissions, True
	try:
		with print_language(doc.get("language") or frappe.local.lang):
			content = frappe.get_print(doctype, name, get_print_format(doc), doc=doc, as_pdf=True)
	finally:
		flags.ignore_print_permissions = before
	frappe.local.response.filename = "{}.pdf".format(cstr(name).replace(" ", "-").replace("/", "-"))
	frappe.local.response.filecontent = content
	frappe.local.response.type = "pdf"


def get_invoice_print_format() -> str:
	"""The layout of the shop's invoices: the ERP's own, the one the office prints. Upstream's « Commera Invoice » only
	stands in where the ERP has none: its migration writes that name in the settings of every site, so there it is
	nobody's choice. Another format is the merchant's, and stays."""
	from commera.notifications import INVOICE_PRINT_FORMAT

	chosen = frappe.get_cached_value("Commera Settings", "Commera Settings", "print_format")
	if chosen and chosen not in ("Standard", INVOICE_PRINT_FORMAT):
		return chosen
	return frappe.get_meta(INVOICE).default_print_format or INVOICE_PRINT_FORMAT


def attach_order(name: str) -> dict:
	"""An order still to pay by transfer, as an attachment of its e-mail: its print carries the QR bill."""
	from commera.commera_b2b.offline import get_order_print_format

	paper = {"doctype": "Sales Order", "name": name, "print_format": get_order_print_format()}
	return {"print_format_attachment": 1, **paper, "lang": frappe.local.lang}


def get_format_of_invoice(name: str) -> str:
	return get_print_format(frappe.get_doc(INVOICE, name))


def get_print_format(doc) -> str:
	"""An invoice with money due prints as the ERP prints it, whatever the merchant chose for the paid ones: on a Swiss
	site that format carries the QR bill."""
	from commera.print_views import PACKING_SLIP_PRINT_FORMAT

	erp_format = frappe.get_meta(doc.doctype).default_print_format
	if doc.doctype == DELIVERY:
		return erp_format or PACKING_SLIP_PRINT_FORMAT
	if erp_format and (flt(doc.outstanding_amount) > 0 or not is_of_the_shop(doc)):
		return erp_format
	return get_invoice_print_format()


def is_of_the_shop(doc) -> bool:
	from commera.plugin_events import STORE_ORDER_TYPE

	orders = {row.get(ORDER_FIELDS[doc.doctype]) for row in doc.items} - {None, ""}
	return bool(
		orders
		and frappe.db.exists("Sales Order", {"name": ["in", list(orders)], "order_type": STORE_ORDER_TYPE})
	)
