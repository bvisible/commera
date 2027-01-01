import frappe
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils.data import cstr

from commera import order_export  # //// Neoffice — the order as a spreadsheet
from commera.api.storefront import rate_limited_guest_api
from commera.platform.db import retry_on_deadlock
from commera.sdk import account
from commera.sdk.types import OrderTracking, ReturnOptions, ShopperOrderDetail


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=30, seconds=60 * 60, user_based=True)
@retry_on_deadlock
def cancel_order(name: str) -> ShopperOrderDetail:
	return account.cancel_order(cstr(name))


@frappe.whitelist(methods=["GET"])
@rate_limit(limit=300, seconds=60, user_based=True)
def get_return_options(name: str) -> ReturnOptions:
	return account.get_return_options(cstr(name))


@frappe.whitelist(methods=["POST"])
@rate_limit(limit=30, seconds=60 * 60, user_based=True)
@retry_on_deadlock
def request_return(
	name: str,
	items: list | str,
	word: str | None = None,  # //// Neoffice
	photos: list | str | None = None,  # //// Neoffice — data URLs of pictures
) -> ReturnOptions:  # permission-check: ok get_own_order: only the order's own account passes
	items = frappe.parse_json(items)
	if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
		frappe.throw(_("Items to return must be a list of objects."))
	return account.request_return(cstr(name), items, word, frappe.parse_json(photos))


# //// Neoffice — the shopper changes their mind before the goods are back.
@frappe.whitelist(methods=["POST"])
@rate_limit(limit=30, seconds=60 * 60, user_based=True)
def cancel_return_request(
	name: str, request: str
) -> ReturnOptions:  # permission-check: ok get_own_order: only the order's own account passes
	return account.cancel_return_request(cstr(name), cstr(request))


@frappe.whitelist(methods=["GET"])
@rate_limit(limit=300, seconds=60, user_based=True)
def get_invoice_url(name: str) -> str | None:
	return account.get_invoice_url(cstr(name))


# //// Neoffice — a file, not JSON: the order page links to it; refused to a visitor.
@frappe.whitelist(methods=["GET"])
@rate_limit(limit=30, seconds=60 * 60, user_based=True)
def download_order_xlsx(name: str) -> None:  # permission-check: ok only the order's own customer passes
	order_export.download_order_xlsx(cstr(name))


@rate_limited_guest_api("GET", limit=120, seconds=60 * 60)
def get_order_tracking(name: str, key: str | None = None) -> OrderTracking:
	return account.get_order_tracking(cstr(name), key)


@rate_limited_guest_api("POST", limit=10, seconds=60 * 60)
def send_order_link(order_number: str, email: str) -> str:
	return account.send_order_link(order_number, email)
