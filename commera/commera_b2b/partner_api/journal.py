# //// Neoffice — added file (no upstream equivalent). The journal of the partner API's calls.
"""One row a call of a key that opened: access, key id, method, route (ids and query left out), status, duration. No address,
no body, no name; kept 30 days (default_log_clearing_doctypes)."""

import time

import frappe
from frappe.utils import add_days, now_datetime

DOCTYPE = "Commera Partner Call"
ACCESS = "Commera Partner Access"


def record(access, method: str, route: str, status: int, started: float) -> None:
	"""Write the call. A journal that cannot be written never breaks the answer."""
	try:
		frappe.get_doc(
			{
				"doctype": DOCTYPE,
				"access": access.name,
				"key_id": access.get("key_id"),
				"http_method": method,
				"route": route[:60],
				"status": status,
				"duration_ms": int((time.monotonic() - started) * 1000),
			}
		).insert(ignore_permissions=True)
		frappe.db.commit()
	except Exception:
		frappe.db.rollback()
		frappe.log_error("Partner API journal failed", frappe.get_traceback())


def summarize(access: str) -> dict:
	"""The volume of an access: calls today, calls over the last 7 days, and how many of those were refused."""
	today = frappe.utils.today()
	week = add_days(now_datetime(), -7)
	return {
		"calls_today": frappe.db.count(DOCTYPE, {"access": access, "creation": [">=", today]}),
		"calls_last_7_days": frappe.db.count(DOCTYPE, {"access": access, "creation": [">=", week]}),
		"refused_last_7_days": frappe.db.count(
			DOCTYPE, {"access": access, "creation": [">=", week], "status": [">=", 400]}
		),
	}


def list_calls(
	access: str | None = None, status: int | None = None, page: int = 1, page_size: int = 50
) -> dict:
	filters = {}
	if access:
		filters["access"] = access
	if status:
		filters["status"] = status
	page, page_size = max(int(page), 1), min(max(int(page_size), 1), 200)
	return {
		"page": page,
		"page_size": page_size,
		"total": frappe.db.count(DOCTYPE, filters),
		"calls": frappe.get_all(
			DOCTYPE,
			filters=filters,
			fields=["creation", "access", "key_id", "http_method", "route", "status", "duration_ms"],
			order_by="creation desc",
			limit_start=(page - 1) * page_size,
			limit_page_length=page_size,
		),
	}
