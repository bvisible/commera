# //// Neoffice — added file (no upstream equivalent). A file of products at a secret address, read by a reseller's own shop.
"""Made again each night while somebody reads it, and when its owner asks. The address is shown once and only its hash is kept:
whoever holds it reads the feed. It never holds what the reseller pays, and it stops with their access."""

import frappe
from frappe.utils import add_days, add_to_date, get_datetime, now_datetime, nowdate

from commera import shop
from commera.commera_b2b.partner_api import counter
from commera.commera_b2b.partner_api.catalogue import in_shop, site_url
from commera.commera_b2b.reseller_catalogues import (
	FEED,
	access,
	choice,
	files,
	languages,
	lines,
	making,
	profile,
	store,
)
from commera.commera_b2b.reseller_catalogues.pricing import Pricing
from commera.commera_b2b.reseller_catalogues.refusals import Refused
from commera.commera_b2b.reseller_catalogues.share import digest, make_secret

CSV, GOOGLE, JSON = "CSV", "Google", "JSON"
EXTENSIONS = {CSV: "csv", GOOGLE: "xml", JSON: "json"}
PRICES = {
	CSV: (lines.SELLING, lines.NO_PRICE),
	JSON: (lines.SELLING, lines.NO_PRICE),
	GOOGLE: (lines.SELLING,),
}
MAX_TITLE = 60
MAX_FEEDS = 3
REFRESHES_A_DAY = 12
UNREAD_DAYS = 14  # a feed nobody reads is no longer made each night
JOB_SECONDS = 1500
STALLED_MINUTES = 40
READ_EVERY_MINUTES = 30
ADDRESS = (
	"reseller-feed"  # not under /feeds: a shop closed to visitors closes those, and a machine never signs in
)


def ask(customer: str, title, chosen, values: dict) -> tuple[str, str]:
	"""(the feed, its address): the only time the address is told."""
	title, chosen = making.clean_title(title, MAX_TITLE), choice.clean(chosen)
	kind = values.get("format") or CSV
	prices = values.get("prices") or lines.SELLING
	if kind not in EXTENSIONS or prices not in PRICES[kind]:
		raise Refused("bad_option")
	if prices == lines.SELLING and not profile.read(customer).margins_saved:
		raise Refused("no_margins")
	language = languages.clean(values.get("language"))
	pages = choice.read(chosen)
	lines.refuse_too_many(pages)
	frappe.db.get_value("Customer", customer, "name", for_update=True)  # two clicks do not make a fourth
	if frappe.db.count(FEED, {"customer": customer}) >= MAX_FEEDS:
		raise Refused("too_many_feeds", MAX_FEEDS)
	doc = frappe.new_doc(
		FEED,
		customer=customer,
		shop=shop.get_shop(),
		title=title,
		format=kind,
		prices=prices,
		language=language,
		products=len(pages),
		choices=choice.to_rows(chosen),
	)
	doc.insert(ignore_permissions=True)
	address = give_address(doc.name)
	refresh(customer, doc.name)
	return doc.name, address


def find(customer: str, name) -> frappe._dict:
	row = (
		frappe.db.get_value(FEED, {"name": name, "customer": customer}, "*", as_dict=True)
		if name and isinstance(name, str)
		else None
	)
	if not row:
		raise frappe.DoesNotExistError
	return row


def give_address(name: str) -> str:
	"""A new secret: the address given before stops at once."""
	secret = make_secret()
	frappe.db.set_value(FEED, name, {"token_hash": digest(secret), "address_given_on": now_datetime()})
	row = frappe.db.get_value(FEED, name, ["shop", "format"], as_dict=True)
	with in_shop(row.shop):
		return site_url(f"{ADDRESS}/{secret}/products.{EXTENSIONS[row.format]}")


def stop(name: str) -> None:
	"""The address answers nothing from now on, whoever holds it."""
	frappe.db.set_value(FEED, name, {"token_hash": None, "address_given_on": None})


def is_refreshing(row) -> bool:
	return bool(
		row.refreshing
		and row.refresh_asked_on
		and get_datetime(row.refresh_asked_on) > add_to_date(now_datetime(), minutes=-STALLED_MINUTES)
	)


def refresh(customer: str, name) -> None:
	row = find(customer, name)
	frappe.db.get_value(FEED, row.name, "name", for_update=True)
	if is_refreshing(row):
		raise Refused("feed_busy")
	if counter.hit("feed-refreshes", row.name, 86400)[0] > REFRESHES_A_DAY:
		raise Refused("refresh_limit", REFRESHES_A_DAY)
	queue(row.name)


