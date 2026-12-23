# //// Neoffice — added file (no upstream equivalent). The register of gift cards the merchant reads.
"""Every card he has to honour, whoever made it: the shop, the till, the old shop or an import. A code never leaves
the server whole but by `cards.read_code`, which writes down who asked: a row carries the end of it."""

import frappe
from frappe import _
from frappe.query_builder import Case
from frappe.query_builder.functions import Coalesce, Count, Sum
from frappe.utils import get_fullname
from frappe.utils.data import add_months, cint, cstr, flt, get_last_day, getdate, strip_html, today
from pypika.functions import Length, Upper

from commera.commera_loyalty import ledger
from commera.commera_loyalty.cards import DATE_BEFORE, GIVEN, IMPORTED, REASON, SOURCE, VALUE
from commera.commera_loyalty.orders import ORIGIN, SOLD_WITHOUT_VAT
from commera.commera_loyalty.sales import SOLD_INVOICE, SOLD_WITH_VAT, VOIDED_BY
from commera.list_query import build_day_condition, build_number_condition, parse_list_conditions

TILL_VALUE, TILL_SALE, OLD_SHOP_SALE = "original_gift_card_amount", "source_invoice", "sales_invoice"
OPTIONAL = [
	*(ledger.TILL_FLAG, ledger.DISABLED, VALUE, TILL_VALUE, SOURCE, REASON, DATE_BEFORE),
	*(SOLD_INVOICE, TILL_SALE, OLD_SHOP_SALE, VOIDED_BY, ORIGIN),
]
TABS = ("all", "with_balance", "used", "expired")
SORTS = {"date": "creation", "end": "valid_upto", "balance": ledger.BALANCE}
FILTERS = {"creation": "creation", "valid_upto": "valid_upto", "balance": ledger.BALANCE}
CODE_END = 4  # what ledger.masked shows of a code long enough
PAGE_LENGTH, MAX_PAGE_LENGTH = 20, 100
TILL_USE = ("posa_coupon_code", "posa_gift_card_amount_used")


class Register:
	"""The cards as rows. The till's and the old shop's columns are read where their apps put them."""

	def __init__(self):
		self.table = frappe.qb.DocType("Coupon Code")
		meta = frappe.get_meta("Coupon Code")
		self.fields = [field for field in OPTIONAL if meta.has_field(field)]
		self.balance = Coalesce(self.table[ledger.BALANCE], 0)

	def has(self, field: str) -> bool:
		return field in self.fields

	def is_card(self):
		shops = self.table.coupon_type == "Gift Card"
		return shops | (self.table[ledger.TILL_FLAG] == 1) if self.has(ledger.TILL_FLAG) else shops

	def is_stopped(self):
		"""Switched off, or taken back with its sale: nothing is owed on it."""
		stopped = self.table.name.isnull()
		if self.has(ledger.DISABLED):
			stopped |= self.table[ledger.DISABLED] == 1
		if self.has(VOIDED_BY):
			stopped |= Coalesce(self.table[VOIDED_BY], "") != ""
		return stopped

	def is_over(self):
		return self.table.valid_upto.isnotnull() & (self.table.valid_upto < today())

	def in_tab(self, tab: str):
		if tab == "with_balance":
			return (self.balance > 0) & self.is_over().negate() & self.is_stopped().negate()
		if tab == "used":
			return (self.balance <= 0) & self.is_stopped().negate()
		if tab == "expired":
			return (self.balance > 0) & self.is_over() & self.is_stopped().negate()
		return self.table.name.isnotnull()

	def matches(self, search: str):
		"""The end of a code as the register shows it, a whole code, or a customer. A longer piece of a code finds
		nothing: typed sign after sign, it would give the whole one away."""
		code, customer = Upper(self.table.coupon_code), frappe.qb.DocType("Customer")
		typed = search.upper().lstrip("….").strip()
		named = (
			frappe.qb.from_(customer)
			.select(customer.name)
			.where(customer.customer_name.like(f"%{escape(search)}%") | (customer.email_id == search))
		)
		ended = code.like(f"%{escape(typed)}") if 1 < len(typed) <= CODE_END else code == typed
		# A code shorter than that is shown by half: a search would confirm the other half in a hundred tries.
		return self.table.customer.isin(named) | ((Length(self.table.coupon_code) >= CODE_END * 2) & ended)

	def select(self, *columns):
		return frappe.qb.from_(self.table).select(*columns).where(self.is_card())

	def count_tabs(self, search: str = "", conditions=None) -> dict:
		counts = [Coalesce(Sum(Case().when(self.in_tab(tab), 1).else_(0)), 0).as_(tab) for tab in TABS]
		query = self.select(*counts)
		return {
			tab: cint(n) for tab, n in (self.narrow(query, search, conditions).run(as_dict=True)[0]).items()
		}

	def narrow(self, query, search: str, conditions=None):
		for field, operator, value in parse_list_conditions(conditions, tuple(FILTERS)):
			build = build_number_condition if field == "balance" else build_day_condition
			query = query.where(build(self.table[FILTERS[field]], operator, value))
		return query.where(self.matches(search)) if search else query

	def columns(self) -> list:
		fields = ["name", "coupon_code", "coupon_type", "customer", "creation", "valid_from", "valid_upto"]
		return [self.table[field] for field in [*fields, ledger.BALANCE, *self.fields]]


