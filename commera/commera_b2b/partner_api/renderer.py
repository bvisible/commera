# //// Neoffice — added file (no upstream equivalent). `/partner/v1/...`: the partner API's door.
"""`/partner/v1/...`, the partner API's door: a page renderer so the address is the contract's and X-API-Key is read here alone.
Shut (404) until the merchant ticks "Partner API"; JSON in English with one error shape; openapi.yaml is the contract."""

import json
import os
import time

import frappe
from frappe.website.page_renderers.base_renderer import BaseRenderer
from werkzeug.wrappers import Response

from commera import closure
from commera.commera_b2b.partner_api import access as partner_access
from commera.commera_b2b.partner_api import catalogue, counter, journal, orders, v1
from commera.commera_b2b.partner_api.access import ApiError

ROOT = "partner/v1"
SPEC = os.path.join(os.path.dirname(__file__), "openapi.yaml")
# (first path segment, with an id after it?) -> (journal route, scope, {method: handler})
ROUTES = {
	("products", False): (
		"products",
		"scope_catalogue",
		{"GET": lambda access, args, rest: v1.list_products(access, args)},
	),
	("products", True): (
		"products/{code}",
		"scope_catalogue",
		{"GET": lambda access, args, rest: v1.get_product(access, rest)},
	),
	("orders", False): (
		"orders",
		{"GET": "scope_orders", "POST": "scope_send_orders"},  # reading orders and sending one are two scopes
		{
			"GET": lambda access, args, rest: v1.list_orders(access, args),
			"POST": lambda access, args, rest: orders.send(access, args, rest),
		},
	),
	("addresses", False): (
		"addresses",
		"scope_send_orders",
		{"GET": lambda access, args, rest: orders.list_addresses(access, args, rest)},
	),
	("orders", True): (
		"orders/{id}",
		"scope_orders",
		{"GET": lambda access, args, rest: v1.get_order(access, rest)},
	),
}


def _json(status, payload, headers=None):
	response = Response(
		json.dumps(payload, default=str), status=status, content_type="application/json; charset=utf-8"
	)
	response.headers["Cache-Control"] = "no-store"
	response.headers["X-Content-Type-Options"] = "nosniff"
	response.headers["X-Robots-Tag"] = "noindex"
	for name, value in (headers or {}).items():
		response.headers[name] = value
	return response


def _error(status, code, message, headers=None, details=None):
	body = {"code": code, "message": message}
	if details:
		body["details"] = details
	return _json(status, {"error": body}, headers)


def is_shut(page) -> bool:
	"""What a closed shop refuses here for the old shop, whose own engine answers a partner until this one is ticked."""
	what = page.path[len(ROOT) :].strip("/").split("/", 1)[0] if page.path.startswith(ROOT + "/") else ""
	return (what == "products" or (what, frappe.request.method) == ("orders", "POST")) and bool(
		closure.find()
	)


class PartnerApiRenderer(BaseRenderer):
	def can_render(self):
		if self.path != ROOT and not self.path.startswith(ROOT + "/"):
			return False
		return partner_access.enabled() or is_shut(self)

	def render(self):
		previous = frappe.local.lang
		frappe.local.lang = "en"  # the contract is in English; ERPNext's own sentences too
		started, self.access, self.route = time.monotonic(), None, None
		try:
			response = self.handle()
		except ApiError as error:
			response = _error(error.status, error.code, error.message, error.headers, error.details)
		except Exception:
			frappe.db.rollback()
			frappe.log_error("Partner API failed", frappe.get_traceback())
			response = _error(
				500, "internal_error", "Something went wrong on our side. The team has been told."
			)
		finally:
			frappe.local.lang = previous
		if self.access and self.route:
			journal.record(self.access, frappe.request.method, self.route, response.status_code, started)
		return response

	def handle(self):
		if not partner_access.enabled():
			raise catalogue.shop_closed()
		rest = self.path[len(ROOT) :].strip("/")
		method = frappe.request.method
		if rest in ("", "openapi.yaml"):
			return self.public(rest, method)
		parts = rest.split("/", 1)
		route = ROUTES.get((parts[0], len(parts) == 2 and bool(parts[1])))
		if not route:
			raise ApiError(404, "not_found", "No such address. See openapi.yaml.")
		label, scope, handlers = route
		if method not in handlers:
			raise ApiError(
				405,
				"method_not_allowed",
				f"Use {', '.join(sorted(handlers))} here.",
				{"Allow": ", ".join(sorted(handlers))},
			)
		self.access = partner_access.authenticate(frappe.get_request_header("X-API-Key"), counter.peer_ip())
		self.route = label
		partner_access.check_quota(self.access)
		orders.check_owner(self.access)  # a reading too: what a key reads is what its owner could read
		scope = scope[method] if isinstance(scope, dict) else scope
		if not self.access.get(scope):
			raise ApiError(403, "scope_missing", f"This key may not use {scope.removeprefix('scope_')}.")
		if parts[0] == "products":
			catalogue.refuse_while_closed(self.access)
		answer = handlers[method](self.access, frappe.request.args, parts[1] if len(parts) == 2 else None)
		# a write answers with its own status
		status, payload = answer if isinstance(answer, tuple) else (200, answer)
		partner_access.record_use(self.access)
		return _json(status, payload)

	def public(self, rest, method):
		"""The two addresses that need no key: the index and the contract."""
		if method != "GET":
			raise ApiError(405, "method_not_allowed", "Use GET here.", {"Allow": "GET"})
		if rest == "":
			return _json(
				200,
				{
					"name": "Commera partner API",
					"version": "v1",
					"contract": frappe.utils.get_url(f"/{ROOT}/openapi.yaml"),
				},
			)
		with open(
			SPEC, "rb"
		) as handle:  # nosemgrep: frappe-semgrep-rules.rules.security.frappe-security-file-traversal
			content = handle.read()
		response = Response(content, content_type="application/yaml; charset=utf-8")
		response.headers["Cache-Control"] = "public, max-age=300"
		return response
