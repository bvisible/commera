# //// Neoffice — added file (no upstream equivalent). What the merchant sees of his resellers' catalogues.
"""How many, since when, what is open: never a margin, a selling price nor a file, which are between a reseller and their own
customers. What the merchant stops is read again at the next opening."""

import frappe
from frappe import _
from frappe.utils import add_days, now_datetime

from commera.commera_b2b.reseller_catalogues import (
	CATALOGUE,
	EXCEPTION,
	FEED,
	GROUP_FIELD,
	access,
	feeds,
	share,
	words,
)

DAYS = 30


def describe_access(customer: str) -> dict:
	"""Whether this customer makes catalogues, who decided it, and what is open at this moment."""
	record = frappe.db.get_value("Customer", customer, ["customer_name", "customer_group"], as_dict=True)
	state, exception = access.get_state(customer), access.get_exception(customer)
	made = words.list_catalogues(customer)
	links = [row for row in made if share.is_alive(row) and share.can_share(row)]
	kept = frappe.get_all(FEED, filters={"customer": customer}, fields=["name", "read_on"])
	is_cut = state == access.CUT
	return {
		"customer": customer,
		"title": record.customer_name,
		"enabled": access.enabled(),
		"state": state,
		"group": record.customer_group,
		"by_group": access.is_group_ticked(record.customer_group),
		"cut_by": frappe.utils.get_fullname(exception.decided_by) if is_cut and exception.decided_by else "",
		"cut_on": exception.decided_on if is_cut else None,
		"catalogues": len(made),
		"last_made": made[0].creation if made else None,
		"links": len(links),
		"opened": say_latest(links, "share_opened_on", _("opened {0}")),
		"feeds": len(kept),
		"read": say_latest(kept, "read_on", _("read {0}")),
	}


def say_latest(rows: list, field: str, sentence: str) -> str:
	latest = max((row[field] for row in rows if row[field]), default=None)
	return sentence.format(words.say_moment(latest)) if latest else ""


def say_link(row, described: dict) -> str:
	if not described["shared"]:
		return ""
	until = _("Link open until {0}").format(words.say_day(row.share_until))
	opened = say_latest([row], "share_opened_on", _("opened {0}")) or _("not opened yet", context="A link")
	return f"{until}, {opened}"


def list_everything(customer: str) -> dict:
	catalogues = []
	for row in words.list_catalogues(customer):
		described = words.describe_catalogue(row)
		catalogues.append(
			{
				**{key: described[key] for key in ("name", "title", "about", "shared", "stopped", "working")},
				"link": say_link(row, described),
			}
		)
	kept = []
	for row in words.list_feeds(customer):
		described = words.describe_feed(row)
		kept.append(
			{
				"name": described["name"],
				"title": described["title"],
				"about": described["about_short"],
				"read": say_latest([row], "read_on", _("read {0}")) or _("not read yet"),
				"open": bool(row.token_hash),
			}
		)
	return {**describe_access(customer), "list": catalogues, "feed_list": kept}


def close_link(customer: str, name: str) -> None:
	share.close_link(
		frappe.db.get_value(CATALOGUE, {"name": name, "customer": customer}, "name") or missing()
	)


def stop_feed(customer: str, name: str) -> None:
	"""Its address answers nothing from now on. The feed stays: its owner may give it another address."""
	feeds.stop(frappe.db.get_value(FEED, {"name": name, "customer": customer}, "name") or missing())


def missing():
	raise frappe.DoesNotExistError


def describe_settings() -> dict:
	since = add_days(now_datetime(), -DAYS)
	groups = (
		frappe.get_all("Customer Group", filters={GROUP_FIELD: 1}, pluck="name", order_by="name")
		if frappe.get_meta("Customer Group").has_field(GROUP_FIELD)
		else []
	)
	cut = frappe.get_all(
		EXCEPTION,
		filters={"status": access.CUT_STATUS},
		fields=["customer", "customer.customer_name as title", "decided_on"],
		order_by="decided_on desc",
	)
	made = frappe.get_all(CATALOGUE, filters={"creation": [">", since]}, fields=["customer", "share_hash"])
	return {
		"enabled": access.enabled(),
		"groups": [
			{"group": name, "customers": frappe.db.count("Customer", {"customer_group": name, "disabled": 0})}
			for name in groups
		],
		"given": frappe.db.count(EXCEPTION, {"status": access.GIVEN_STATUS}),
		"cut": cut,
		"resellers": len({row.customer for row in made}),
		"catalogues": len(made),
		"links": sum(bool(row.share_hash) for row in made),
		"feeds_read": frappe.db.count(FEED, {"read_on": [">", since]}),
	}
