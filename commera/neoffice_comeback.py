# //// Neoffice — added file (no upstream equivalent)
"""The shop's own messages on the ERP's page « Bring back » (neoffice_theme, hook `neoffice_comeback_rows`), with their
switch. They stay the shop's: they are written, edited and sent here."""

import frappe
from frappe import _
from frappe.utils import cint, comma_and, cstr

from commera.automation import quest_flows
from commera.automation.engine import quest_is_installed
from commera.automation.quest_nodes import EMAIL_TEMPLATE, FOLLOW_UP, QUOTE_REMINDER, STORE_EMAIL
from commera.automation.reference_flows import DEFAULT_DELAY_HOURS
from commera.commera_payment_gateways.payment_modes import get_shop_company

SPACE = "sales"
SECTION = "shop"
TO_CUSTOMERS = (FOLLOW_UP, STORE_EMAIL, EMAIL_TEMPLATE, QUOTE_REMINDER)


def rows(space: str, company: str) -> list[dict]:
	if space != SPACE or not quest_is_installed() or company != get_shop_company():
		return []
	found = [
		row
		for row in quest_flows.workflows_without_their_runs()
		if quest_flows.is_shop_flow(row.get("draft") or {})
	]
	reminder = next((row for row in found if is_cart_reminder(row)), None)
	return [cart_reminder(reminder)] + [
		message(row) for row in found if row is not reminder and emails_to_customers(row)
	]


def is_cart_reminder(row: dict) -> bool:
	return any(
		trigger.get("id") == quest_flows.RECOVERY_TRIGGER for trigger in quest_flows.triggers_of(row["draft"])
	)


def emails_to_customers(row: dict) -> list[dict]:
	"""The steps that write to a customer. A store email with an address of its own writes to the merchant."""
	found = []
	for step in quest_flows.steps_of(row.get("draft") or {}):
		to = cstr(frappe.parse_json(step.get("configJson") or "{}").get("recipient_email"))
		if step.get("operation") in TO_CUSTOMERS and (not to or "{{" in to):
			found.append(step)
	return found


def cart_reminder(row: dict | None) -> dict:
	hours, _audience, customized = (
		quest_flows.recovery_parameters(row) if row else (DEFAULT_DELAY_HOURS, None, False)
	)
	if customized:
		said = _("By email, as set in its automation")
	elif hours == 1:
		said = _("By email, one hour after the cart was left")
	else:
		said = _("By email, {0} hours after the cart was left").format(hours)
	may_edit = frappe.has_permission("Commera Settings", "write")
	return {
		"key": "shop_cart_reminder",
		"section": SECTION,
		"icon": "shopping-cart",
		"label": _("Remind of a cart left behind"),
		"said": said,
		"on": is_on(row),
		"switch": switch_cart_reminder if may_edit and may_switch(row) else None,
		"ask": quest_flows.take_over_question(row),
		"open": "/commera/settings/checkout" if may_edit else None,
	}


def message(row: dict) -> dict:
	mine = may_switch(row)
	return {
		"key": f"shop_{row['id']}",
		"section": SECTION,
		"icon": "mail",
		"label": cstr(row["draft"].get("name")) or row["id"],
		"said": when(row),
		"on": is_on(row),
		"switch": (lambda on, agreed=False: quest_flows.set_enabled(row["id"], on, agreed)) if mine else None,
		"ask": quest_flows.take_over_question(row),
		"open": f"/commera/automations/{row['id']}" if mine else None,
	}


def when(row: dict) -> str:
	"""The days each email leaves on. Steps that branch have no single day: only the number of emails is said."""
	steps = (row.get("draft") or {}).get("steps") or []
	writes = emails_to_customers(row)
	minutes, days = 0, []
	for step in steps:
		minutes += cint(step.get("durationMinutes")) if step.get("kind") == "wait" else 0
		if step in writes:
			days.append(minutes // quest_flows.DAY)
	if len(days) != len(writes):
		return _("Emails: {0}").format(len(writes))
	if days == [0]:
		return _("By email, at once")
	if days == [1]:
		return _("By email, after one day")
	return _("By email, after {0} days").format(comma_and([str(day) for day in days], add_quotes=False))


def is_on(row: dict | None) -> bool:
	return bool(row and row.get("status") == "active")


def may_switch(row: dict | None) -> bool:
	return quest_flows.available() and (row is None or quest_flows.may_manage(row))


def switch_cart_reminder(on: bool, agreed: bool = False) -> None:
	from commera.api.admin.abandoned_checkouts import save_recovery_settings

	save_recovery_settings(enabled=on, take_over=agreed)
