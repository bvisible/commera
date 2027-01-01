# //// Neoffice — added file (no upstream equivalent). The points a purchase earns, announced and credited alike.
"""ERPNext credits an invoice on its total with tax, at the level the buyer reaches with it. The shop announces
that same count, and `settle_entry` takes out what ERPNext cannot know: a gift card earns once, when it is spent."""

import math

import frappe
from erpnext.accounts.doctype.loyalty_program.loyalty_program import get_loyalty_details
from erpnext.selling.doctype.customer.customer import get_loyalty_programs
from frappe.utils.data import cint, flt, getdate, today

from commera.commera_loyalty import points
from commera.commera_loyalty.cart import ADDED, CARD, TAKEN
from commera.commera_loyalty.orders import get_paying_account
from commera.commera_loyalty.sales import SOLD_INVOICE, get_minted_item
from commera.customers.party import _get_default_territory
from commera.neo_core import get_new_customer_group
from commera.shipping.free_delivery import get_tax_rate
from commera.taxes.service import get_store_tax_context

INVOICES = ("Sales Invoice", "POS Invoice")
BANNED = "Loyalty Program Banned Customer"  # neoffice_theme: the customers a program leaves out
AT_SALE = "neo_amount_at_sale"  # neoffice_theme: what a sale counted before its first credit note
# A factor is stored with nine decimals: 1.5 point a franc is 0.666666667, which makes 149.99999985 of 100.00.
FACTOR_ERROR = 0.5e-9


# The count


def count_points(amount: float, factor: float | None) -> int:
	"""ERPNext's whole points, without losing the one its rounded factor hides."""
	factor = flt(factor) or 1.0
	count = flt(amount) / factor
	return math.floor(count + count * FACTOR_ERROR / factor + 1e-9) if count > 0 else 0


def get_rules(program) -> list:
	"""The levels of a program, the lowest first."""
	return sorted(program.collection_rules, key=lambda rule: flt(rule.min_spent))


def get_level(program, spent: float):
	"""The highest level `spent` reaches, the lowest one below them all: the rule ERPNext credits with."""
	rules = get_rules(program)
	reached = [rule for rule in rules if flt(spent, 2) >= flt(rule.min_spent, 2)]
	return reached[-1] if reached else next(iter(rules), None)


def get_spent(customer: str, program: str, company: str, on=None) -> float:
	"""What the buyer spent so far, as ERPNext keeps it on the points' entries, expired or not."""
	details = get_loyalty_details(customer, program, on or today(), company, include_expired_entry=True)
	return flt(details.get("total_spent"))


def count_sale(doc, total: float, by_card: float) -> float:
	"""What a sale of `total` earns on: a gift card it sells does not earn, `by_card` was paid for and does."""
	item = None if doc.get("is_pos") else get_minted_item()  # the till makes its own cards
	cards = [row for row in doc.items if item and row.item_code == item]
	if len(cards) == len(doc.items) and not doc.get("is_return"):  # a card may come back with the delivery
		return 0.0
	bought = sum(get_line_total(doc, row) for row in cards)
	lines = sum(get_line_total(doc, row) for row in doc.items)
	if not lines:  # a card paid it all: the shares are those of the prices
		lines, sold = (sum(abs(flt(row.amount)) for row in rows) for rows in (doc.items, cards))
	else:
		sold = bought  # below zero together with the lines where a card pays the delivery too
	return flt(total - bought + by_card * (1 - sold / lines if lines else 1), 2)


def get_line_total(doc, row) -> float:
	"""A line with its tax. A price that holds it is read as it is: from the net, 145.00 comes back as 145.01."""
	sign = -1 if doc.get("is_return") else 1
	rates = frappe.parse_json(row.get("item_tax_rate") or "{}") or {}
	taxes = [tax for tax in doc.get("taxes") or [] if tax.charge_type == "On Net Total"]
	if not flt(doc.get("discount_amount")) and all(cint(tax.included_in_print_rate) for tax in taxes):
		return sign * flt(row.amount)
	rate = sum(flt(rates.get(tax.account_head, tax.rate)) for tax in taxes)
	return sign * flt(row.net_amount) * (1 + rate / 100)


def get_card_part(doc, orders: list) -> float:
	"""What a gift card the shop sold took off this document, where it pays as a discount (orders.py)."""
	orders = [order for order in orders if flt(order.get(ADDED)) and is_sold_here(order.get(CARD))]
	discount = sum(abs(flt(order.discount_amount)) for order in orders)
	if not discount:
		return 0.0
	taken = sum(flt(order.get(TAKEN)) for order in orders)
	return min(taken * abs(flt(doc.discount_amount)) / discount, taken)


