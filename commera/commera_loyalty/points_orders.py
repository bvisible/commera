# //// Neoffice — added file (no upstream equivalent). The points of a cart on its order and in the books.
"""An order holds its points by a negative Loyalty Point Entry, which the till sees, until its invoice redeems them:
the charge line and the hold go, the invoice keeps its full price and ERPNext books the points as a way to pay."""

import frappe
from frappe import _
from frappe.utils.data import cint, flt, today

from commera.checkout.cod import COD_PAYMENT_MODE
from commera.commera_loyalty import points
from commera.commera_loyalty.orders import count_total, is_the_carts_order
from commera.platform.db import latest_committed_reads

HOLD_TYPE = "Sales Order"
NEVER = "9999-12-31"  # ERPNext's own date for points that never expire


def prepare_order(order, method=None):
	"""Sales Order before_insert: a duplicate made from the desk takes no points."""
	if cint(order.get(points.USED)) > 0 and not is_the_carts_order(order):
		points.drop_rows(order)
		order.set(points.USED, 0)
		order.set(points.VALUE, 0)


def hold_points(order, method=None):
	"""Sales Order on_submit."""
	wanted = cint(order.get(points.USED)) if points.get_points_rows(order) else 0
	if wanted <= 0:
		return
	from commera.commera_b2b.offline import OFFLINE_METHODS

	# One customer's points are taken one order at a time.
	frappe.db.get_value("Customer", order.customer, "name", for_update=True)
	program = points.get_program(order.customer, order.company)
	available = points.get_points(order.customer, program.name, order.company) if program else 0
	if wanted > available:
		mode = order.get("custom_ecommerce_payment_mode")
		# A gateway took the money for the rest already: the order stands, and holds what is left.
		if not mode or mode in (COD_PAYMENT_MODE, *OFFLINE_METHODS):
			frappe.throw(_("You have {0} loyalty points.").format(available))
		wanted = available
	if wanted > 0:
		write_hold(order, program.name, wanted)


def get_points_shortfall(quotation) -> str | None:
	"""Why the cart's points can no longer be held: another order took them since. The customer stays locked
	until this cart is ordered."""
	wanted = cint(quotation.get(points.USED)) if points.get_points_rows(quotation) else 0
	if wanted <= 0:
		return None
	with latest_committed_reads():
		frappe.db.get_value("Customer", quotation.party_name, "name", for_update=True)
		program = points.get_program(quotation.party_name, quotation.company)
		left = read_points_left(quotation.party_name, program.name, quotation.company) if program else 0
	if wanted <= left:
		return None
	return _("The cart uses {0} loyalty points and {1} are left.").format(wanted, max(left, 0))


def read_points_left(customer: str, program: str, company: str) -> int:
	"""ERPNext's balance, read under a lock: a plain read would keep what this transaction saw first."""
	filters = {
		"customer": customer,
		"loyalty_program": program,
		"company": company,
		"expiry_date": [">=", today()],
	}
	rows = frappe.db.get_values("Loyalty Point Entry", filters, "loyalty_points", for_update=True)
	return sum(cint(row[0]) for row in rows)


def follow_closing(order, method=None):
	"""Sales Order before_change: ERPNext closes and reopens with db_set, which runs no other hook. A closed
	order is billed no further, so its points go back; reopened, it takes them again."""
	if cint(order.get(points.USED)) <= 0 or order.docstatus != 1:
		return
	was_closed = frappe.db.get_value("Sales Order", order.name, "status") == "Closed"
	if order.status == "Closed" and not was_closed:
		release(order.name)
	elif was_closed and order.status != "Closed":
		program = points.get_program(order.customer, order.company)
		left = get_points_left(order.name) if program else 0
		if left > 0:
			left = min(left, points.get_points(order.customer, program.name, order.company))
		release(order.name)
		if left > 0 and flt(order.per_billed) < 100:
			write_hold(order, program.name, left)


