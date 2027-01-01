# //// Neoffice — added file (no upstream equivalent)
"""What the shop answers to the ERP's returns window (neoffice_theme `logistics/customer_return.py`, its hook
`neo_shop_return`) for a parcel of a web order. The window writes the return and asks the shop for what is its own."""

from contextlib import contextmanager

import frappe
from frappe import _
from frappe.utils import cstr, flt

from commera import refunds
from commera.commera_b2b.offline import OfflineMethod
from commera.commera_payment_gateways.connectors import get_gateway_class
from commera.commera_payment_gateways.lost_refunds import look_up_for_order
from commera.commera_payment_gateways.payment_entry import is_manual_refund_gateway
from commera.commera_swiss_payments.gateway import IntentGateway
from commera.orders import exchanges, till
from commera.orders.copied_discount import share
from commera.orders.neo_delivery_note import count_the_goods_alone
from commera.orders.payments import (
	REFUND_ORDER_REMARK_PREFIX,
	can_record_payment,
	require_payment_permission,
)
from commera.orders.refunds import get_refund_status, refund_order
from commera.orders.return_requests import DEFAULT_REASONS, DOCTYPE, OPEN, read_photo_urls
from commera.orders.returned_delivery import read_delivery_left, restore_delivery_rows, take_delivery_rows
from commera.orders.sent_refunds import already_given_back, book_sent_refund, get_sent_refund, is_given_back
from commera.platform.compat import make_sales_return
from commera.platform.session import system_user_session
from commera.sdk import STORE_ORDER_TYPE

# The window has six reasons of its own (return_fields.RETURN_REASONS); ours, in the same order as DEFAULT_REASONS.
OTHER = "Other"
WINDOW_REASONS = ("Damaged", "Wrong size or colour", OTHER, "Did not suit")


def get_shop_return(delivery_note):
	"""The answer for this parcel, or None when it is not the parcel of one web order."""
	names = {row.against_sales_order for row in delivery_note.items if row.against_sales_order}
	if len(names) != 1:
		return None
	filters = {"name": names.pop(), "order_type": STORE_ORDER_TYPE}
	fields = ["name", "language", "company", "currency", "custom_is_store_pickup"]
	order = frappe.db.get_value("Sales Order", filters, fields, as_dict=True)
	return ShopReturn(delivery_note, order) if order else None


def is_provider(mode_of_payment: str | None) -> bool:
	gateway = get_gateway_class(mode_of_payment)
	if gateway is None or issubclass(gateway, OfflineMethod):
		return False
	return not is_manual_refund_gateway(mode_of_payment)


def gives_back_no_more(receipt) -> bool:
	"""The payments app's providers give back one payment once: a second part goes back another way."""
	gateway = get_gateway_class(receipt.mode_of_payment)
	if gateway is None or not issubclass(gateway, IntentGateway):
		return False
	if is_given_back(receipt.reference_no):
		return True
	filters = {"order_ref": receipt.reference_no, "gateway": receipt.mode_of_payment}
	return flt(frappe.db.get_value("Gateway Payment Request", filters, "refund_amount")) > 0


