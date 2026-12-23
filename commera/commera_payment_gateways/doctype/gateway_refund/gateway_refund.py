# Copyright (c) 2026, company@bwhstudios.com and contributors
# For license information, please see license.txt

import sys  # //// Neoffice — see mark_failed

import frappe
from bwh_payments_core.engine.refund import GatewayRefundMixin, normalise_refund_status  # //// Neoffice
from bwh_payments_core.models import RefundResult  # //// Neoffice — see settle
from frappe import _  # //// Neoffice — see say_what_became_of_it
from frappe.model.document import Document
from frappe.utils import cint  # //// Neoffice — see say_what_became_of_it

# //// Neoffice — see lost_refunds.py
from commera.commera_payment_gateways import lost_refunds


class GatewayRefund(Document, GatewayRefundMixin):
	# begin: auto-generated types
	# This code is auto-generated. Do not modify anything in this block.

	from typing import TYPE_CHECKING

	if TYPE_CHECKING:
		from frappe.types import DF

		amount: DF.Currency
		currency: DF.Link | None
		error: DF.SmallText | None
		last_webhook_event_id: DF.Data | None
		payment_entry: DF.Data | None
		payment_request: DF.Link
		reference: DF.Data | None
		refund_id: DF.Data | None
		status: DF.Literal["Pending", "Processed", "Failed"]
	# end: auto-generated types

	# //// Neoffice — upstream marks Failed on any error of the call, silence included: the money may have left, and
	# //// the shop would send it again. Only a refusal fails; the rest stays Pending until lost_refunds.py knows.
	def mark_failed(self, error: str):
		if lost_refunds.was_refused(sys.exc_info()[1]):
			return super().mark_failed(error)
		self.error = error or "No answer"
		self.save(ignore_permissions=True)

	# //// Neoffice — a refund a person said was sent takes the id the provider names (record_external_refund). One the
	# //// provider says it failed is another row: the shop hears of it, and the money said sent is looked at again.
	def apply_gateway_status(self, status: str | None, event_id: str | None = None) -> bool:
		if not (refund_id := self.flags.pop("named_by_the_provider", None)):
			return super().apply_gateway_status(status, event_id)
		if normalise_refund_status(status) != "Failed":
			self.db_set("refund_id", refund_id)
			return False
		values = {"payment_request": self.payment_request, "refund_id": refund_id, "amount": self.amount}
		other = frappe.get_doc({"doctype": self.doctype, **values}).insert(ignore_permissions=True)
		return other.apply_gateway_status(status, event_id)

	# //// Neoffice — what became of a refund never answered. None: nothing left.
	def settle(self, result: RefundResult | None, quiet: bool = False):
		self.lock_row()
		if self.status != "Pending" or self.refund_id:
			return
		self.flags.update({"answered_late": True, "quiet": quiet})
		if result:
			self.apply_gateway_result(result)
			return
		self.status = "Failed"
		self.save(ignore_permissions=True)

	# //// Neoffice — the way out when the provider cannot be asked: a person looks there and says it here.
	@frappe.whitelist()
	def say_what_became_of_it(self, left: int):
		self.reload()  # the row as it is, not as the form sent it
		self.check_permission("write")
		lost_refunds.look_up(self.payment_request)
		self.reload()
		if self.status != "Pending" or self.refund_id:  # what the provider shows wins, and is kept
			frappe.msgprint(_("The provider has answered meanwhile: this refund is settled."))
			return
		if self.name not in {row.name for row in lost_refunds.get_lost_refunds(self.payment_request)}:
			frappe.throw(_("The provider is still being asked: try again in a few minutes."))
		self.settle(RefundResult(status="succeeded") if cint(left) else None)
