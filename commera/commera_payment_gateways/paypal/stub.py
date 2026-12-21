# //// Neoffice — added file (no upstream equivalent). PayPal in memory, for tests.
"""Call reset() in setUp. It answers as the REST API does for the calls the connector makes."""

import copy
import hashlib
from typing import ClassVar

import frappe

from commera.commera_payment_gateways.paypal.client import BasePayPalClient, PayPalRefused

# The one secret the fake refuses, as PayPal refuses a wrong key.
WRONG_SECRET = "wrong-secret"


class StubPayPalClient(BasePayPalClient):
	orders: ClassVar[dict[str, dict]] = {}
	refunds: ClassVar[dict[str, dict]] = {}
	created: ClassVar[list[tuple[dict, str]]] = []
	captures: ClassVar[list[tuple[str, str]]] = []
	refunded: ClassVar[list[tuple[str, dict, str]]] = []
	refused_capture: ClassVar[str | None] = None
	next_capture_status: ClassVar[str] = "COMPLETED"
	next_refund_status: ClassVar[str] = "COMPLETED"

	def __init__(
		self, client_id: str | None = None, client_secret: str | None = None, mode: str | None = None
	):
		self.client_secret = client_secret

	@classmethod
	def reset(cls):
		cls.orders = {}
		cls.refunds = {}
		cls.created = []
		cls.captures = []
		cls.refunded = []
		cls.refused_capture = None
		cls.next_capture_status = "COMPLETED"
		cls.next_refund_status = "COMPLETED"

	@classmethod
	def approve(cls, order_id: str):
		"""The buyer says yes on PayPal's page."""
		cls.orders[order_id]["status"] = "APPROVED"

	@staticmethod
	def sign(webhook_id: str, payload: bytes) -> str:
		return hashlib.sha256(webhook_id.encode() + payload).hexdigest()

	def check_credentials(self) -> None:
		if self.client_secret == WRONG_SECRET:
			raise PayPalRefused("Client Authentication failed", issue="invalid_client", status_code=401)

	def create_order(self, body: dict, request_id: str) -> dict:
		self.created.append((body, request_id))
		order_id = f"O{frappe.generate_hash(length=16).upper()}"
		self.orders[order_id] = {
			"id": order_id,
			"status": "PAYER_ACTION_REQUIRED",
			"purchase_units": copy.deepcopy(body["purchase_units"]),
			"links": [{"rel": "payer-action", "href": f"https://paypal.test/checkoutnow?token={order_id}"}],
		}
		return copy.deepcopy(self.orders[order_id])

	def get_order(self, order_id: str) -> dict:
		if order_id not in self.orders:
			raise PayPalRefused("No such order", issue="INVALID_RESOURCE_ID", status_code=404)
		return copy.deepcopy(self.orders[order_id])

	def capture_order(self, order_id: str, request_id: str) -> dict:
		self.captures.append((order_id, request_id))
		order = self.orders[order_id]
		if self.refused_capture:
			raise PayPalRefused("Refused", issue=self.refused_capture, status_code=422)
		if order["status"] != "APPROVED":
			raise PayPalRefused("Not approved", issue="ORDER_NOT_APPROVED", status_code=422)
		unit = order["purchase_units"][0]
		capture = {"id": f"C{order_id}", "status": self.next_capture_status, "amount": dict(unit["amount"])}
		unit["payments"] = {"captures": [capture]}
		order["status"] = "COMPLETED"
		return copy.deepcopy(order)

	def refund_capture(self, capture_id: str, body: dict, request_id: str) -> dict:
		self.refunded.append((capture_id, body, request_id))
		refund = {
			"id": f"R{frappe.generate_hash(length=12).upper()}",
			"status": self.next_refund_status,
			"amount": dict(body["amount"]),
		}
		self.refunds[refund["id"]] = refund
		if refund["status"] in ("COMPLETED", "PENDING"):
			unit = self.orders[capture_id[1:]]["purchase_units"][0]
			unit["payments"].setdefault("refunds", []).append(refund)
		return copy.deepcopy(refund)

	def get_refund(self, refund_id: str) -> dict:
		return copy.deepcopy(self.refunds[refund_id])

	def verify_webhook(self, proof: dict, webhook_id: str, payload: bytes) -> bool:
		return proof.get("transmission_sig") == self.sign(webhook_id, payload)
