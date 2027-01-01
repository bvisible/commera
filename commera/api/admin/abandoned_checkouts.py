# Copyright (c) 2026, company@bwhstudios.com and contributors
# For license information, please see license.txt

import frappe
from frappe import _
from frappe.utils import cint, cstr

from commera.abandoned_checkout.recovery import AUDIENCE_ANYONE, get_recovery_url
from commera.abandoned_checkout.tracker import ABANDONED_CHECKOUT_DOCTYPE
from commera.automation import quest_flows  # //// Neoffice — the reminder is a Quest workflow
from commera.automation.engine import quest_runs_the_shop  # //// Neoffice — see get_recovery_settings
from commera.automation.reference_flows import (
	get_abandoned_checkout_flow_config,
	require_automation_engine,  # //// Neoffice
	update_abandoned_checkout_flow_config,
)
from commera.emails.notifications import seed_customer_emails, send_abandoned_checkout_email
from commera.search.spellings import anywhere  # //// Neoffice — names in every spelling

SETTINGS_DOCTYPE = "Commera Settings"


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_recovery_settings() -> dict:
	frappe.has_permission(SETTINGS_DOCTYPE, ptype="read", throw=True)
	if quest_runs_the_shop() and quest_flows.available():  # //// Neoffice — Quest holds the reminder
		return quest_flows.recovery_config()
	return get_abandoned_checkout_flow_config()


@frappe.whitelist(methods=["POST"])
def save_recovery_settings(
	enabled: bool | None = None,
	delay_hours: int | None = None,
	audience: str | None = None,
	take_over: bool | int = False,  # //// Neoffice — see automations.set_automation_enabled
) -> dict:
	frappe.has_permission(SETTINGS_DOCTYPE, ptype="write", throw=True)
	# //// Neoffice — the reminder is a Quest workflow; without Quest, Frappe 15 has nothing to save it in.
	if quest_runs_the_shop() and quest_flows.available():
		config = quest_flows.save_recovery(enabled, delay_hours, audience, take_over=bool(cint(take_over)))
	else:
		require_automation_engine()  # //// Neoffice — never in Frappe's engine where Quest runs the shop
		frappe.has_permission("Automation Flow", ptype="write", throw=True)
		config = update_abandoned_checkout_flow_config(
			enabled=enabled,
			delay_hours=delay_hours,
			audience=audience,
		)
	if enabled is not None:
		sync_abandoned_checkout_email_enabled(bool(config["enabled"]))
	return config


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_abandoned_checkouts(
	status: str | None = None,
	search: str | None = None,
	page: int = 1,
	page_length: int = 20,
) -> dict:
	frappe.has_permission(ABANDONED_CHECKOUT_DOCTYPE, ptype="read", throw=True)
	page = max(cint(page), 1)
	page_length = min(max(cint(page_length), 1), 100)
	filters = {}
	if status and status != "All":
		filters["status"] = cstr(status)
	or_filters = None
	if cleaned := cstr(search).strip():
		fields = ("email", "customer_name", "name")  # //// Neoffice — each in every spelling
		or_filters = anywhere(ABANDONED_CHECKOUT_DOCTYPE, cleaned, fields)
	rows = frappe.get_list(
		ABANDONED_CHECKOUT_DOCTYPE,
		filters=filters,
		or_filters=or_filters,
		fields=[
			"name",
			"status",
			"email",
			"customer_name",
			"currency",
			"grand_total",
			"recovery_email_status",
			"recovery_email_sent_at",
			"suppression_reason",
			"recovery_clicks",
			"recovered_order",
			"recovered_via_email",
			"last_activity_at",
			"abandoned_at",
			"recovery_token",
		],
		order_by="last_activity_at desc",
		start=(page - 1) * page_length,
		page_length=page_length,
	)
	for row in rows:
		row["recovery_url"] = get_recovery_url(row, include_utm=False) if row.get("recovery_token") else None
		row.pop("recovery_token", None)
	return {
		"items": rows,
		# Same filters, search, and permissions as the page, so the pager matches what it lists.
		"total": cint(
			frappe.get_list(
				ABANDONED_CHECKOUT_DOCTYPE,
				filters=filters,
				or_filters=or_filters,
				fields=[{"COUNT": "*", "as": "count"}],
			)[0].count
		),
	}


@frappe.whitelist(methods=["POST"])
def send_recovery_email_now(checkout_name: str) -> dict:
	frappe.has_permission(ABANDONED_CHECKOUT_DOCTYPE, ptype="write", throw=True)
	checkout = frappe.get_doc(ABANDONED_CHECKOUT_DOCTYPE, cstr(checkout_name))
	if checkout.status == "In Progress":
		checkout.status = "Abandoned"
		checkout.flags.ignore_links = True  # //// Neoffice — its cart may have been erased since (tracker.py)
		checkout.save()
	result = send_abandoned_checkout_email(checkout, audience=AUDIENCE_ANYONE, allow_resend=True)
	if result["status"] != "Sent":
		frappe.throw(result.get("reason") or _("Could not send recovery email."))
	return result


def sync_abandoned_checkout_email_enabled(enabled: bool):
	seed_customer_emails()
	settings = frappe.get_doc(SETTINGS_DOCTYPE)
	row = next((item for item in settings.customer_emails if item.email == "abandoned_checkout"), None)
	if not row or bool(row.enabled) == enabled:
		return
	row.enabled = cint(enabled)
	settings.save()
