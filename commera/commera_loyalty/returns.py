# //// Neoffice — added file (no upstream equivalent). What a credit note gives back of the points and the gift card.
"""An article that comes back gives back its part of what paid it, at the price it was sold at: the rest is money. A
journal books the points and a card sold without VAT; any other card is in the credit note's own discount."""

import math
from collections import Counter

import frappe
from frappe import _
from frappe.utils.data import cint, flt, getdate

from commera.commera_loyalty import ledger, points
from commera.commera_loyalty.cart import ADDED, CARD, TAKEN
from commera.commera_loyalty.orders import JOURNAL, get_paid_line, get_total, leave_the_credit_limit
from commera.commera_loyalty.points_orders import get_points_orders, read_points_left
from commera.platform.db import latest_committed_reads
from commera.platform.session import system_user_session

GIVES_BACK = (
	"custom_commera_credit_note"  # on a Journal Entry: the credit note whose points and card it books
)
INVOICE = "Sales Invoice"
ENTRY = "Loyalty Point Entry"
CODES = "custom_code_order_discount"  # what the discount codes hold of `discount_amount`
OF_LINE = "distributed_discount_amount"  # ERPNext: the part of the document's discount a line bears
ON_LINE = (
	"mapped_additional_discount_amount"  # ERPNext: the discount of its own order, on each unit of a line
)
NOTE_AMOUNTS = ("grand_total", "rounded_total", "discount_amount", CODES)
A_FEW_CENTS = 0.05  # what the rounding of the lines leaves of a whole discount


def before_submit(note, method=None):
	"""Sales Invoice before_submit, and before neoffice_theme locks the points of a return (`neoffice_locks_before_points`):
	ERPNext writes the points first, a checkout writes on the card first. Each would wait for the other."""
	if is_followed(note):
		lock_as_a_checkout(note)


def lock_as_a_checkout(note):
	with latest_committed_reads():
		frappe.db.get_value(
			INVOICE, note.return_against, "name", for_update=True
		)  # as the shop's own return does
		for card in sorted({order.get(CARD) for order in get_orders(note, TAKEN)}):
			ledger.read_card(card, for_update=True)
		frappe.db.get_value("Customer", note.customer, "name", for_update=True)


def on_submit(note, method=None):
	"""Sales Invoice on_submit, after ERPNext's own. Two returns of an invoice follow one another: what the first one
	gave is read under a lock, a plain read would keep what this transaction saw before it waited."""
	if not is_followed(note):
		return
	# neoffice_theme, before us or after, counts the customer's points again at each db_set once it wrote its own: only after ours
	written = note.flags.pop("points_are_written", None)
	with latest_committed_reads():
		invoice = frappe.get_doc(INVOICE, note.return_against, for_update=True)
		if cint(note.loyalty_points) and get_points_orders(
			invoice
		):  # amended: a copy of what the first one gave
			note.db_set({"loyalty_points": 0, "loyalty_amount": 0}, update_modified=False)
		give_back(note, invoice)
		write_redemption(invoice, note)
	note.flags.points_are_written = written


def before_cancel(note, method=None):
	"""Sales Invoice before_cancel: ERPNext would only untie the journal from the credit note."""
	if not is_followed(note):
		return
	lock_as_a_checkout(note)
	with system_user_session():
		filters = {GIVES_BACK: note.name, "docstatus": 1}
		for name in frappe.get_all("Journal Entry", filters=filters, pluck="name"):
			journal = frappe.get_doc("Journal Entry", name)
			journal.flags.ignore_permissions = True
			journal.flags.credit_note_is_cancelled = True
			journal.cancel()
	take_cards_again(note)


def on_cancel(note, method=None):
	"""Sales Invoice on_cancel, after ERPNext's own."""
	if is_followed(note):
		with latest_committed_reads():
			take_points_again(note)