def write_hold(order, program: str, amount: int):
	entry = frappe.get_doc(
		{
			"doctype": "Loyalty Point Entry",
			"loyalty_program": program,
			"loyalty_program_tier": frappe.db.get_value("Customer", order.customer, "loyalty_program_tier"),
			"customer": order.customer,
			"invoice_type": HOLD_TYPE,
			"invoice": order.name,
			"loyalty_points": -amount,
			"purchase_amount": 0,  # nothing is spent yet: ERPNext adds this up to choose the buyer's level
			"expiry_date": NEVER,
			"posting_date": today(),
			"company": order.company,
		}
	)
	entry.insert(ignore_permissions=True)


def release(order_name: str):
	frappe.db.delete("Loyalty Point Entry", {"invoice_type": HOLD_TYPE, "invoice": order_name})


def release_on_cancel(order, method=None):
	"""Sales Order on_cancel."""
	release(order.name)


def get_points_orders(invoice) -> list[str]:
	"""The orders this invoice bills that paid part with points."""
	if not frappe.get_meta("Sales Order").has_field(points.USED):
		return []
	names = sorted({row.sales_order for row in invoice.items if row.get("sales_order")})
	if not names:
		return []
	filters = {"name": ["in", names], points.USED: [">", 0]}
	return frappe.get_all("Sales Order", filters=filters, pluck="name", order_by="name")


def get_points_left(order_name: str, invoice_name: str = "") -> int:
	"""The order's points no other submitted invoice redeemed."""
	wanted = cint(frappe.db.get_value("Sales Order", order_name, points.USED))
	invoices = frappe.get_all(
		"Sales Invoice Item",
		filters={"sales_order": order_name, "docstatus": 1, "parent": ["!=", invoice_name or ""]},
		pluck="parent",
		distinct=True,
	)
	# The points a credit note gave back are the customer's again, not the order's.
	filters = {"name": ["in", invoices or [""]], "is_return": 0}
	return max(wanted - sum(frappe.get_all("Sales Invoice", filters=filters, pluck="loyalty_points")), 0)


def redeem_on_invoice(invoice, method=None):
	"""Sales Invoice before_validate: ERPNext checks the balance, so the holds go first."""
	if invoice.get("is_return") or invoice.docstatus == 2:
		return
	orders = get_points_orders(invoice)
	if not orders:
		return
	for order in orders:
		release(order)
	points.drop_rows(invoice)
	program = points.get_program(invoice.customer, invoice.company)
	wanted = sum(get_points_left(order, invoice.name) for order in orders)
	if program and wanted:
		available = points.get_points(invoice.customer, program.name, invoice.company)
		factor = flt(program.conversion_factor)
		invoice.set_missing_values()
		total = count_total(invoice)
		wanted = min(wanted, available)
		if points.money(wanted * factor) > total:
			wanted = int(total / factor)
	invoice.redeem_loyalty_points = 1 if program and wanted else 0
	invoice.loyalty_points = wanted if program else 0
	if invoice.redeem_loyalty_points:
		invoice.loyalty_program = program.name
		invoice.loyalty_amount = points.money(wanted * flt(program.conversion_factor))
		invoice.loyalty_redemption_account = program.expense_account
		invoice.loyalty_redemption_cost_center = program.cost_center or invoice.get("cost_center")
	else:
		invoice.loyalty_amount = 0


def hold_again_for_draft(invoice, method=None):
	"""Sales Invoice on_update: a draft redeems nothing yet, so its orders keep their points held."""
	if invoice.docstatus == 0:
		hold_again(invoice)


def hold_again(invoice, method=None):
	"""Sales Invoice on_submit (a partial invoice leaves points to bill), on_cancel (ERPNext removed the
	redemption, the order still uses its points) and, through hold_again_for_draft, on_update."""
	if invoice.get("is_return"):
		return
	program = points.get_program(invoice.customer, invoice.company)
	if not program:
		return
	for order_name in get_points_orders(invoice):
		order = frappe.get_doc("Sales Order", order_name)
		left = get_points_left(order_name)
		release(order_name)
		billed = invoice.docstatus == 1 and flt(order.per_billed) >= 100
		if order.docstatus == 1 and order.status != "Closed" and left > 0 and not billed:
			write_hold(order, program.name, left)
