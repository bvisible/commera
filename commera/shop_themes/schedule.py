# //// Neoffice — added file (no upstream equivalent)
"""The dates a section shows between, for a section type whose schema has the two settings below ("datetime").
A value is a day ("2026-12-24") or a moment ("2026-12-24 18:00:00") in the time zone of the site; empty sets no bound."""

from datetime import datetime, timedelta

import frappe
from frappe.utils import now_datetime

FROM, UNTIL = "shows_from", "shows_until"
DAY = "%Y-%m-%d"
MOMENT = "%Y-%m-%d %H:%M:%S"


def read(value) -> tuple[datetime, bool] | None:
	"""(moment, whether the value says an hour), or None for what is no date."""
	for pattern in (DAY, MOMENT):
		try:
			return datetime.strptime(value, pattern), pattern == MOMENT
		except (TypeError, ValueError):
			continue
	return None


def is_valid(value) -> bool:
	return value == "" or read(value) is not None


def get_bounds(schema: dict, saved_section: dict) -> tuple[datetime | None, datetime | None]:
	"""(first moment shown, first moment no longer shown): a last day with no hour is shown until its evening."""
	settings = saved_section.get("settings")
	declared = {
		setting["id"] for setting in schema.get("settings") or [] if setting.get("type") == "datetime"
	}
	if not isinstance(settings, dict) or not declared:
		return None, None
	starts = read(settings.get(FROM)) if FROM in declared else None
	ends = read(settings.get(UNTIL)) if UNTIL in declared else None
	if not ends:
		return starts and starts[0], None
	moment, says_hour = ends
	return starts and starts[0], moment if says_hour else moment + timedelta(days=1)


def is_showing(schema: dict, saved_section: dict) -> bool:
	"""Whether the section shows now. The page being drawn is kept no longer than until this answer changes."""
	starts, ends = get_bounds(schema, saved_section)
	now = now_datetime()
	for bound in (starts, ends):
		if bound and bound > now:
			keep_page_until(bound)
	return not (starts and now < starts) and not (ends and now >= ends)


def forget_page() -> None:
	"""A page starts being drawn: nothing on it is dated yet."""
	frappe.local.commera_page_changes_at = None


def keep_page_until(moment: datetime) -> None:
	known = getattr(frappe.local, "commera_page_changes_at", None)
	frappe.local.commera_page_changes_at = min(known, moment) if known else moment


def get_page_ttl(longest: int) -> int:
	"""The whole seconds the page just drawn may be kept, `longest` at most, 0 when it is out of date already."""
	changes_at = getattr(frappe.local, "commera_page_changes_at", None)
	if not changes_at:
		return longest
	return max(0, min(longest, int((changes_at - now_datetime()).total_seconds())))