def on_journal_cancel(journal, method=None):
	"""Journal Entry on_cancel, by somebody at the desk: the credit note stays, and gives money alone."""
	name = journal.get(GIVES_BACK)
	if not name or journal.flags.credit_note_is_cancelled:
		return
	note = frappe.get_doc(INVOICE, name)
	take_cards_again(note, JOURNAL)  # a card that lowered the invoice is in the credit note itself
	count = cint(note.loyalty_points)
	note.db_set({"loyalty_points": 0, "loyalty_amount": 0}, update_modified=False)
	note.loyalty_points = count
	with points.as_first_used(note.customer, note.company):
		take_points_again(note)


def is_followed(note) -> bool:
	"""The till gives back what it took by itself. A site not migrated yet has nowhere to keep the journal."""
	if not note.get("is_return") or not note.get("return_against") or note.get("is_pos"):
		return False
	return frappe.get_meta("Journal Entry").has_field(GIVES_BACK)


def gives_the_points_back(note) -> bool:
	"""Hook `neoffice_points_given_back_elsewhere` of neoffice_theme, which gives back the points of any other sale, on the
	credit note itself: those an order was paid with come back here, by the journal."""
	if not is_followed(note):
		return False
	return bool(get_points_orders(frappe.get_doc(INVOICE, note.return_against)))


# The parts


class Part:
	"""One thing that paid the invoice as money does: a card sold without VAT, or the points."""

	def __init__(self, paid: float, given: float, share: float, order=None):
		self.order = order
		self.paid, self.given = flt(paid, 2), flt(given, 2)
		self.now = max(flt(self.paid * share - self.given, 2), 0)

	@property
	def left(self) -> float:
		return max(flt(self.paid - self.given - self.now, 2), 0)


class PointsPart(Part):
	def __init__(self, invoice, notes: list, share: float):
		super().__init__(invoice.loyalty_amount, -sum(flt(row.loyalty_amount) for row in notes), share)
		self.points = cint(invoice.loyalty_points)
		self.points_given = -sum(cint(row.loyalty_points) for row in notes)
		self.rate = flt(invoice.loyalty_amount) / self.points
		if self.left:  # points are whole: money, or the card, takes the difference
			whole = points.money((self.points_given + self.count) * self.rate)
			self.now = max(flt(min(whole, self.paid) - self.given, 2), 0)

	@property
	def count(self) -> int:
		if not self.left:
			return self.points - self.points_given
		count = math.floor((self.given + self.now) / self.rate + 0.5 + 1e-9) - self.points_given
		return min(max(count, 0), self.points - self.points_given)


def give_back(note, invoice):
	notes, back, by_points, by_card = count_parts(note, invoice)

	credits = []
	if by_points and by_points.now:
		center = invoice.cost_center or invoice.loyalty_redemption_cost_center
		credits.append((invoice.loyalty_redemption_account, center, by_points.now))
	for part in by_card:
		if part.now:
			line = get_paid_line(part.order.get(JOURNAL))
			credits.append((line.account, line.cost_center, part.now))
	if credits:
		book(note, invoice, credits)
	if by_points and by_points.now:
		values = {"loyalty_points": -by_points.count, "loyalty_amount": -by_points.now}
		note.db_set(values, update_modified=False)
	for part in by_card:
		ledger.give_back(part.order.get(CARD), part.order.name, part.now, credit_note=note.name)
	for order, amount in get_discount_parts(invoice, notes, back):
		ledger.give_back(order.get(CARD), order.name, amount, credit_note=note.name)


def count_parts(note, invoice, for_update: bool = True) -> tuple:
	"""(credit notes, goods back, the points, the cards), each part with what `note` gives back of it `now`. A note still
	in memory counts too: the desk's returns window says its amounts before it is written (`tell_the_window`)."""
	notes = get_notes(invoice.name, for_update)
	names = [row.name for row in notes]
	unsaved = [] if note.name in names else [note]
	notes += [frappe._dict({name: row.get(name) for name in NOTE_AMOUNTS}) for row in unsaved]
	back = get_goods_back(invoice, names, unsaved, for_update)
	by_points = get_points_part(invoice, notes, back)
	by_card = get_card_parts(invoice, names, back, for_update)
	credited = sum(abs(get_total(row)) for row in notes)
	share_out(by_points, by_card, abs(get_total(note)), credited, get_total(invoice))
	return notes, back, by_points, by_card


