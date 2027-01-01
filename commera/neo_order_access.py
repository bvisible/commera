# //// Neoffice — added file (no upstream equivalent)
"""Who may open an order: every contact of the customer it was made for."""

import frappe
from frappe.query_builder import Case, DocType
from frappe.query_builder.functions import Coalesce
from frappe.utils import cstr, flt

from commera.orders import access as upstream
from commera.webshop_catalog import takeover

RETURN_REQUEST = "Commera Return Request"
# On the order of an exchanged item: the request it answers (orders/exchanges.py).
EXCHANGE_FIELD = "commera_exchange_of"
WHOLE = 99.99  # per cent, of an order billed in full


# A gift card's code is money: who typed the order at the desk owns it, and is not its buyer.
def is_read_by_buyer(order_name: str | int, access: str | None) -> bool:
	from commera.customers.party import get_cached_portal_customer

	if access != upstream.OWNER_ACCESS:
		return access in (upstream.FULL_ACCESS, upstream.CUSTOMER_ACCESS)
	user = frappe.session.user
	if frappe.db.get_value("User", user, "user_type") != "System User":
		return True
	return frappe.db.get_value("Sales Order", order_name, "customer") == get_cached_portal_customer(user)


def is_customers_order(order) -> bool:  # see CUSTOMER_ACCESS
	user = frappe.session.user
	if user == "Guest":
		return False
	sales_order = DocType("Sales Order")
	return bool(
		frappe.qb.from_(sales_order)
		.select(sales_order.name)
		.where((sales_order.name == order.name) & get_customer_order_condition(user))
		.run()
	)


def get_customer_order_condition(user: str):
	"""Submitted orders of the customers the portal links this account to: what ERPNext's /orders
	listed, an order taken at the office among them. The same rule, so the same rights as before."""
	sales_order = DocType("Sales Order")
	customers = get_portal_customers(user)
	if not customers:
		return sales_order.name.isnull()
	return (
		sales_order.customer.isin(customers)
		& (sales_order.docstatus == 1)
		& is_not_a_placeholder(sales_order)
	)


def get_portal_customers(user: str, doctype: str = "Sales Order") -> list[str]:
	"""The customers whose portal names this account, by ERPNext's own rule for `doctype`."""
	if user == "Guest" or frappe.get_cached_value("User", user, "user_type") != "Website User":
		return []
	from erpnext.controllers.website_list_for_contact import get_customers_suppliers

	return get_customers_suppliers(doctype, user)[0] or []


def is_not_a_placeholder(sales_order):  # see PLACEHOLDER_PREFIX
	return ~sales_order.name.like(f"{upstream.PLACEHOLDER_PREFIX}%")


def is_no_exchange(sales_order):
	"""An order of a buyer: also the one of a new item that had left when its exchange was given up, owed as any other."""
	request = DocType(RETURN_REQUEST)
	given_up = (
		frappe.qb.from_(request)
		.select(request.name)
		.where((request.wish != "Exchange") | request.status.isin(["Refused", "Cancelled"]))
	)
	return (Coalesce(sales_order[EXCHANGE_FIELD], "") == "") | (
		(sales_order.docstatus == 1) & sales_order[EXCHANGE_FIELD].isin(given_up)
	)


def is_waiting_exchange(sales_order):
	"""Its first item is still to come back, and it leaves after it: nothing to ship yet."""
	request = DocType(RETURN_REQUEST)
	waiting = (
		frappe.qb.from_(request)
		.select(request.name)
		.where((request.status == "Accepted") & (Coalesce(request.exchange_leaves, "") != "At once"))
	)
	return sales_order[EXCHANGE_FIELD].isin(waiting)


def read_exchange_dues(order_names) -> dict[str, float]:
	"""{order of an exchanged item: what its buyer owes for it}: nothing while the first one is awaited, then what the credit
	note left. Not in it: an order whose exchange was given up after it had left, owed as any other."""
	names = [cstr(name) for name in order_names]
	if not names:
		return {}
	order, request = DocType("Sales Order"), DocType(RETURN_REQUEST)
	rows = (
		frappe.qb.from_(order)
		.join(request)
		.on(request.name == order[EXCHANGE_FIELD])
		.select(order.name, order.per_billed, order.grand_total)
		.select(Case().when(is_awaited(request), 1).else_(0).as_("awaited"))
		.where(order.name.isin(names) & (request.wish == "Exchange"))
		.where(request.status.isin(["Requested", "Accepted", "Received"]))
	).run(as_dict=True)
	dues = {cstr(row.name): 0.0 for row in rows}
	credited = {cstr(row.name): row for row in rows if not row.awaited}
	return dues | read_outstanding_by_order(credited) if credited else dues