def is_sold_here(card: str | None) -> bool:
	"""A card offered, or whose sale earned points already, earns nothing more when it is spent."""
	if not card or not frappe.get_meta("Coupon Code").has_field(SOLD_INVOICE):
		return False
	sale = frappe.db.get_value("Coupon Code", card, SOLD_INVOICE)
	return bool(sale) and not has_earned(sale)


def has_earned(sale: str) -> bool:
	"""Whether the points of this sale count the card too: ERPNext wrote them before the shop took it out."""
	total, by_points = frappe.db.get_value("Sales Invoice", sale, ["grand_total", "loyalty_amount"]) or (0, 0)
	amounts = ["purchase_amount"]
	if frappe.get_meta("Loyalty Point Entry").has_field(AT_SALE):
		amounts.append(AT_SALE)
	filters = {"invoice": sale, "redeem_against": ["is", "not set"]}
	rows = frappe.get_all("Loyalty Point Entry", filters=filters, fields=amounts)
	counted = max((flt(row[field]) for row in rows for field in amounts), default=0)
	return flt(total) > 0 and counted > flt(total) - cint(by_points) - 0.005


# The entry ERPNext writes


def settle_entry(entry, method=None):
	"""Loyalty Point Entry before_insert. Only what ERPNext counted from an invoice is counted again."""
	if entry.redeem_against or not entry.invoice or entry.invoice_type not in INVOICES:
		return
	invoice = frappe.get_doc(entry.invoice_type, entry.invoice)
	filters = {"return_against": invoice.name, "is_return": 1, "docstatus": 1}
	notes = get_credit_notes(invoice, frappe.get_all(invoice.doctype, filters=filters, pluck="name"))
	total = flt(invoice.grand_total) - cint(invoice.loyalty_amount)
	returned = sum(abs(flt(note.grand_total)) for note in notes)
	program = frappe.get_cached_doc("Loyalty Program", entry.loyalty_program)
	if not is_the_books_count(entry, program, total - returned):
		return
	sale, back = count_purchase(invoice, notes, total)
	spent = get_spent(entry.customer, program.name, entry.company, entry.posting_date)
	level = get_level(program, spent + sale)
	entry.purchase_amount = max(flt(sale - back, 2), 0)
	entry.loyalty_points = count_points(entry.purchase_amount, level and level.collection_factor)
	if level:
		entry.loyalty_program_tier = level.tier_name


def get_credit_notes(invoice, names: list, for_update: bool = False) -> list:
	notes = [frappe.get_doc(invoice.doctype, name, for_update=for_update) for name in names]
	for note in notes:
		note.is_pos = invoice.get("is_pos")  # its card lines are read as those of the sale
	return notes


def count_purchase(invoice, notes: list, total: float) -> tuple[float, float]:
	"""(what `total` of a sale counts for the points, what its credit notes gave back)."""
	orders = get_card_orders(invoice)
	sale = count_sale(invoice, total, get_card_part(invoice, orders))
	return sale, sum(
		count_sale(note, abs(flt(note.grand_total)), get_card_part(note, orders)) for note in notes
	)


def count_for_points(invoice, names: list) -> tuple[float, float]:
	"""Hook `neoffice_count_for_points` of neoffice_theme, which lowers the points of a sale as it is given back: the
	totals leave out what a gift card paid as a discount, and hold the cards the sale sold."""
	return count_purchase(
		invoice, get_credit_notes(invoice, names, for_update=True), flt(invoice.grand_total)
	)


def is_the_books_count(entry, program, amount: float) -> bool:
	"""ERPNext's own count, at one of the levels: points somebody gave on an invoice are left as they are."""
	factors = [flt(rule.collection_factor) or 1.0 for rule in program.collection_rules] or [1.0]
	return abs(flt(entry.purchase_amount) - amount) <= 0.005 and any(
		cint(entry.loyalty_points) == cint(amount / factor) for factor in factors
	)


def get_card_orders(invoice) -> list:
	"""The orders this invoice bills that a gift card paid as a discount, or the invoice itself at the till."""
	names = sorted({row.sales_order for row in invoice.items if row.get("sales_order")})
	if not names:
		return get_till_card(invoice)
	if not frappe.get_meta("Sales Order").has_field(ADDED):
		return []
	fields = ["name", "discount_amount", CARD, TAKEN, ADDED]
	return frappe.get_all("Sales Order", filters={"name": ["in", names], ADDED: [">", 0]}, fields=fields)