def share_out(by_points, by_card: list, worth: float, credited: float, total: float):
	"""`now` of each part, the points first: never above what this credit note is worth, and never so little that the
	credit notes together owe more money than money paid."""
	parts = [part for part in (by_points, *by_card) if part]
	room = flt(worth, 2)
	for part in parts:
		part.now = min(part.now, room)
		room = flt(room - part.now, 2)
	money = total - sum(part.paid for part in parts)
	missing = flt(credited - money - sum(part.given + part.now for part in parts), 2)
	for part in reversed(parts):  # a card holds any amount, points are whole
		more = max(min(missing, part.left, room), 0)
		part.now = flt(part.now + more, 2)
		missing, room = flt(missing - more, 2), flt(room - more, 2)


def get_notes(invoice_name: str, for_update: bool = True) -> list:
	"""The submitted credit notes of an invoice, the one being submitted included."""
	filters = {"return_against": invoice_name, "is_return": 1, "docstatus": 1}
	fields = ["name", *NOTE_AMOUNTS, "loyalty_points", "loyalty_amount"]
	return list(frappe.db.get_values(INVOICE, filters, fields, as_dict=True, for_update=for_update))


def get_goods_back(
	invoice, notes: list[str], unsaved: list = (), for_update: bool = True
) -> dict[str, tuple[float, float]]:
	"""{order: (what its lines were sold for, what of it came back)}."""
	sold = {row.name: row for row in invoice.items}
	goods = {}
	for row in invoice.items:
		total, back = goods.get(row.sales_order, (0.0, 0.0))
		goods[row.sales_order] = (total + flt(row.qty) * flt(row.rate), back)
	filters = {"parent": ["in", notes or [""]], "parenttype": INVOICE}
	fields = ["sales_invoice_item", "qty", "rate"]
	rows = frappe.db.get_values(f"{INVOICE} Item", filters, fields, as_dict=True, for_update=for_update)
	for row in [*rows, *(line for note in unsaved for line in note.items)]:
		line = sold.get(row.sales_invoice_item)
		if not line or abs(flt(row.rate) - flt(line.rate)) > 0.005:
			continue
		total, back = goods[line.sales_order]
		goods[line.sales_order] = (total, back + abs(flt(row.qty)) * flt(line.rate))
	return goods


def get_share(goods: dict, orders: list[str]) -> float:
	total = sum(goods[order][0] for order in orders if order in goods)
	back = sum(goods[order][1] for order in orders if order in goods)
	if total <= 0:
		return 0.0
	return 1.0 if back >= total - 0.005 else back / total


def get_points_part(invoice, notes: list, goods: dict) -> PointsPart | None:
	orders = get_points_orders(invoice) if cint(invoice.loyalty_points) > 0 else []
	return PointsPart(invoice, notes, get_share(goods, orders)) if orders else None


def get_card_parts(invoice, notes: list[str], goods: dict, for_update: bool = True) -> list[Part]:
	"""One for each order whose card paid this invoice by its journal."""
	parts = []
	for order in get_orders(invoice, JOURNAL):
		rows = [row for row in invoice.get("advances") or [] if row.reference_name == order.get(JOURNAL)]
		paid = sum(flt(row.allocated_amount) for row in rows)
		if paid <= 0:
			continue
		given = ledger.get_given_back(order.get(CARD), order.name, for_update=for_update)
		here = sum(row.amount for row in given if row.credit_note in notes)
		part = Part(paid, here, get_share(goods, [order.name]), order)
		part.now = max(min(part.now, flt(order.get(TAKEN)) - sum(row.amount for row in given)), 0)
		parts.append(part)
	return parts