class ShopReturn:
	def __init__(self, delivery_note, order):
		self.delivery_note = delivery_note
		self.order = order

	@contextmanager
	def one_at_a_time(self):
		"""The order's money lock, for all the window does: Refund on the order's page waits its turn, and the other way."""
		taken = refunds.acquire_order(self.order.name, wait=refunds.SHIPPING_WAIT)
		try:
			yield
		finally:
			if taken:
				refunds.release_order(self.order.name)

	# ---- the goods ----

	def read_request(self, name: str) -> dict | None:
		"""What the buyer asked to send back from this parcel, in the window's own words."""
		filters = {"name": name, "delivery_note": self.delivery_note.name, "status": ["in", OPEN]}
		if not frappe.db.exists(DOCTYPE, filters) or not frappe.has_permission(DOCTYPE, "read", name):
			return None
		request = frappe.get_doc(DOCTYPE, name)
		reasons = self.read_reasons()
		lines = []
		for row in request.items:
			said = cstr(row.reason).strip()
			reason = reasons.get(said, OTHER if said else "")
			detail = said if reason == OTHER else None
			lines.append(
				{"row": row.dn_detail, "qty": flt(row.qty), "reason": reason, "reason_detail": detail}
			)
		return {"lines": lines, "word": request.word}

	def read_told(self, return_note: str) -> dict | None:
		"""{"word", "photos"}: what the buyer wrote and showed of the goods this note took back, for who may read their
		request."""
		for request in frappe.get_all(DOCTYPE, {"return_delivery_note": return_note}, ["name", "word"]):
			if frappe.has_permission(DOCTYPE, "read", request.name):
				photos = read_photo_urls([request.name]).get(request.name, [])
				return {"word": request.word, "photos": photos}
		return None

	def read_reasons(self) -> dict[str, str]:
		"""{a reason as the buyer read it: the window's}. A request keeps it in the language of the page."""
		languages = {"en", self.order.language, frappe.db.get_single_value("System Settings", "language")}
		return {
			_(reason.msg, lang=lang): window
			for reason, window in zip(DEFAULT_REASONS, WINDOW_REASONS, strict=True)
			for lang in languages - {None, ""}
		}

	# ---- the invoice ----

	def read_invoice_lines(self, rows) -> dict[str, list[dict]]:
		"""{line of the parcel: the lines that bill it on the order's own invoices}, which name no parcel."""
		parcel_lines = {}
		for row in rows:
			if row.get("so_detail"):
				parcel_lines.setdefault(row.so_detail, []).append(row.name)
		if not parcel_lines:
			return {}
		line, invoice = frappe.qb.DocType("Sales Invoice Item"), frappe.qb.DocType("Sales Invoice")
		billed = (
			frappe.qb.from_(line)
			.join(invoice)
			.on(invoice.name == line.parent)
			.select(line.name, line.parent, line.so_detail, line.dn_detail, line.qty)
			.where(line.so_detail.isin(list(parcel_lines)))
			.where(invoice.docstatus == 1)
			.where(invoice.is_return == 0)
			.orderby(invoice.creation)
		).run(as_dict=True)
		found = {}
		for row in billed:
			if row.dn_detail:  # an invoice of the parcel: the window reads it by itself
				continue
			for name in parcel_lines[row.so_detail]:
				entry = {"row": row.name, "invoice": row.parent, "qty": flt(row.qty)}
				found.setdefault(name, []).append(entry)
		return found

	def make_credit_note(self, invoice: str):
		"""ERPNext's own, unsaved: the window keeps the lines that came back."""
		with system_user_session():
			return make_sales_return(invoice)

	def read_delivery(self, invoice: str) -> float:
		"""What the buyer paid for the delivery and has not had back: due unless the person gives it back too."""
		return read_delivery_left(frappe.get_doc("Sales Invoice", invoice))

	def count_credit_note(self, credit_note, delivery: bool = False):
		"""`delivery`: what is left of it goes back with the goods."""
		credit_note.flags.returned_parcel = self.delivery_note.name  # see exchanges.find
		invoice = frappe.get_doc("Sales Invoice", credit_note.return_against)
		rows = []
		if delivery and read_delivery_left(invoice):
			restore_delivery_rows(credit_note, invoice)
			rows = take_delivery_rows(credit_note, invoice)
		count_the_goods_alone(credit_note, invoice, rows)
		# The share of a discount is counted when a note is saved: the window says its amount before.
		share(credit_note, invoice)

	def write_credit_note(self, credit_note):
		"""In the shop's name, as the return of a web order always had its credit note."""
		with system_user_session():
			credit_note.flags.ignore_permissions = True
			exchanges.keep_the_note_open(credit_note)
			credit_note.insert()
			credit_note.submit()
			exchanges.settle(credit_note)

	def settle_credit_note(self, invoice: str, credit_note: str):
		"""What the invoice still asks is taken off by the note, in the shop's name too."""
		with system_user_session():
			refunds.settle(invoice, credit_note)

	# ---- the money ----

	def is_provider(self, mode_of_payment: str | None) -> bool:
		"""Whether this mode of payment is a provider's: only the provider can give its money back. A transfer or
		an order on account is paid back by hand."""
		return is_provider(mode_of_payment)

	def read_online_refund(self) -> dict | None:
		"""The provider that can give money back on this order, and how much, for who may ask it. `sent`: it already did,
		`blocked`: why nothing more goes back until that is settled, `credit_note`: the return it was for."""
		if not can_record_payment(self.order.name):
			return None
		if sent := get_sent_refund(self.order.name):
			return {
				"mode_of_payment": sent.gateway,
				"available": sent.worth,
				"sent": True,
				"blocked": sent.doubt,
				"credit_note": sent.credit_note,
			}
		status = get_refund_status(self.order.name)
		if not status["can_refund"] or status["manual"]:
			return None
		receipt = frappe.db.get_value(
			"Payment Entry", status["receipt"], ["mode_of_payment", "reference_no"], as_dict=True
		)
		if self.gives_back_no_more(receipt):
			return None
		return {
			"mode_of_payment": receipt.mode_of_payment,
			"available": flt(status["refundable_amount"]) * (flt(status["receipt_conversion"]) or 1),
		}

	def gives_back_no_more(self, receipt) -> bool:
		return gives_back_no_more(receipt)

	def require_nothing_sent(self):
		"""Money that went back, or may have, is neither paid again by hand nor kept as the customer's credit."""
		if sent := get_sent_refund(self.order.name, for_update=True):
			require_payment_permission(
				self.order.name
			)  # who only receives the goods reads nothing of the money
			frappe.throw(sent.doubt or already_given_back(sent))

	def mark_refund(self, entry):
		"""A refund paid by hand, worded as Refund words its own: this is how the order's page finds it."""
		self.require_nothing_sent()
		receipt = get_refund_status(self.order.name)["receipt"]
		if receipt:
			paid_with = frappe.db.get_value("Payment Entry", receipt, "reference_no")
			entry.reference_no = paid_with or entry.reference_no
			# Money of the counter leaves the open drawer.
			capture = frappe.get_doc("Payment Entry", receipt)
			entry.update(till.give_back(self.order, capture, entry.mode_of_payment))
		entry.custom_remarks = 1
		entry.remarks = f"{REFUND_ORDER_REMARK_PREFIX}{self.order.name}"

	def refund_online(self, credit_note: str, amount: float) -> str:
		"""What the credit note owes, given back by the provider, as Refund does on the order: asked first, booked
		after. What it already sent is booked, never asked again. A part paid another way (a gift card) stays owed."""
		require_payment_permission(self.order.name)
		with refunds.order_money_lock(self.order.name):
			look_up_for_order(self.order.name)
			owed = {note.name: flt(note.open) for note in refunds.get_open_credit_notes(self.order.name)}
			if sent := get_sent_refund(self.order.name, for_update=True):
				self.require_same_refund(sent, owed, credit_note)
				return book_sent_refund(self.order.name, sent, credit_note)
			if credit_note not in owed:
				frappe.throw(_("{0} has no money left to give back.").format(credit_note))
			status = get_refund_status(self.order.name)
			amount = min(flt(amount), owed[credit_note]) / (flt(status.get("receipt_conversion")) or 1)
			amount = min(amount, flt(status["refundable_amount"]))
			return refund_order(self.order.name, amount, credit_note=credit_note)["payment_entry"]

	def require_same_refund(self, sent, owed: dict, credit_note: str):
		"""Money already sent pays the return it was sent for, not the one the person happens to settle."""
		if sent.doubt:
			frappe.throw(sent.doubt)
		alike = [name for name, amount in owed.items() if abs(amount - sent.worth) <= refunds.TOLERANCE]
		meant = [sent.credit_note] if sent.credit_note in owed else alike or [credit_note]
		if credit_note not in meant:
			frappe.throw(already_given_back(sent))
		if sent.worth > flt(owed.get(credit_note)) + refunds.TOLERANCE:
			frappe.throw(
				_(
					"{0} was already given back by {1}, more than {2} still owes: use Refund on the order for exactly"
					" that amount."
				).format(sent.said, sent.gateway, credit_note)
			)
