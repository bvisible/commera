# //// Neoffice — added file (no upstream equivalent): the parts of the reports Commera does not have.
"""The best sellers and the carts of a period, read apart from Commera's own reports (analytics.py)."""

import frappe
from frappe.utils.data import add_days, date_diff

from commera.analytics import best_sellers, carts
from commera.api.admin.analytics import (
	REPORT_MONTHS_DEFAULT,
	period_key,
	period_label,
	report_buckets,
	report_window,
)
from commera.platform.roles import SHOP_OWNER_ROLES


@frappe.whitelist(methods=["GET"])
@frappe.read_only()
def get_best_sellers(
	months: int = REPORT_MONTHS_DEFAULT,
	days: int = 0,
	website_profile: str | None = None,
	sort_by: str = "revenue",
	limit: int = 5,
):
	"""What sold best over the period, by amount or by quantity, next to the period before."""
	frappe.only_for(SHOP_OWNER_ROLES)
	start, today, _days = report_window(months, days)
	previous_start = add_days(start, -date_diff(today, start) - 1)
	return best_sellers.get_best_sellers(
		(start, today), (previous_start, add_days(start, -1)), website_profile, sort_by, limit
	)


@frappe.whitelist(methods=["GET"])
@frappe.read_only()
def get_cart_report(months: int = REPORT_MONTHS_DEFAULT, days: int = 0, website_profile: str | None = None):
	"""How many carts were started, how many became an order and how many did not, with their amounts."""
	frappe.only_for(SHOP_OWNER_ROLES)
	start, today, days = report_window(months, days)
	report = carts.get_cart_report(start, today, website_profile)
	series = {
		key: {"month": key, "label": period_label(key, days), "ordered": 0, "left": 0}
		for key in sorted(report_buckets(start, today, days))
	}
	totals = {kind: {"count": 0, "amount": 0.0} for kind in ("created", "ordered", "left")}
	for day, row in report["days"].items():
		for kind in ("ordered", "left"):
			series[period_key(day, days)][kind] += row[kind]
			for total in (totals[kind], totals["created"]):
				total["count"] += row[kind]
				total["amount"] += row[f"{kind}_amount"]
	return {**totals, "series": list(series.values()), "biggest_left": report["biggest"]}