def get_discount_parts(invoice, notes: list, goods: dict) -> list[tuple]:
	"""(order, amount) for each card that lowered this invoice: what the discount of the credit notes is of it."""
	names = [row.name for row in notes]
	orders = [
		order for order in get_orders(invoice, ADDED) if flt(order.get(TAKEN)) > 0 and get_discount(order) > 0
	]
	given = {row.name: ledger.get_given_back(row.get(CARD), row.name, for_update=True) for row in orders}
	here = {name: sum(row.amount for row in rows if row.credit_note in names) for name, rows in given.items()}
	discounts = get_line_discounts(invoice, names) or get_header_discounts(
		invoice, notes, orders, goods, here
	)
	parts = []
	for order in orders:
		taken = flt(order.get(TAKEN))
		whole, back = discounts.get(order.name, (0, 0))
		if whole <= 0:
			continue
		share = 1.0 if back >= whole - A_FEW_CENTS else back / whole
		left = taken - sum(row.amount for row in given[order.name])
		amount = flt(min(taken * share - here[order.name], left), 2)
		if amount > 0:
			parts.append((order, amount))
	return parts


def get_header_discounts(invoice, notes: list, orders: list, goods: dict, here: dict) -> dict:
	"""{order: (its discount, what came back of it)}, where the lines do not say it: one order, or a discount typed
	again over several."""
	names = sorted(order for order in goods if order)
	if len(names) <= 1:
		billed = get_discount(invoice)
		back = sum(get_discount(row) for row in notes)
		back = billed if back >= billed - A_FEW_CENTS else back
		# Billed in two, an order has more discount than this invoice; with the merchant's own on top, it has less.
		return {order.name: (max(get_discount(order), billed), back) for order in orders}
	found, codes = read_order_discounts(invoice, names, goods)
	whole = {order.name: found[order.name].whole for order in orders}
	held = {order.name: whole[order.name] * here[order.name] / flt(order.get(TAKEN)) for order in orders}
	# What an order without a card had of the discount is no card's.
	elsewhere = sum(found[name].here * get_share(goods, [name]) for name in found if name not in whole)
	# A credit note spreads the code over all it takes back, the goods of an order without one included.
	by_code = codes * get_share(goods, [name for name in found if found[name].had_code])
	left = sum(abs(flt(row.discount_amount)) for row in notes) - by_code - elsewhere - sum(held.values())
	billed = {name: found[name].here for name in whole}
	came_back = {name: billed[name] * get_share(goods, [name]) for name in whole}
	# The cards of the goods that came back first, then what is left on the others.
	for wanted in (came_back, billed):
		for name in whole:
			more = max(min(wanted[name] - held[name], left), 0)
			held[name] += more
			left -= more
	return {name: (whole[name], held[name]) for name in whole}


def read_order_discounts(invoice, names: list[str], goods: dict) -> tuple[dict, float]:
	"""Each order's discount without its codes, `here` for what this invoice bills of it, then the codes of the invoice:
	as its credit notes write theirs, tax excluded once ERPNext brought two orders together."""
	on_lines = Counter()
	for row in frappe.get_all("Sales Order Item", {"parent": ["in", names]}, ["parent", OF_LINE]):
		on_lines[row.parent] += flt(row.get(OF_LINE))
	found, codes, codes_written = {}, 0.0, 0.0
	fields = ["name", "total", "discount_amount", CODES]
	for order in frappe.get_all("Sales Order", {"name": ["in", names]}, fields):
		rate = 1.0
		if invoice.apply_discount_on == "Net Total" and flt(order.discount_amount):
			rate = on_lines[order.name] / abs(flt(order.discount_amount)) or 1.0
		billed = min(goods[order.name][0] / flt(order.total), 1) if flt(order.total) else 0
		whole, by_code = get_discount(order) * rate, abs(flt(order.get(CODES)))
		found[order.name] = frappe._dict(whole=whole, here=whole * billed, had_code=by_code > 0)
		codes += by_code
		codes_written += by_code * rate
	return found, abs(flt(invoice.get(CODES))) * (codes_written / codes if codes else 0)


