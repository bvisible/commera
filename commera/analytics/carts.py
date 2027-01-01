# //// Neoffice — added file (no upstream equivalent)
"""The carts of the shop, each counted once, on the day it was started.

A `Commera Cart` cannot be counted afterwards: a shopper's cart is used again after an order, and a visitor's is deleted
after 30 days. So every cart leaves one `Commera Cart Record`: opened by its first article, kept up to date, closed by the
order (or by the quote request), joined with the account's own cart at sign-in, and removed when the shopper empties the
cart, as the former shop deleted the quotation of an emptied cart. An open record has the name of its cart, so a cart
never has two; a closed one takes a name of its own.

The carts of before the first record are those of the former shop: its quotations of the type « Shopping Cart ». The
nightly job deletes their drafts: it leaves a record of each (get_former_cart, keep_former_cart).

The amount of a cart is the one of its articles before any discount, ordered or not: no delivery, no code, no automatic
discount, and VAT as the shop shows its prices."""

from contextlib import contextmanager

import frappe
from frappe.query_builder import Case, Order
from frappe.query_builder.functions import Coalesce, Count, Date, IfNull, Min, Sum
from frappe.utils import create_batch
from frappe.utils.caching import redis_cache
from frappe.utils.data import add_days, cint, flt, get_datetime, getdate, now_datetime
from pypika.terms import Values, ValueWrapper

from commera import shop
from commera.checkout.prices import MARKET_FIELD
from commera.neo_order_access import is_not_a_placeholder
from commera.platform.db import latest_committed_reads
from commera.platform.session import system_user_session
from commera.platform.store_config import get_store_currency

RECORD = "Commera Cart Record"
# Who writes a record. The shopper would stay named in it after their account is deleted.
WRITER = "Administrator"
# As the abandoned checkouts (abandoned_checkout/tracker.py): past that, a cart still counts and no longer says whose it was.
BUYER_KEPT_DAYS = 90
# What the theme writes on the quotation of a cart invoiced without an order.
INVOICED = "Invoiced"
RATE_KEPT_SECONDS = 3600
BIGGEST_LIMIT = 5
NAMED_ITEMS = 2
BATCH = 500
# The list of the carts nobody ordered: the last ones touched, of the weeks a cart still says whose it is.
WAITING_LIMIT = 500
BEFORE_ANY_CART = "2000-01-01"


# Writing. The row of the cart is locked first, by its save as by the order: two writers never wait for each other.


@contextmanager
def aside(cart: str):
	"""Counting never costs the shopper their cart or their order: what fails is undone alone, logged, and not shown to
	them. A deadlock has already undone the whole transaction, savepoint included: it is raised, for the request to be
	played again."""
	shown = len(frappe.local.message_log)
	frappe.db.savepoint("commera_cart_record")
	try:
		with latest_committed_reads():
			yield
	except frappe.QueryDeadlockError:
		raise
	except Exception:
		frappe.db.rollback(save_point="commera_cart_record")
		frappe.log_error(f"Could not record the cart {cart}", frappe.get_traceback())
	finally:
		del frappe.local.message_log[shown:]


def follow(cart) -> None:
	"""After each save of a cart."""
	with aside(cart.name):
		if not cart.lines:
			frappe.db.delete(RECORD, {"name": cart.name})
			return
		now = now_datetime()
		values = {
			"shop": cart.get("shop") or "",
			"user": cart.user or None,
			"last_activity_on": now,
			"amount": get_goods_amount(cart.lines, cart.get("shop")),
			"contents": get_contents_json(cart.lines),
		}
		write(cart.name, values, started_on=now)


def write(name: str, values: dict, **at_first) -> None:
	"""Opens the record, or brings it up to date, in one statement: two clicks at once make one record."""
	now = now_datetime()
	row = {"name": name, "creation": now, "owner": WRITER, "docstatus": 0, "idx": 0, **at_first}
	values = {**values, "modified": now, "modified_by": WRITER}
	table = frappe.qb.DocType(RECORD)
	query = frappe.qb.into(table).columns(*row, *values).insert(*row.values(), *values.values())
	for fieldname in values:
		query = query.on_duplicate_key_update(table[fieldname], Values(table[fieldname]))
	query.run()


def change(name: str, values: dict) -> None:
	table = frappe.qb.DocType(RECORD)
	query = frappe.qb.update(table).where(table.name == name)
	for fieldname, value in {**values, "modified": now_datetime()}.items():
		query = query.set(table[fieldname], value)
	query.run()


def get_contents_json(lines) -> str:
	return frappe.as_json(
		[{"item_code": line.item_code, "qty": flt(line.qty)} for line in lines], indent=None
	)


