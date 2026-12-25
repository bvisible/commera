# Copyright (c) 2026, company@bwhstudios.com and contributors
# For license information, please see license.txt

from contextlib import nullcontext

import frappe
from bwh_payments_core.engine.payment_request import (
	CLOSED_STATUSES,  # //// Neoffice — see take_late_payment
	GatewayPaymentRequestMixin,
)
from frappe.model.document import Document
from frappe.utils import flt

from commera.commera_payment_gateways import lost_refunds  # //// Neoffice — see update_pending_refunds
from commera.commera_swiss_payments.twint_account import paid_to  # //// Neoffice — see create_session
from commera.core import latest_committed_reads
from commera.localization.street import get_street_line  # //// Neoffice — see get_customer_details

RETURN_ENDPOINT = "/api/method/commera.commera_payment_gateways.api.return_from_gateway"


class GatewayPaymentRequest(Document, GatewayPaymentRequestMixin):
	return_endpoint = RETURN_ENDPOINT

	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		amount: DF.Currency
		cancel_url: DF.Data | None
		capture_payment_entry: DF.Link | None
		company: DF.Link | None
		currency_code: DF.Link
		customer_address: DF.Link | None
		customer_email: DF.Data | None
		customer_forenames: DF.Data | None
		customer_phone: DF.Data | None
		customer_ref: DF.Link | None
		customer_surname: DF.Data | None
		erpnext_payment_request: DF.Link | None
		failure_url: DF.Data | None
		gateway: DF.Link
		gateway_transaction_ref: DF.Data | None
		last_webhook_event_id: DF.Data | None
		order_ref: DF.Data | None
		order_url: DF.SmallText | None
		ref_docname: DF.DynamicLink
		ref_doctype: DF.Link
		refund_amount: DF.Currency
		refund_id: DF.SmallText | None
		refund_payment_entries: DF.SmallText | None
		status: DF.Literal[
			"Pending", "Paid", "Not Paid", "Cancelled", "Expired", "Partially Refunded", "Refunded"
		]
		status_reason: DF.SmallText | None
		status_reason_code: DF.Data | None
		success_url: DF.Data | None
	# end: auto-generated types

	@frappe.whitelist()
	def sync_status(self):
		return super().sync_status()

	@frappe.whitelist()
	def sync_refunds(self):
		return super().sync_refunds()

	def refund(self, amount: float | None = None, payment_entry: str | None = None) -> dict:
		# The Payment Entry hook supplies the amount in account currency.
		if amount is not None and payment_entry and self.ref_doctype == "Sales Order":
			currency, exchange_rate = frappe.db.get_value(
				"Payment Entry", payment_entry, ["paid_from_account_currency", "source_exchange_rate"]
			) or (None, None)
			if currency and self.currency_code and currency != self.currency_code:
				order_rate = frappe.db.get_value(
					"Sales Order",
					{"name": self.ref_docname, "currency": self.currency_code},
					"conversion_rate",
				)
				if order_rate:
					amount = amount * flt(exchange_rate or 1) / flt(order_rate)
		return super().refund(amount, payment_entry=payment_entry)

	# //// Neoffice — a refund a person said was sent (gateway_refund.py) has no id: the one the provider names is that one,
	# //// where the engine would record the same money a second time.
	def record_external_refund(self, refund_id: str, amount: float):
		said = {"payment_request": self.name, "status": "Processed", "refund_id": ["is", "not set"]}
		if amount is not None:
			said["amount"] = flt(amount)
		if name := frappe.db.get_value("Gateway Refund", said, order_by="creation asc"):
			refund = frappe.get_doc("Gateway Refund", name)
			refund.flags.named_by_the_provider = refund_id  # the engine tells it the status next
			return refund
		return super().record_external_refund(refund_id, amount)

	# //// Neoffice — the vendored engine does not say which company is paid: TWINT has an account for each.
	def create_session(self):
		with paid_to(self.company):
			super().create_session()

	# //// Neoffice — the vendored engine leaves out the postcode, which PayPal's card form then asks for again, and the
	# //// house number where the site keeps it apart from the street (erpnextswiss).
	def get_customer_details(self) -> dict:
		details = super().get_customer_details()
		if details["address"]:
			address = frappe.get_cached_doc("Address", self.customer_address)
			details["address"] |= {"line1": get_street_line(address), "pincode": address.pincode}
		return details

	# //// Neoffice — a refund never answered keeps the engine from reading the provider's own list: it is settled first.
	def update_pending_refunds(self):
		lost_refunds.look_up(self.name)
		super().update_pending_refunds()

	def lock_row(self):
		with latest_committed_reads():
			return super().lock_row()

	# //// Neoffice — added method (no upstream equivalent). The engine never looks again at a request it closed, and its
	# //// provider may still take the money: another card on its page after a refused one, a payment confirmed days later.
	def take_late_payment(self, transaction_ref: str | None = None):
		"""The closed request is paid after all: it is booked, or becomes its order, as any other."""
		self.lock_row()
		if self.status not in CLOSED_STATUSES:
			return
		self.status = "Paid"
		self.status_reason_code = "paid_late"
		self.gateway_transaction_ref = self.gateway_transaction_ref or transaction_ref
		self.save(ignore_permissions=True)

	def get_pending_refund_amount(self):
		if self.flags.for_update:
			return read_pending_refund_amount(self.name, for_update=True)
		return super().get_pending_refund_amount()


def read_pending_refund_amount(payment_request: str, *, for_update: bool = False) -> float:
	return sum(
		flt(row.amount)
		for row in read_gateway_refunds([payment_request], pending_only=True, for_update=for_update)
	)


def read_gateway_refunds(payment_requests, *, pending_only=False, for_update=False):
	if not payment_requests:
		return ()
	filters = {"payment_request": ["in", payment_requests]}
	if pending_only:
		filters["status"] = "Pending"
	# Gateway callbacks can hold a refund row while waiting for the request row.
	with latest_committed_reads() if for_update else nullcontext():
		return frappe.db.get_values(
			"Gateway Refund",
			filters,
			["payment_request", "payment_entry", "status", "amount"],
			as_dict=True,
			for_update=for_update,
			wait=False,
		)