def get_line_discounts(invoice, notes: list[str]) -> dict[str, tuple[float, float]]:
	"""{order: (its discount, what came back of it)}, tax excluded, for an invoice of several orders: ERPNext keeps the
	discount of each on its own lines, and on those of the credit notes."""
	if not any(flt(row.get(ON_LINE)) for row in invoice.items):
		return {}
	order_of = {row.name: row.sales_order for row in invoice.items}
	filters = {"parent": ["in", sorted({row.sales_order for row in invoice.items if row.sales_order})]}
	whole, back = Counter(), Counter()
	for row in frappe.get_all("Sales Order Item", filters=filters, fields=["parent", OF_LINE]):
		whole[row.parent] += flt(row.get(OF_LINE))
	filters = {"parent": ["in", notes], "parenttype": INVOICE}
	fields = ["sales_invoice_item", OF_LINE]
	for row in frappe.db.get_values(f"{INVOICE} Item", filters, fields, as_dict=True, for_update=True):
		back[order_of.get(row.sales_invoice_item)] += abs(flt(row.get(OF_LINE)))
	return {order: (whole[order], back[order]) for order in whole}


def get_discount(doc) -> float:
	"""Without the codes, which a credit note reverses on their own (discounts/pricing.py)."""
	return flt(abs(flt(doc.discount_amount)) - abs(flt(doc.get(CODES))), 2)


def get_orders(invoice, field: str) -> list:
	"""The orders this invoice bills that have a card and `field`."""
	meta = frappe.get_meta("Sales Order")
	names = sorted({row.sales_order for row in invoice.items if row.get("sales_order")})
	if not names or not all(meta.has_field(name) for name in (CARD, field)):
		return []
	filters = {"name": ["in", names], CARD: ["is", "set"]}
	fields = ["name", "discount_amount", CODES, CARD, TAKEN, field]
	rows = frappe.get_all("Sales Order", filters=filters, fields=fields, order_by="name")
	return [row for row in rows if row.get(field)]


# What the returns window of the desk says


def tell_the_window(note) -> list[dict]:
	"""Hook `neo_return_given_otherwise` of neoffice_theme: what of this credit note, written or in memory, goes back as
	points or on a gift card. A card that lowered the invoice already lowers its credit note."""
	if not is_followed(note):
		return []
	invoice = frappe.get_doc(INVOICE, note.return_against)
	if note.docstatus:
		points_back, by_points = 0, 0
		if gives_the_points_back(note):  # the theme says those of a sale made at the desk
			points_back, by_points = -cint(note.loyalty_points), -flt(note.loyalty_amount)
		by_card = [
			(order.get(CARD), row.amount)
			for order in get_orders(invoice, JOURNAL)
			for row in ledger.get_given_back(order.get(CARD), order.name)
			if row.credit_note == note.name
		]
	else:
		_notes, _back, part, cards = count_parts(note, invoice, for_update=False)
		points_back, by_points = (part.count, part.now) if part else (0, 0)
		by_card = [(card.order.get(CARD), card.now) for card in cards]
	said = [{"amount": flt(by_points, 2), "said": points.say_points(points_back)}] if by_points > 0 else []
	for name, amount in by_card:
		if amount > 0:
			code = ledger.masked(frappe.db.get_value("Coupon Code", name, "coupon_code"))
			said.append({"amount": flt(amount, 2), "said": f"{_('Gift Card')} {code}"})
	return said


# The books


def book(note, invoice, credits: list[tuple]):
	"""Takes the parts off what the credit note leaves open, or off the invoice it was set against."""
	amount = flt(sum(credit for _account, _center, credit in credits), 2)
	open_amount = max(-flt(frappe.db.get_value(INVOICE, note.name, "outstanding_amount")), 0)
	on_note = min(amount, flt(open_amount, 2))
	rows = [
		{"account": account, "cost_center": center, "credit_in_account_currency": credit}
		for account, center, credit in credits
	]
	for name, debit in ((note.name, on_note), (invoice.name, flt(amount - on_note, 2))):
		if debit > 0:
			rows.append(
				{
					"account": note.debit_to,
					"party_type": "Customer",
					"party": note.customer,
					"debit_in_account_currency": debit,
					"reference_type": INVOICE,
					"reference_name": name,
				}
			)
	with system_user_session():
		journal = frappe.get_doc(
			{
				"doctype": "Journal Entry",
				"voucher_type": "Journal Entry",
				"company": note.company,
				"posting_date": note.posting_date,
				"user_remark": _("Points and gift card given back by credit note {0}").format(note.name),
				GIVES_BACK: note.name,
				"accounts": rows,
			}
		)
		journal.flags.ignore_permissions = True
		journal.check_credit_limit = leave_the_credit_limit
		journal.insert(ignore_permissions=True)
		journal.submit()
	note.outstanding_amount = frappe.db.get_value(INVOICE, note.name, "outstanding_amount")