def get_goods_amount(lines, stamp: str | None) -> float:
	"""The articles at the price the shopper reads on them in the shop of `stamp`, in the store's currency. The shop is the
	cart's own: at a sign-in the request does not know its shop yet."""
	from commera.b2b.neo_settings import get_buyer_customer
	from commera.commera_loyalty.product import get_chosen_amount
	from commera.commera_loyalty.sales import get_card_item
	from commera.localization.market_prices import MarketPrices
	from commera.localization.resolver import get_localization

	market = MarketPrices.of(get_localization().market)
	prices = market.for_buyer(get_buyer_customer(), shop.get_price_list_of(stamp), stamp)
	sale, compare_at = prices.get_shown_rates(list({line.item_code for line in lines}))
	card, amount = get_card_item(), 0.0
	for line in lines:
		if card and line.item_code == card:
			rate = get_chosen_amount(line.attributes)
		else:
			rate = prices.price(sale.get(line.item_code), compare_at.get(line.item_code))
		amount += flt(rate) * cint(line.qty)
	return flt(amount * get_rate_to_store_currency(prices.currency), 2)


@redis_cache(ttl=RATE_KEPT_SECONDS)
def get_rate_to_store_currency(currency: str) -> float:
	"""0 where no rate is known: a cart without an amount is better than one with a wrong amount. Kept for an hour, a missing
	one too: ERPNext may ask a service outside, and a shopper must not wait for it at each click."""
	from erpnext.setup.utils import get_exchange_rate

	own = get_store_currency()
	if currency == own:
		return 1.0
	# ERPNext refuses to look a rate up for a shopper.
	with system_user_session():
		return flt(get_exchange_rate(currency, own, args="for_selling"))


def close(cart: str, quotation) -> None:
	"""The shopper ordered, or asked for a quote: what they put in the cart from now on is another cart."""
	with aside(cart):
		owner = frappe.db.get_value("Commera Cart", cart, ["user", "shop"], as_dict=True) or {}
		# A cart filled before the records began has none. It is opened here in one statement: a locking read of a missing row
		# would hold the gap another order needs.
		write(
			cart,
			{"checked_out": 1, "quotation": quotation.get("name"), "last_activity_on": now_datetime()},
			started_on=quotation.get("creation") or now_datetime(),
			user=owner.get("user"),
			shop=owner.get("shop") or "",
			amount=get_goods_of(quotation),
			contents=get_contents_json(quotation.get("items") or []),
		)
		change(cart, {"name": frappe.generate_hash(length=10)})


def join(guest_cart: str, account_cart: str) -> None:
	"""At sign-in the visitor's cart goes into the account's: one shopper, one cart, started with the older of the two."""
	with aside(account_cart):
		started = [
			frappe.db.get_value(RECORD, name, "started_on", for_update=True)
			for name in (guest_cart, account_cart)
		]
		if not started[0]:
			return
		if not started[1]:
			change(guest_cart, {"name": account_cart})
			return
		if get_datetime(started[0]) < get_datetime(started[1]):
			change(account_cart, {"started_on": started[0]})
		frappe.db.delete(RECORD, {"name": guest_cart})


def get_former_cart(quotation: str) -> dict | None:
	"""What to keep of a draft of the former shop before it is deleted. None for one of Commera: its cart has its record."""
	doc = frappe.get_doc("Quotation", quotation)
	if doc.get(MARKET_FIELD) or not is_former(doc.creation):
		return None
	return {
		"started_on": doc.transaction_date,
		"last_activity_on": doc.modified,
		"user": frappe.db.get_value("User", {"name": doc.owner, "user_type": "Website User"}, "name"),
		"shop": shop.get_shop_of(doc.get(shop.STAMP_FIELD)),
		"amount": get_goods_of(doc),
		"contents": get_contents_json(doc.items),
	}


def keep_former_cart(quotation: str, former: dict | None) -> None:
	if former:
		with aside(quotation):
			write(frappe.generate_hash(length=10), former)


def get_goods_of(quotation) -> float:
	"""The articles of a quotation before the discounts Commera took off their prices (discounts/pricing.py)."""
	taken_off = sum(
		flt(line.get("custom_code_discount")) * flt(line.qty) for line in quotation.get("items") or []
	)
	rate = flt(quotation.get("conversion_rate")) or 1.0
	return flt(flt(quotation.get("base_total")) + taken_off * rate, 2)


def move_quotation(old: str, new: str) -> None:
	"""A quote the merchant revises is another document: the cart it came from follows the one that can be ordered."""
	frappe.db.set_value(RECORD, {"quotation": old}, "quotation", new)


def forget_user(doc, method=None) -> None:
	"""on_trash of a User: the cart still counts, and no longer says whose it was."""
	if frappe.db.table_exists(RECORD):
		frappe.db.set_value(RECORD, {"user": doc.name}, "user", None)