def escape(text: str) -> str:
	return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def get_cards(
	tab="all",
	search=None,
	start=0,
	page_length=PAGE_LENGTH,
	sort_by="date",
	sort_order="desc",
	conditions=None,
) -> dict:
	empty = {"cards": [], "total": 0, "tab_counts": dict.fromkeys(TABS, 0), "owed": get_owed()}
	if not ledger.has_cards():
		return empty
	register, search = Register(), cstr(search).strip()
	tab = tab if tab in TABS else "all"
	counts = register.count_tabs(search, conditions)
	direction = frappe.qb.asc if sort_order == "asc" else frappe.qb.desc
	column = register.table[SORTS.get(sort_by, "creation")]
	rows = (
		register.narrow(register.select(*register.columns()), search, conditions)
		.where(register.in_tab(tab))
		.orderby(column, order=direction)
		.orderby(register.table.name)
		.limit(min(cint(page_length) or PAGE_LENGTH, MAX_PAGE_LENGTH))
		.offset(cint(start))
		.run(as_dict=True)
	)
	names = get_customer_names(rows)
	return {
		**empty,
		"cards": [describe(row, names) for row in rows],
		"total": counts[tab],
		"tab_counts": counts,
	}


def get_owed() -> dict:
	"""What the shop still has to honour, and how many of these cards end before the end of next month."""
	month = get_last_day(add_months(today(), 1))
	owed = {"amount": 0.0, "cards": 0, "ending": 0, "ending_until": cstr(month)}
	if not ledger.has_cards():
		return owed
	register = Register()
	ends = register.table.valid_upto.isnotnull() & (register.table.valid_upto <= month)
	row = (
		register.select(
			Coalesce(Sum(register.balance), 0).as_("amount"),
			Count("*").as_("cards"),
			Coalesce(Sum(Case().when(ends, 1).else_(0)), 0).as_("ending"),
		)
		.where(register.in_tab("with_balance"))
		.run(as_dict=True)[0]
	)
	return {**owed, "amount": flt(row.amount, 2), "cards": cint(row.cards), "ending": cint(row.ending)}


def get_customer_names(rows) -> dict:
	names = list({row.customer for row in rows if row.customer})
	filters = {"name": ["in", names]}
	return dict(frappe.get_all("Customer", filters, ["name", "customer_name"], as_list=True)) if names else {}


# One card


def describe(row: frappe._dict, names: dict) -> dict:
	balance = flt(row.get(ledger.BALANCE), 2)
	value = max(balance, flt(row.get(VALUE), 2), flt(row.get(TILL_VALUE), 2))
	source, document = get_source(row)
	return {
		"ref": ledger.get_ref(row.name),
		"code": ledger.masked(row.coupon_code),
		"customer": row.customer or None,
		"customer_name": names.get(row.customer) or row.customer or None,
		"source": source,
		"document": document,
		"date": cstr(getdate(row.creation)),
		"value": value,
		"balance": balance,
		"valid_upto": get_end(row),
		"state": get_state(row, balance, value),
	}