def get_till_card(invoice) -> list:
	"""A card the shop sold and the till took (POS Next writes it on the invoice), read as an order's."""
	discount = abs(flt(invoice.discount_amount))
	card = invoice.get("posa_coupon_code") or invoice.get("coupon_code")
	if not card or not discount:
		return []
	taken = min(flt(invoice.get("posa_gift_card_amount_used")) or discount, discount)
	return [frappe._dict({"discount_amount": discount, CARD: card, TAKEN: taken, ADDED: taken})]


# The program of a buyer


def get_program(customer: str | None, company: str):
	"""The program that credits this buyer's next invoice, None without one of this company, open today."""
	name = customer and frappe.db.get_value("Customer", customer, "loyalty_program")
	name = name or get_program_to_join(customer)
	program = frappe.get_cached_doc("Loyalty Program", name) if name else None
	if not program or (program.company and program.company != company) or is_banned(customer, program):
		return None
	day = getdate(today())
	started = not program.from_date or getdate(program.from_date) <= day
	return program if started and (not program.to_date or getdate(program.to_date) >= day) else None


def is_banned(customer: str | None, program) -> bool:
	"""neoffice_theme credits these buyers nothing: they are promised nothing, and offered no use of points."""
	children = program.get_all_children() if customer else []
	return any(row.doctype == BANNED and row.customer == customer for row in children)


def get_program_to_join(customer: str | None) -> str | None:
	"""The shop's program for a buyer without one, where ERPNext gives it to its new customers (Auto Opt In)."""
	name = frappe.db.get_single_value(points.SETTINGS, "loyalty_program", cache=True)
	if not name:
		return None
	if customer:
		buyer = frappe.get_cached_doc("Customer", customer)
	else:
		buyer = frappe._dict(customer_group=get_new_customer_group(), territory=_get_default_territory())
	# The till's walk-in customer is everybody's: ERPNext keeps it out of the programs too.
	return name if not buyer.get("used_by_system") and name in get_loyalty_programs(buyer) else None


def join_program(order, method=None):
	"""Sales Order on_submit: a buyer the shop promised points to is in the program before the invoice."""
	if order.order_type != "Shopping Cart" or not points.is_offered():
		return
	if frappe.db.get_value("Customer", order.customer, "loyalty_program"):
		return
	if program := get_program(order.customer, order.company):
		values = {"loyalty_program": program.name}
		frappe.db.set_value("Customer", order.customer, values, update_modified=False)


# What the pages announce


def get_credit(customer: str | None, company: str, amount: float) -> frappe._dict | None:
	"""What an invoice of `amount` will credit, and at which level; None where there is nothing to say."""
	if amount <= 0 or not points.is_offered():
		return None
	if frappe.session.user == "Guest":
		if not frappe.get_cached_doc(points.SETTINGS).show_to_guests:
			return None
		customer = None  # counted at the level of the address he typed, he would learn that it bought here
	program = get_program(customer, company)
	if not program:
		return None
	spent = get_spent(customer, program.name, company) if customer else 0
	level = get_level(program, spent + amount)
	earned = count_points(amount, level and level.collection_factor)
	if not earned:
		return None
	value = points.money(earned * flt(program.conversion_factor))
	return frappe._dict(points=earned, value=value, amount=amount, spent=spent, level=level, program=program)


def get_taxed_price(price: float, item_code: str | None, company: str) -> float:
	"""The price a buyer pays for one unit, where the shop shows it before tax."""
	amount = flt(price)
	if item_code and not get_store_tax_context()["prices_include_tax"]:
		amount *= 1 + flt(get_tax_rate(item_code, company)) / 100
	return flt(amount, 2)


def get_cart_credit(quotation) -> frappe._dict | None:
	"""What the invoice of this cart will credit."""
	if not points.is_offered():
		return None
	customer = quotation.party_name if quotation.quotation_to == "Customer" else None
	return get_order_credit(as_ordered(quotation), customer)


def get_order_credit(order, customer: str | None) -> frappe._dict | None:
	"""What the invoice of this order will credit."""
	by_points = points.get_value_on(order)
	# ERPNext takes whole francs of points off the sum that earns.
	total = flt(order.grand_total) + by_points - cint(by_points)
	return get_credit(customer, order.company, count_sale(order, total, get_card_part(order, [order])))


def as_ordered(quotation):
	"""The cart at its order's price: a gift card sold without VAT pays the order, and lowers the cart alone."""
	if not flt(quotation.get(ADDED)) or not get_paying_account(quotation.get(CARD), quotation.company):
		return quotation
	order = frappe.get_doc(quotation.as_dict())
	order.discount_amount = max(flt(order.discount_amount) - flt(order.get(ADDED)), 0)
	order.set(ADDED, 0)
	order.calculate_taxes_and_totals()
	return order