def write_redemption(invoice, note) -> bool:
	"""The points the invoice still uses. ERPNext deletes them all with each credit note, made or cancelled, and
	writes back those the invoice earned alone. False when the customer no longer has them."""
	used = cint(invoice.loyalty_points)
	if used <= 0 or not get_points_orders(invoice):
		return True
	# Read by neoffice_theme, which comes before or after: with every point given back no line says it was done.
	note.flags.points_used_are_written = True
	frappe.db.get_value(
		"Customer", invoice.customer, "name", for_update=True
	)  # one order or return at a time
	redeemed = {"invoice_type": INVOICE, "invoice": invoice.name, "redeem_against": ["is", "set"]}
	frappe.db.delete(ENTRY, redeemed)
	left = used + sum(cint(row.loyalty_points) for row in get_notes(invoice.name))
	for source in read_sources(invoice) if left > 0 else []:
		count = min(source.left, left)
		if count > 0:
			write_redeemed(invoice, source, count)
			left -= count
	return left <= 0


def read_sources(invoice) -> list:
	"""The points the customer received and still has, those that expire first in front: ERPNext's own order, whose
	reading (`apply_loyalty_points`) takes no lock."""
	filters = {name: invoice.get(name) for name in ("customer", "loyalty_program", "company")}
	fields = ["name", "loyalty_points", "redeem_against", "invoice", "expiry_date", "loyalty_program_tier"]
	order = "expiry_date asc, creation asc"
	rows = frappe.db.get_values(ENTRY, filters, fields, as_dict=True, for_update=True, order_by=order)
	spent = Counter()
	for row in rows:
		spent[row.redeem_against] += min(cint(row.loyalty_points), 0)
	for row in rows:
		row.left = cint(row.loyalty_points) + spent[row.name] if cint(row.loyalty_points) > 0 else 0
	day = getdate(invoice.posting_date)
	return [row for row in rows if row.invoice != invoice.name and row.expiry_date and row.expiry_date >= day]


def write_redeemed(invoice, source, count: int):
	entry = frappe.get_doc(
		{
			"doctype": ENTRY,
			"company": invoice.company,
			"loyalty_program": invoice.loyalty_program,
			"loyalty_program_tier": source.loyalty_program_tier,
			"customer": invoice.customer,
			"invoice_type": INVOICE,
			"invoice": invoice.name,
			"redeem_against": source.name,
			"loyalty_points": -count,
			"purchase_amount": invoice.grand_total,
			"expiry_date": source.expiry_date,
			"posting_date": invoice.posting_date,
		}
	)
	entry.insert(ignore_permissions=True)


def take_points_again(note):
	invoice = frappe.get_doc(INVOICE, note.return_against)
	account = (invoice.customer, invoice.loyalty_program, invoice.company)
	before = read_points_left(*account)
	has_them = write_redemption(invoice, note)
	if not cint(note.loyalty_points):
		return
	# An order not invoiced yet holds its points without saying where they come from: the balance alone tells. One that
	# did not move was below zero already, by points that expired.
	left = read_points_left(*account)
	if has_them and (left >= 0 or left >= before):
		return
	frappe.throw(
		_(
			"Credit note {0} gave {1} loyalty points back and the customer has used them since: it can no longer be"
			" cancelled."
		).format(note.name, -cint(note.loyalty_points))
	)


def take_cards_again(note, field: str = TAKEN):
	for order in get_orders(note, field):
		for row in ledger.get_given_back(order.get(CARD), order.name, for_update=True):
			if row.credit_note == note.name:
				ledger.take_again(order.get(CARD), order.name, row.amount, note.name)