def forget_old_buyers() -> None:
	"""Every day, see BUYER_KEPT_DAYS. A cart that became an order still leads to it, and an order keeps its buyer. The
	records are read first and changed by name: one update over the dates would lock the carts being ordered meanwhile."""
	old = {"user": ["is", "set"], "last_activity_on": ["<", add_days(now_datetime(), -BUYER_KEPT_DAYS)]}
	for names in create_batch(frappe.get_all(RECORD, old, pluck="name"), BATCH):
		frappe.db.set_value(RECORD, {"name": ["in", names]}, "user", None, update_modified=False)


# Reading.


def get_cart_report(start, end, website_profile: str | None = None) -> dict:
	"""{day: totals} of the carts started from `start` to `end`, and the biggest ones that were not ordered."""
	sources = get_sources(getdate(start), getdate(end), website_profile)
	days: dict = {}
	for source in sources:
		for day, ordered, carts, amount in source.count_by_day():
			totals = days.setdefault(
				getdate(day), {"ordered": 0, "left": 0, "ordered_amount": 0.0, "left_amount": 0.0}
			)
			kind = "ordered" if ordered else "left"
			totals[kind] += cint(carts)
			totals[f"{kind}_amount"] += flt(amount)
	biggest = sorted(
		(row for source in sources for row in source.get_biggest_left()), key=lambda row: -flt(row.amount)
	)[:BIGGEST_LIMIT]
	return {"days": days, "biggest": describe_carts(biggest)}


def get_sources(start, end, website_profile: str | None) -> list:
	"""The records, and the quotations of before the first one: no cart is in both."""
	return [source(start, end, website_profile) for source in (RecordedCarts, FormerCarts)]


def get_waiting(website_profile: str | None = None, key: str | None = None) -> list:
	"""The carts somebody filled and has not ordered, the last one touched first; `key`: that one alone."""
	since = add_days(now_datetime(), -BUYER_KEPT_DAYS)
	sources = get_sources(getdate(BEFORE_ANY_CART), getdate(), website_profile)
	rows = [row for source in sources for row in source.get_waiting(since, key)]
	return sorted(rows, key=lambda row: get_datetime(row.last_activity_on), reverse=True)[:WAITING_LIMIT]


def get_first_record():
	"""When the shop's carts began to be recorded, or None."""
	record = frappe.qb.DocType(RECORD)
	return frappe.qb.from_(record).select(Min(record.creation)).run(pluck=True)[0]


def is_former(creation) -> bool:
	first = get_first_record()
	return not first or bool(creation and get_datetime(creation) < get_datetime(first))


def has_stamps() -> bool:
	"""The theme's field that says the shop of a quotation: a site without the theme has one shop."""
	return frappe.get_meta("Quotation").has_field(shop.STAMP_FIELD)


def was_ordered(quotation):
	"""An order stands for it, a draft one too (cash on delivery), or an invoice made straight from it. The quotation cannot
	say so alone: it stays « Open » beside a draft order, and « Ordered » once an invoiced order is cancelled by a credit
	note, which leaves that order submitted and closed (commera/refunds.py)."""
	order = frappe.qb.DocType("Sales Order")
	line = frappe.qb.DocType("Sales Order Item")
	ordered = (
		frappe.qb.from_(line)
		.join(order)
		.on(order.name == line.parent)
		.select(line.prevdoc_docname)
		.where(IfNull(line.prevdoc_docname, "") != "")
		.where((order.docstatus < 2) & (IfNull(order.custom_ecommerce_status, "") != "Cancelled"))
		.where(is_not_a_placeholder(order))
	)
	return (quotation.status == INVOICED) | quotation.name.isin(ordered)


def goods_of(quotation):
	"""get_goods_of, read by the database."""
	line = frappe.qb.DocType("Quotation Item")
	taken_off = (
		frappe.qb.from_(line)
		.select(Sum(line.custom_code_discount * line.qty))
		.where(line.parent == quotation.name)
	)
	return quotation.base_total + Coalesce(taken_off, 0) * quotation.conversion_rate


class Carts:
	"""The carts of one table, over a period and for one shop or all of them."""

	def __init__(self, start, end, website_profile: str | None):
		self.start, self.end, self.website_profile = start, end, website_profile
		self.quotation = frappe.qb.DocType("Quotation")

	def count_by_day(self) -> list:
		ordered = Case().when(was_ordered(self.quotation), 1).else_(0)
		return (
			self.get_query()
			.select(self.day, ordered, Count("*"), Sum(self.amount))
			.groupby(self.day, ordered)
			.run()
		)

	def get_biggest_left(self) -> list:
		ordered = Case().when(was_ordered(self.quotation), 1).else_(0)
		return (
			self.get_query()
			.select(*self.details, self.amount.as_("amount"))
			.where(ordered == 0)
			.orderby(self.amount, order=Order.desc)
			.limit(BIGGEST_LIMIT)
			.run(as_dict=True)
		)

	def get_waiting(self, since, key: str | None) -> list:
		query = (
			self.get_query()
			.select(*self.details, *self.named, self.amount.as_("amount"))
			.where(self.waits & (self.touched >= since))
		)
		if key:
			query = query.where(self.key == key)
		return query.orderby(self.touched, order=Order.desc).limit(WAITING_LIMIT).run(as_dict=True)


