# //// Neoffice — added file (no upstream equivalent)
"""What reaches a plugin's service, and what its user may not do in the dashboard."""

from datetime import datetime

import frappe
from frappe.utils import cstr

from commera import plugin_events as upstream


def keep_apart_from_a_deleted_order(event_key: str, reference_doctype: str, reference_name: str | int) -> str:
	"""A deleted order's number goes to the next one while its events are kept for good: upstream took the
	new order's events for the old one's (no email, no webhook, no push). Their keys end with the time it was made."""
	if reference_doctype != "Sales Order":
		return event_key
	fired_at = frappe.db.get_value("Commera Event", event_key, "creation")
	if not fired_at or not is_of_a_deleted_order(fired_at, reference_name):
		return event_key
	placed_at = frappe.db.get_value("Sales Order", reference_name, "creation")
	return f"{event_key}-{placed_at:%Y%m%d%H%M%S}"


def is_of_a_deleted_order(fired_at: datetime, sales_order: str | int) -> bool:
	"""An event older than the order that bears its number was fired for an order since deleted."""
	placed_at = frappe.db.get_value("Sales Order", sales_order, "creation")
	return bool(placed_at) and fired_at < placed_at


# See ACCOUNT_MARK_FIELD
def get_service_mark() -> dict:
	"""The mark of the plugins' account, empty where User has no such choice: the save would be refused."""
	field = frappe.get_meta("User").get_field(upstream.ACCOUNT_MARK_FIELD)
	if field and upstream.SERVICE_MARK in (field.options or "").split("\n"):
		return {upstream.ACCOUNT_MARK_FIELD: upstream.SERVICE_MARK}
	return {}


# The account holds the shop's business rights: nobody signs in with it
def refuse_plugin_user_login(login_manager):
	"""on_login: Frappe runs it before the session is made, whether by a password, a link, OAuth or `bench browse`."""
	# The database finds the account under another case or accent: compare the name it answers.
	if frappe.db.get_value("User", login_manager.user, "name") == upstream.PLUGINS_USER:
		login_manager.fail("User disabled or missing", user=upstream.PLUGINS_USER)


# An API key or a token opens no session, so it never reaches on_login
def refuse_plugin_user_request():
	"""auth_hooks: Frappe runs it once the request's key or token has named its user."""
	if frappe.session.user == upstream.PLUGINS_USER:
		raise frappe.AuthenticationError


# A parcel refused at the door comes back unpaid: its credit note brings the invoice to zero, which
# upstream reads here as an order somebody paid.
def drop_unpaid_returns(order_names: list[str]) -> list[str]:
	"""The orders given back whole are taken out, a deposit paid or not."""
	from commera.orders.neo_payments import read_credited_off
	from commera.orders.packages import payable_total
	from commera.orders.status import get_fulfilment_status

	credited = read_credited_off(order_names, own=True)
	fields = ["name", "grand_total", "rounded_total", "disable_rounded_total", "rounding_adjustment"]
	orders = frappe.get_all("Sales Order", {"name": ["in", list(credited) or [""]]}, fields)
	unpaid = {
		row.name
		for row in orders
		if credited[cstr(row.name)] >= payable_total(row) - 0.01
		or get_fulfilment_status(row.name) == "Returned"
	}
	return [name for name in order_names if name not in unpaid]