def get_source(row) -> tuple[str | None, str | None]:
	"""Where the card comes from, None for one nothing says it of; and the invoice that sold it."""
	if invoice := row.get(SOLD_INVOICE) or row.get(OLD_SHOP_SALE):
		return "shop", invoice
	if row.get(SOURCE) == GIVEN:
		return "given", None
	if row.get(SOURCE) == IMPORTED:
		return "imported", None
	if row.get(ledger.TILL_FLAG) or row.get(TILL_SALE):
		return "till", row.get(TILL_SALE) or None
	return None, None


def get_end(row) -> str | None:
	"""A card switched off ended the day before (cards.switch_off): its own date is kept beside."""
	end = row.get(DATE_BEFORE) if cint(row.get(ledger.DISABLED)) else row.valid_upto
	return cstr(end) if end else None


def get_state(row, balance: float, value: float) -> str:
	if row.get(VOIDED_BY):
		return "taken_back"
	if cint(row.get(ledger.DISABLED)):
		return "off"
	if balance <= 0:
		return "used"
	if row.valid_upto and getdate(row.valid_upto) < getdate(today()):
		return "expired"
	return "new" if balance >= value else "started"


def get_one(ref: str) -> dict | None:
	card = ledger.find_card(ref)
	if not card:
		return None
	register = Register()
	row = register.select(*register.columns()).where(register.table.name == card.name).run(as_dict=True)[0]
	shown, moves = describe(row, get_customer_names([row])), get_moves(row)
	return {
		**shown,
		"reason": row.get(REASON) or None,
		"vat": {SOLD_WITH_VAT: "at_sale", SOLD_WITHOUT_VAT: "at_use"}.get(row.get(ORIGIN)),
		"uses": sum(1 for move in moves if move["kind"] == "spent"),
		"moves": moves,
	}


def get_moves(row) -> list[dict]:
	"""What happened to a card, the latest first: what the shop noted on it, its sale, and what the till took."""
	moves = [read_note(comment, row.coupon_code) for comment in get_notes(row.name)]
	source, document = get_source(row)
	if source in ("shop", "till"):
		value = max(flt(row.get(field), 2) for field in (VALUE, TILL_VALUE, ledger.BALANCE))
		moves.append(
			{
				"kind": "sold",
				"at": row.creation,
				"source": source,
				"document": document,
				"change": value,
				"left": value,
			}
		)
	moves += get_till_uses(row)
	return sorted(moves, key=lambda move: cstr(move["at"]), reverse=True)


def get_notes(card_name: str) -> list:
	filters = {"reference_doctype": "Coupon Code", "reference_name": card_name, "comment_type": "Info"}
	fields = ["creation", "owner", "subject", "content"]
	return frappe.get_all("Comment", filters=filters, fields=fields, order_by="creation desc, name desc")


def read_note(comment, code: str) -> dict:
	"""`facts` as ledger.note wrote them, or the words alone: the old shop's, and ours from before they were kept."""
	try:
		facts = frappe.parse_json(comment.subject or "{}")
	except ValueError:
		facts = {}
	facts = facts if isinstance(facts, dict) else {}
	text = strip_html(cstr(comment.content)).replace(code or "\0", ledger.masked(code))
	if facts and text.endswith(")"):
		text = text.rpartition(" (")[
			0
		]  # the mark ledger.note ends its words with, for ledger.was_noted alone
	by = get_fullname(comment.owner) if comment.owner not in ("Guest", "Administrator") else None
	return {"kind": "note", "source": None, **facts, "at": comment.creation, "text": text, "by": by}


def get_till_uses(row) -> list[dict]:
	"""The till writes nothing on a card: its invoices say what they took off it."""
	meta = frappe.get_meta("Sales Invoice")
	if not all(meta.has_field(field) for field in TILL_USE):
		return []
	named, used = TILL_USE
	invoices = frappe.get_all(
		"Sales Invoice",
		filters={named: ["in", [row.name, row.coupon_code]], used: [">", 0], "docstatus": 1, "is_return": 0},
		fields=["name", "creation", used],
	)
	return [
		{
			"kind": "spent",
			"at": invoice.creation,
			"source": "till",
			"document": invoice.name,
			"change": -flt(invoice.get(used), 2),
		}
		for invoice in invoices
	]
