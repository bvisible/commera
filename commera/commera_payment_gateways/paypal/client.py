# //// Neoffice — added file (no upstream equivalent). PayPal's REST API (Orders v2): the calls the connector makes.
"""One client per call. Nothing here logs a payload or a token."""

import json
from abc import ABC, abstractmethod

import frappe
import requests
from bwh_payments_core.connectors import GatewayUnavailableError
from frappe import _

HOSTS = {"Live": "https://api-m.paypal.com", "Test": "https://api-m.sandbox.paypal.com"}
TIMEOUT_SECONDS = 20
WEBHOOKS_PATH = "/v1/notifications/webhooks"


class PayPalRefused(frappe.ValidationError):
	"""PayPal answered and refused: `issue` is its own word for the reason."""

	def __init__(self, message: str, issue: str | None = None, status_code: int | None = None):
		super().__init__(message)
		self.issue = issue
		self.status_code = status_code


class BasePayPalClient(ABC):
	@abstractmethod
	def check_credentials(self) -> None: ...

	@abstractmethod
	def create_order(self, body: dict, request_id: str) -> dict: ...

	@abstractmethod
	def get_order(self, order_id: str) -> dict: ...

	@abstractmethod
	def capture_order(self, order_id: str, request_id: str) -> dict: ...

	@abstractmethod
	def refund_capture(self, capture_id: str, body: dict, request_id: str) -> dict: ...

	@abstractmethod
	def get_refund(self, refund_id: str) -> dict: ...

	@abstractmethod
	def verify_webhook(self, proof: dict, webhook_id: str, payload: bytes) -> bool: ...

	@abstractmethod
	def list_webhooks(self) -> list[dict]: ...

	@abstractmethod
	def create_webhook(self, url: str, events: list[str]) -> dict: ...

	@abstractmethod
	def set_webhook_events(self, webhook_id: str, events: list[str]) -> dict: ...


class LivePayPalClient(BasePayPalClient):
	def __init__(self, client_id: str | None, client_secret: str | None, mode: str | None):
		# Anything but "Live" is the sandbox: a half-filled card never reaches real money.
		self.host = HOSTS["Live" if mode == "Live" else "Test"]
		self.auth = (client_id or "", client_secret or "")
		self.token = None

	def check_credentials(self) -> None:
		self.fetch_token()

	def create_order(self, body: dict, request_id: str) -> dict:
		return self.call("POST", "/v2/checkout/orders", body=body, request_id=request_id)

	def get_order(self, order_id: str) -> dict:
		return self.call("GET", f"/v2/checkout/orders/{order_id}")

	def capture_order(self, order_id: str, request_id: str) -> dict:
		return self.call("POST", f"/v2/checkout/orders/{order_id}/capture", body={}, request_id=request_id)

	def refund_capture(self, capture_id: str, body: dict, request_id: str) -> dict:
		return self.call(
			"POST", f"/v2/payments/captures/{capture_id}/refund", body=body, request_id=request_id
		)

	def get_refund(self, refund_id: str) -> dict:
		return self.call("GET", f"/v2/payments/refunds/{refund_id}")

	def verify_webhook(self, proof: dict, webhook_id: str, payload: bytes) -> bool:
		# The signature covers the bytes PayPal sent: the event is spliced in as received, never re-serialised.
		text = payload.decode("utf-8")
		json.loads(text)
		head = json.dumps({**proof, "webhook_id": webhook_id})[:-1]
		answer = self.send(
			"POST",
			"/v1/notifications/verify-webhook-signature",
			headers=self.headers(),
			data=f'{head}, "webhook_event": {text}}}'.encode(),
		)
		return answer.get("verification_status") == "SUCCESS"

	def list_webhooks(self) -> list[dict]:
		return self.call("GET", WEBHOOKS_PATH).get("webhooks") or []

	def create_webhook(self, url: str, events: list[str]) -> dict:
		webhook = self.call("POST", WEBHOOKS_PATH, body={"url": url, "event_types": name_events(events)})
		if not webhook.get("id"):
			raise GatewayUnavailableError(_("PayPal did not answer. Try again in a moment."))
		return webhook

	def set_webhook_events(self, webhook_id: str, events: list[str]) -> dict:
		change = {"op": "replace", "path": "/event_types", "value": name_events(events)}
		return self.call("PATCH", f"{WEBHOOKS_PATH}/{webhook_id}", body=[change])

	def fetch_token(self) -> str:
		answer = self.send(
			"POST", "/v1/oauth2/token", auth=self.auth, data={"grant_type": "client_credentials"}
		)
		self.token = answer.get("access_token")
		return self.token

	def headers(self) -> dict:
		return {
			"Authorization": f"Bearer {self.token or self.fetch_token()}",
			"Content-Type": "application/json",
		}

	def call(
		self, method: str, path: str, body: dict | list | None = None, request_id: str | None = None
	) -> dict:
		headers = {**self.headers(), "Prefer": "return=representation"}
		if request_id:
			headers["PayPal-Request-Id"] = request_id
		data = None if body is None else json.dumps(body)
		return self.send(method, path, headers=headers, data=data)

	def send(self, method: str, path: str, **kwargs) -> dict:
		try:
			response = requests.request(method, self.host + path, timeout=TIMEOUT_SECONDS, **kwargs)
		except requests.RequestException as error:
			raise GatewayUnavailableError(_("PayPal did not answer. Try again in a moment.")) from error
		if response.status_code == 429 or response.status_code >= 500:
			raise GatewayUnavailableError(_("PayPal did not answer. Try again in a moment."))
		if response.status_code >= 400:
			issue, reason = read_refusal(response)
			raise PayPalRefused(
				_("PayPal refused the request: {0}").format(reason),
				issue=issue,
				status_code=response.status_code,
			)
		try:
			return response.json() if response.content else {}
		except ValueError as error:
			raise GatewayUnavailableError(_("PayPal did not answer. Try again in a moment.")) from error


def name_events(events: list[str]) -> list[dict]:
	return [{"name": event} for event in events]


def read_refusal(response) -> tuple[str | None, str]:
	try:
		body = response.json()
	except ValueError:
		return None, str(response.status_code)
	details = body.get("details") or [{}]
	issue = details[0].get("issue") or body.get("name") or body.get("error")
	# The webhook API says what is wrong in `issue` alone; its `message` is only "Invalid data provided".
	reason = (
		details[0].get("description")
		or details[0].get("issue")
		or body.get("message")
		or body.get("error_description")
		or issue
	)
	return issue, reason or str(response.status_code)