class RecordedCarts(Carts):
	def __init__(self, *args):
		super().__init__(*args)
		record = self.record = frappe.qb.DocType(RECORD)
		# Once ordered, what the document says: a quote the merchant revised is ordered at its last prices.
		self.day = Date(record.started_on)
		self.amount = Case().when(was_ordered(self.quotation), goods_of(self.quotation)).else_(record.amount)
		self.details = [record.user, record.contents, record.last_activity_on]
		self.key, self.touched, self.waits = record.name, record.last_activity_on, record.checked_out == 0
		self.named = [self.key.as_("key"), record.shop]

	def get_query(self):
		record = self.record
		query = (
			frappe.qb.from_(record)
			.left_join(self.quotation)
			.on(self.quotation.name == record.quotation)
			.where((record.started_on >= self.start) & (record.started_on < add_days(self.end, 1)))
		)
		if self.website_profile:
			# A cart of the main shop names none (shop.get_shop).
			query = query.where(IfNull(record.shop, "") == shop.get_shop_of(self.website_profile))
		return query


class FormerCarts(Carts):
	def __init__(self, *args):
		super().__init__(*args)
		quotation = self.quotation
		self.day, self.amount = quotation.transaction_date, goods_of(quotation)
		self.details = [
			quotation.name.as_("quotation"),
			quotation.customer_name,
			quotation.modified.as_("last_activity_on"),
		]
		# Submitted, it is a quote somebody asked for.
		self.key, self.touched, self.waits = quotation.name, quotation.modified, quotation.docstatus == 0
		self.named = [
			self.key.as_("key"),
			quotation[shop.STAMP_FIELD].as_("shop") if has_stamps() else ValueWrapper("").as_("shop"),
			quotation.contact_email.as_("email"),
			quotation.party_name.as_("customer"),
		]

	def get_query(self):
		quotation = self.quotation
		query = frappe.qb.from_(quotation).where(
			(quotation.order_type == "Shopping Cart")
			& (quotation.docstatus < 2)
			& (quotation.transaction_date >= self.start)
			& (quotation.transaction_date <= self.end)
		)
		if first := get_first_record():
			# A cart of Commera started just before the first record has one since, and may have been ordered with the
			# quotation it already had.
			record = frappe.qb.DocType(RECORD)
			recorded = (
				frappe.qb.from_(record).select(record.quotation).where(IfNull(record.quotation, "") != "")
			)
			query = (
				query.where(quotation.creation < first)
				.where(quotation.name.notin(recorded))
				.where((quotation.docstatus == 1) | (IfNull(quotation[MARKET_FIELD], "") == ""))
			)
		for condition in shop.get_document_filters("Quotation", self.website_profile):
			query = query.where(condition)
		return query


def describe_carts(rows: list) -> list:
	"""Who, what (the first articles and how many more), when last touched, and how much. A visitor has no name."""
	names = get_full_names({row.get("user") for row in rows} - {None})
	contents = [get_contents(row) for row in rows]
	titles = get_item_names({line["item_code"] for lines in contents for line in lines})
	return [
		{
			"buyer": row.get("customer_name") or names.get(row.get("user")),
			"items": [
				{"title": titles.get(line["item_code"]) or line["item_code"], "qty": flt(line["qty"])}
				for line in lines[:NAMED_ITEMS]
			],
			"more": max(len(lines) - NAMED_ITEMS, 0),
			"last_activity_on": str(getdate(row.last_activity_on)),
			"amount": flt(row.amount),
		}
		for row, lines in zip(rows, contents, strict=True)
	]


def get_contents(row) -> list:
	if row.get("quotation"):
		fields = ["item_code", "qty"]
		return frappe.get_all("Quotation Item", {"parent": row.quotation}, fields, order_by="idx asc")
	return frappe.parse_json(row.get("contents") or "[]")


def get_full_names(users: set) -> dict:
	if not users:
		return {}
	return dict(frappe.get_all("User", {"name": ["in", list(users)]}, ["name", "full_name"], as_list=True))


def get_item_names(item_codes: set) -> dict:
	if not item_codes:
		return {}
	return dict(
		frappe.get_all("Item", {"name": ["in", list(item_codes)]}, ["name", "item_name"], as_list=True)
	)
