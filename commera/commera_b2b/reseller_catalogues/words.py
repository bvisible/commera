# //// Neoffice — added file (no upstream equivalent). What the pages say of a catalogue and of a feed.
"""The reseller's list, the page behind a link and the merchant's drawer read these sentences, in the language of whoever
reads."""

from datetime import timedelta

import frappe
from frappe import _
from frappe.utils import add_days, cint, get_datetime, getdate, now_datetime

from commera.commera_b2b.reseller_catalogues import book, feeds, lines, making, refusals, share
from commera.localization.formatter import Formatter
from commera.sdk.format import number

LIST_FIELDS = (
	"name",
	"creation",
	"title",
	"format",
	"prices",
	"status",
	"stage",
	"progress",
	"reason",
	"reason_number",
	"products",
	"line_count",
	"pages",
	"file_size",
	"share_hash",
	"share_until",
	"share_days",
	"share_opened_on",
	"shop",
)
# A reason to stop that another choice of products answers.
ABOUT_THE_CHOICE = ("empty", "too_many_products", "too_many_lines", "too_many_pages", "too_heavy", "stalled")


def say_day(value) -> str:
	"""18 December this year, 1 January 2027 another year."""
	day, formatter = getdate(value), Formatter.current()
	text = formatter.day(day, long=True) if day.year == getdate().year else formatter.date(day, "long")
	french = (formatter.date_language or "").lower().startswith("fr")
	return text.replace("1 ", "1er ", 1) if french and text.startswith("1 ") else text


def say_moment(value, never: str = "") -> str:
	if not value:
		return never
	moment, now = get_datetime(value), now_datetime()
	if now - moment < timedelta(minutes=2):
		return _("just now")
	time = Formatter.current().time(moment)
	if moment.date() == now.date():
		return _("today at {0}").format(time)
	if moment.date() == getdate(add_days(now, -1)):
		return _("yesterday at {0}").format(time)
	return _("{0} at {1}", context="A day, a time").format(say_day(moment), time)


def say_lines(count: int, kind: str) -> str:
	if kind == making.SHOPIFY:
		return _("1 variant") if count == 1 else _("{0} variants").format(number(count))
	return _("1 line") if count == 1 else _("{0} lines").format(number(count))


def say_pages(count: int) -> str:
	return _("1 page") if count == 1 else _("{0} pages").format(number(count))


def say_kind(kind: str, prices: str) -> str:
	"""PDF, without prices."""
	name = making.name_kind(kind)
	if prices == lines.NO_PRICE:
		return _("{0}, without prices").format(name)
	return name


# ---------------------------------------------------------------------------------------------
# The catalogues


def list_catalogues(customer: str) -> list[frappe._dict]:
	rows = frappe.get_all(
		making.CATALOGUE, filters={"customer": customer}, fields=list(LIST_FIELDS), order_by="creation desc"
	)
	for row in rows:
		if making.is_stalled(row):  # said at once, written tonight
			row.update(status=making.STOPPED, reason="stalled")
	return rows


def describe_catalogue(row) -> dict:
	"""One row of the list. What a person reads is worded here, what a page acts on is a fact."""
	working = row.status in (making.WAITING, making.WORKING)
	counts = []
	if row.status == making.READY:
		counts.append(book.say_count(row.products))
		if row.format == making.PDF:
			counts.append(say_pages(row.pages))
		else:
			counts.append(say_lines(row.line_count, row.format))
	facts = [say_kind(row.format, row.prices), ", ".join(counts)]
	about = [*facts, Formatter.current().date(row.creation)]
	return {
		"name": row.name,
		"title": row.title,
		"format": row.format,
		"working": working,
		"ready": row.status == making.READY,
		"stopped": row.status == making.STOPPED,
		"about": " · ".join(part for part in about if part),
		"about_short": " · ".join(part for part in facts if part),
		"asked": f"{making.name_kind(row.format)} · {book.say_count(row.products)}",
		"progress": cint(row.progress),
		"stage": say_stage(row),
		"reason": refusals.say(row.reason, row.reason_number) if row.status == making.STOPPED else "",
		"change_choice": row.reason in ABOUT_THE_CHOICE,
		"can_share": share.can_share(row),
		"holds_costs": row.prices not in share.SHOWN_PRICES,
		"shared": share.is_alive(row) and share.can_share(row),
		"share_line": say_link(row),
		"share_short": say_shared(row),
	}


def say_stage(row) -> str:
	if row.status == making.WAITING:
		return _("In a moment.")
	return {
		"prices": _("Reading the products and their prices."),
		"pages": _("Laying out the pages."),
		"file": _("Writing the file."),
	}.get(row.stage, "")


def say_link(row) -> str:
	if not (share.is_alive(row) and share.can_share(row)):
		return ""
	return f"{say_shared(row)}. {say_opening(row)}"


def say_shared(row) -> str:
	if not (share.is_alive(row) and share.can_share(row)):
		return ""
	return _("Shared until {0}").format(say_day(row.share_until))


def say_opening(row) -> str:
	if not row.share_opened_on:
		return _("Not opened yet.")
	return _("Last opened {0}.").format(say_moment(row.share_opened_on))


def describe_link(row) -> dict:
	"""What the drawer « Share » shows of one catalogue."""
	counts = [say_kind(row.format, row.prices)]
	counts.append(say_pages(row.pages) if row.format == making.PDF else say_lines(row.line_count, row.format))
	if row.prices == lines.SELLING:
		counts.append(_("with your prices"))
	alive = share.is_alive(row)
	return {
		"name": row.name,
		"title": row.title,
		"about": ", ".join(counts),
		"alive": alive,
		"address": share.get_address(row),
		"days": row.share_days if alive else share.DEFAULT_DAYS,
		"until": _("Until {0}").format(say_day(row.share_until)) if alive else "",
		"opened": say_opening(row) if alive else "",
	}


# ---------------------------------------------------------------------------------------------
# The feeds


def list_feeds(customer: str) -> list[frappe._dict]:
	return frappe.get_all(
		feeds.FEED,
		filters={"customer": customer},
		fields=["*"],
		order_by="creation desc",
	)


def describe_feed(row) -> dict:
	counted = (
		book.say_count(row.products) if row.format == feeds.GOOGLE else say_lines(row.line_count, row.format)
	)
	made = bool(row.refreshed_on)
	about = [counted if made else book.say_count(row.products)]
	about.append(_("at your prices") if row.prices == lines.SELLING else _("without prices"))
	refreshing = feeds.is_refreshing(row)
	return {
		"name": row.name,
		"title": row.title,
		"about": f"{making.name_kind(row.format)} · {', '.join(about)}",
		"about_short": f"{making.name_kind(row.format)} · {about[0]}",
		"refreshing": refreshing,
		"refreshed": _("in progress") if refreshing else say_moment(row.refreshed_on, _("not yet")),
		"read": say_moment(row.read_on, _("not yet")),
		"next": say_next(row),
		"reason": refusals.say(row.reason, row.reason_number) if row.reason else "",
		"stopped": not row.token_hash,
		"given": say_address(row),
	}


def say_next(row) -> str:
	if not row.token_hash:
		return ""
	return _("tonight") if feeds.is_followed(row) else _("when it is read again")


def say_address(row) -> str:
	if not row.token_hash:
		return _("The shop stopped this address.")
	return _("Address given on {0}").format(say_day(row.address_given_on))