def queue(name: str) -> None:
	frappe.db.set_value(
		FEED, name, {"refreshing": 1, "refresh_asked_on": now_datetime()}, update_modified=False
	)
	frappe.enqueue(
		"commera.commera_b2b.reseller_catalogues.feeds.make",
		queue="long",
		timeout=JOB_SECONDS,
		enqueue_after_commit=True,
		feed=name,
	)


def forget(customer: str, name) -> None:
	frappe.delete_doc(FEED, find(customer, name).name, ignore_permissions=True, force=True)


# ---------------------------------------------------------------------------------------------
# The job


def make(feed: str) -> None:
	"""Make the file again. A refresh that fails keeps the last good file: a shop that reads it is never emptied by us."""
	row = frappe.db.get_value(FEED, feed, "*", as_dict=True)
	if not row:
		return
	answer, me = {"refreshing": 0, "reason": "", "reason_number": 0}, frappe.session.user
	frappe.set_user(
		row.owner
	)  # nosemgrep: frappe-setuser -- the shop's taxes depend on who buys; a job, not a session
	try:
		access.require_shop(row.shop)
		with in_shop(row.shop):
			if not access.is_open(row.customer):
				raise Refused("closed")
			with languages.speaking(row.language):
				content, count, written = make_file(row)
		if not frappe.db.exists(FEED, feed):
			return
		store.write("feed", feed, EXTENSIONS[row.format], content)
		answer.update(refreshed_on=now_datetime(), products=count, line_count=written)
	except Refused as refusal:
		frappe.db.rollback()
		answer.update(reason=refusal.code, reason_number=refusal.number or 0)
	except Exception:
		frappe.db.rollback()
		frappe.log_error("Reseller feed failed", frappe.get_traceback())
		answer.update(reason="failed")
	finally:
		frappe.set_user(me)  # nosemgrep: frappe-setuser
	frappe.db.set_value(FEED, feed, answer, update_modified=False)
	frappe.db.commit()  # nosemgrep


def make_file(row) -> tuple[bytes, int, int]:
	kept = profile.read(row.customer)
	pages = choice.read(choice.from_doc(FEED, row.name))
	lines.refuse_too_many(pages)
	pricing = Pricing(row.customer, kept, row.shop)
	products = lines.read_products(pages, pricing, row.prices)
	if not products:
		raise Refused("empty")
	written = files.to_lines(products, pricing.currency, pricing.with_vat)
	if row.format == GOOGLE:
		content = files.to_google(products, pricing.currency, row.title, kept.contact_website or "")
	elif row.format == JSON:
		content = files.to_json(written, files.get_columns(row.prices), nowdate())
	else:
		content = files.to_csv(written, files.get_columns(row.prices))
	return content, len(products), len(written)


def is_followed(row) -> bool:
	"""Somebody read it in the last two weeks, or it is that new."""
	last = max(filter(None, (row.read_on, row.address_given_on)), default=None)
	return bool(last and get_datetime(last) > add_days(now_datetime(), -UNREAD_DAYS))


def refresh_all() -> None:
	"""Each night, the feeds somebody reads, and the new ones."""
	fields = ["name", "customer", "read_on", "address_given_on", "refreshing", "refresh_asked_on"]
	for row in frappe.get_all(FEED, fields=fields):
		if is_followed(row) and not is_refreshing(row) and access.is_open(row.customer):
			queue(row.name)
	frappe.db.commit()  # nosemgrep


# ---------------------------------------------------------------------------------------------
# Whoever holds the address


def find_by_secret(secret: str) -> frappe._dict | None:
	row = frappe.db.get_value(FEED, {"token_hash": digest(secret)}, "*", as_dict=True)
	return row if row and access.is_open(row.customer) else None


def record_reading(row) -> None:
	"""When it was last read. One that nobody read for two weeks is made again at once: what it gives is that old."""
	last = get_datetime(row.read_on) if row.read_on else None
	if last and last > add_to_date(now_datetime(), minutes=-READ_EVERY_MINUTES):
		return
	frappe.db.set_value(FEED, row.name, "read_on", now_datetime(), update_modified=False)
	made = get_datetime(row.refreshed_on) if row.refreshed_on else None
	if made and made < add_days(now_datetime(), -2) and not is_refreshing(row):
		queue(row.name)
	frappe.db.commit()  # nosemgrep: a GET is never committed by Frappe