def is_awaited(request):
	"""The credit note of the first item is still to be written, or written again: it pays the new one, not the buyer."""
	invoice = DocType("Sales Invoice")
	cancelled = frappe.qb.from_(invoice).select(invoice.name).where(invoice.docstatus == 2)
	is_unwritten = (Coalesce(request.credit_note, "") == "") | request.credit_note.isin(cancelled)
	return (request.status == "Accepted") | ((request.status == "Received") & is_unwritten)


def read_outstanding_by_order(orders: dict[str, dict]) -> dict[str, float]:
	"""What the invoices of these orders still ask, and what an order has not billed yet."""
	line, invoice = DocType("Sales Invoice Item"), DocType("Sales Invoice")
	rows = (
		frappe.qb.from_(line)
		.join(invoice)
		.on(invoice.name == line.parent)
		.select(line.sales_order, invoice.name, invoice.outstanding_amount, invoice.grand_total)
		.select(invoice.currency, invoice.party_account_currency, invoice.conversion_rate)
		.distinct()
		.where(line.sales_order.isin(list(orders)) & (invoice.docstatus == 1) & (invoice.is_return == 0))
	).run(as_dict=True)
	owed = {}
	for name, order in orders.items():
		mine = [row for row in rows if cstr(row.sales_order) == name]
		billed = sum(flt(row.grand_total) for row in mine)
		to_bill = get_part_to_bill(order.grand_total, order.per_billed, billed)
		owed[name] = flt(sum(read_what_it_asks(row) for row in mine) + to_bill, 2)
	return owed


def read_what_it_asks(invoice) -> float:
	"""In the currency of the invoice: ERPNext keeps what is owed in that of the receivable account, where the rate may leave a
	centime nobody owes."""
	rate, owed = get_account_rate(invoice), max(flt(invoice.outstanding_amount), 0)
	return 0.0 if rate != 1 and owed < 0.015 else owed / rate


def get_account_rate(invoice) -> float:
	"""What one unit of the invoice's currency is worth on its receivable account."""
	account = invoice.party_account_currency
	return 1.0 if not account or account == invoice.currency else flt(invoice.conversion_rate) or 1.0


def get_part_to_bill(worth: float, per_billed: float, billed: float) -> float:
	"""What of an order no invoice bills yet: what they leave of its total. Or the share of its lines, when they ask for
	something else beside it: ERPNext counts that share before the taxes, which may differ from a line to the next."""
	if flt(per_billed) >= WHOLE:
		return 0.0
	return flt(max(flt(worth) - billed, flt(worth) * (100 - flt(per_billed)) / 100), 2)


def read_exchange_invoices(invoice_names: list[str]) -> dict[str, list[str]]:
	"""{invoice: its orders of a new item}, whose credit note is still to come: it pays them, not the buyer."""
	if not invoice_names:
		return {}
	line, order, request = DocType("Sales Invoice Item"), DocType("Sales Order"), DocType(RETURN_REQUEST)
	rows = (
		frappe.qb.from_(line)
		.join(order)
		.on(order.name == line.sales_order)
		.join(request)
		.on(request.name == order[EXCHANGE_FIELD])
		.select(line.parent, order.name)
		.distinct()
		.where(line.parent.isin(invoice_names) & (request.wish == "Exchange") & is_awaited(request))
	).run()
	found = {}
	for invoice, name in rows:
		found.setdefault(cstr(invoice), []).append(cstr(name))
	return found


def set_default_payment_mode(sales_order, method=None):
	"""A new order is cash on delivery until a checkout says otherwise, as upstream's field default
	made it. A column default would also claim every order placed before Commera (customizations.py).
	Only a mode nobody set: an order with nothing to pay is placed with an empty one, and is not paid at the door. Nor is one
	of the former shop, which has no cash on delivery and says no mode."""
	if sales_order.get("custom_ecommerce_payment_mode") is None:
		sales_order.custom_ecommerce_payment_mode = "" if is_of_the_former_shop(sales_order) else "COD"


def is_of_the_former_shop(sales_order) -> bool:
	"""Of an order whose mode nobody said: the checkouts of this shop say it. A cart begun in the former shop is ordered by it
	even once this one has opened, when its money comes later."""
	if comes_by_its_partner_api():
		return True
	if sales_order.order_type != "Shopping Cart":
		return False
	if takeover.is_serving():
		return True
	opened_on = takeover.get_opening()
	carts = opened_on and {row.prevdoc_docname for row in sales_order.items if row.get("prevdoc_docname")}
	began_there = {"name": ("in", list(carts or [])), "creation": ("<", opened_on)}
	return bool(carts and frappe.db.exists("Quotation", began_there))


def comes_by_its_partner_api() -> bool:
	"""Both shops answer partners at one address, and this one says there how its order is paid (partner_api/orders.py)."""
	from commera.commera_b2b.partner_api.renderer import ROOT

	request = getattr(frappe.local, "request", None)
	return bool(request) and f"{request.path.strip('/')}/".startswith(f"{ROOT}/")
