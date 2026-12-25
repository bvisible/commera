# //// Neoffice — added file (no upstream equivalent). What the shop tells a buyer about the points.
"""In the lists, in the cart, after an order and in the account. `earning.py` counts, `points.py` holds the balance and
`levels.py` places the buyer; here they become what a page shows, to the signed-in buyer alone."""

import frappe
from frappe import _
from frappe.utils.caching import request_cache
from frappe.utils.data import cint, flt, getdate, today

from commera import guest_gates, shop
from commera.commera_loyalty import points
from commera.commera_loyalty.earning import (
	INVOICES,
	count_points,
	get_cart_credit,
	get_level,
	get_order_credit,
	get_program,
	get_spent,
	get_taxed_price,
)
from commera.commera_loyalty.levels import get_rate, get_standing
from commera.commera_loyalty.points import say_money, say_number, say_points
from commera.commera_loyalty.points_orders import HOLD_TYPE, NEVER
from commera.commera_loyalty.sales import get_minted_item
from commera.sdk.format import date

MOVES = 8  # what the account shows before "older moves"
MOST_MOVES = 200


# In the lists and on a product's page


@request_cache
def get_visitor_offer(user: str) -> frappe._dict | None:
	"""The program of who looks at the shop and what he spent, read once for a whole list."""
	if not points.is_offered():
		return None
	if user == "Guest" and not frappe.get_cached_doc(points.SETTINGS).show_to_guests:
		return None
	company = points.get_cart_company()
	customer = points.get_portal_customer(user) if user != "Guest" else None
	program = get_program(customer, company)
	if not program:
		return None
	spent = get_spent(customer, program.name, company) if customer else 0
	return frappe._dict(program=program, spent=spent, company=company, card=get_minted_item())


def get_points_line(price: float | None, item_code: str | None, theme=None) -> str | None:
	"""The words under a price: the points one unit earns. None where the shop or its theme says nothing."""
	if price is None or (theme is not None and not cint(theme.get("show_points"))):
		return None
	if guest_gates.get_buying_mode() == shop.CATALOGUE:
		return None  # nobody buys there
	offer = get_visitor_offer(frappe.session.user)
	if not offer or (item_code and item_code == offer.card):
		return None
	amount = get_taxed_price(price, item_code, offer.company)
	level = get_level(offer.program, offer.spent + amount)
	earned = count_points(amount, level and level.collection_factor)
	if not earned:
		return None
	phrase = (theme and theme.get("points_text")) or ""
	if phrase.strip():
		return phrase.replace("{points}", say_number(earned))
	return _("Earn {0}", context="Loyalty points").format(say_points(earned))


def get_points_lines(product: dict, theme) -> list[tuple]:
	"""The line of each size of a page, as `(size, words)`; one alone, with no size, where they all say the same."""
	sizes = [(size["id"], size["price"]) for size in product["variants"]] or [(None, product["price"])]
	lines = [(code, line) for code, price in sizes if (line := get_points_line(price, code, theme))]
	if len(lines) == len(sizes) and len({line for _code, line in lines}) == 1:
		return [(None, lines[0][1])]
	return lines


def get_gauge(program, *sums, **options) -> dict | None:
	"""The buyer's gauge, unless the merchant keeps the levels to himself (program.py)."""
	hidden = cint(frappe.db.get_single_value(points.SETTINGS, "hide_gauge", cache=True))
	return None if hidden else get_standing(program, *sums, **options)


# In the cart and at the checkout


def get_loyalty_block(cart, quotation) -> dict:
	"""The priced cart's "loyalty" key, only where there is something to say."""
	state = get_cart_state(cart, quotation)
	return {"loyalty": state} if state else {}


def get_cart_state(cart, quotation) -> dict | None:
	"""The balance of the signed-in shopper, what the cart takes of it and what it earns."""
	earned = get_earned_state(quotation)
	balance = points.get_balance(points.get_portal_customer(cart.user), quotation.company)
	if not balance or not (balance["usable"] or cart.get(points.USED)):
		return earned if earned["earn"] else None
	return {
		**balance,
		"number": say_number(balance["points"]),
		**get_used_state(quotation, balance),
		**earned,
	}


def get_used_state(quotation, balance: dict) -> dict:
	used = cint(quotation.get(points.USED))
	return {
		"used": used,
		"used_number": say_number(used),
		"used_value": points.get_value_on(quotation),
		"left_text": say_points(balance["points"] - used),
	}


def get_state_at_checkout(document) -> dict:
	"""What the order takes and earns with its delivery and its fees, which the cart does not count yet."""
	customer = points.get_portal_customer(frappe.session.user) if frappe.session.user != "Guest" else None
	balance = points.get_balance(customer, document.company)
	return {**(get_used_state(document, balance) if balance else {}), **get_earned_state(document)}


def get_earned_state(quotation) -> dict:
	"""What a cart earns, with the gauge of the buyer."""
	credit = get_cart_credit(quotation)
	if not credit:
		return {"earn": None, "standing": None}
	# A visitor may have typed somebody else's address: what that customer spent is not told.
	known = frappe.session.user != "Guest"
	return {
		"earn": {"points": credit.points, "value": credit.value, "text": say_points(credit.points)},
		"standing": get_gauge(credit.program, credit.spent, credit.amount) if known else None,
	}


# After an order


def get_order_points(name: str) -> dict | None:
	"""What an order earned, or will at its invoice, for the page that thanks its buyer. The caller checks who reads."""
	order = frappe.get_doc("Sales Order", name)
	if order.docstatus != 1 or not points.is_offered():
		return None
	program = get_program(order.customer, order.company)
	if not program:
		return None
	invoices = get_order_invoices(name)
	entries = get_credited_entries(invoices)
	spent = get_spent(order.customer, program.name, order.company)
	if entries:
		earned = sum(entry.loyalty_points for entry in entries)
		amount = flt(sum(flt(entry.purchase_amount) for entry in entries), 2)
		before = flt(spent - amount, 2) if is_latest(order, program.name, entries) else spent
		standing = get_gauge(program, spent, before=before)
		level = get_level(program, spent)
	elif invoices:
		return None  # billed, and it earned nothing: a gift card, or everything came back
	else:
		credit = get_order_credit(order, order.customer)
		if not credit:
			return None
		earned, amount, level = credit.points, credit.amount, credit.level
		standing = get_gauge(program, spent, amount)
	balance = points.get_balance(order.customer, order.company)
	make_up = points.read_make_up(
		order.customer, program.name, order.company, tuple(entry.name for entry in entries)
	)
	return {
		"points": earned,
		"text": say_points(earned),
		"credited": bool(entries),
		"amount": say_money(amount),
		"rate": get_rate(level),
		"balance": say_points(balance["points"]) if balance else None,
		"value": say_money(balance["value"]) if balance and balance["value"] else None,
		"made_up": say_made_up(make_up["made"])
		if entries
		else say_will_make_up(min(make_up["left"], earned)),
		"standing": standing,
	}


def say_made_up(count: int) -> str | None:
	"""Why the balance grew less than what the order earned."""
	if count <= 0:
		return None
	if count == 1:
		return _("1 of them makes up for the points of items you returned.")
	return _("{0} of them make up for the points of items you returned.").format(say_number(count))


def say_will_make_up(count: int) -> str | None:
	"""The order is not billed yet: its points will not all be added to the balance."""
	if count <= 0:
		return None
	if count == 1:
		return _("1 of them will make up for the points of items you returned.")
	return _("{0} of them will make up for the points of items you returned.").format(say_number(count))


def get_order_invoices(name: str) -> list[str]:
	filters = {"sales_order": name, "docstatus": 1}
	return frappe.get_all("Sales Invoice Item", filters=filters, pluck="parent", distinct=True)


def get_credited_entries(invoices: list[str]) -> list:
	if not invoices:
		return []
	return frappe.get_all(
		"Loyalty Point Entry",
		filters={
			"invoice_type": "Sales Invoice",
			"invoice": ["in", invoices],
			"redeem_against": ["is", "not set"],
			"loyalty_points": [">", 0],
			# At zero everything came back, and only points already used are left
			"purchase_amount": [">", 0],
		},
		fields=["name", "loyalty_points", "purchase_amount", "creation"],
		order_by="creation desc",
	)


def is_latest(order, program: str, entries: list) -> bool:
	"""Whether nothing was bought since: only then is what the buyer spent before this order known."""
	later = {
		"customer": order.customer,
		"loyalty_program": program,
		"company": order.company,
		"creation": [">", entries[0].creation],
		"purchase_amount": [">", 0],
		"redeem_against": ["is", "not set"],
	}
	return not frappe.db.exists("Loyalty Point Entry", later)


# In the account


def get_points_page(show_all: bool = False) -> dict | None:
	"""The balance, the gauge, the next points to expire and the moves of the signed-in shopper."""
	balance = points.get_my_points()
	if not balance:
		return None
	company = points.get_cart_company()
	customer = points.get_portal_customer(frappe.session.user)
	program = frappe.get_cached_doc("Loyalty Program", balance["program"])
	moves = get_moves(customer, program)
	left = points.read_make_up(customer, program.name, company)["left"]
	return {
		**balance,
		"text": say_points(balance["points"]),
		"value_text": say_money(balance["value"]) if balance["value"] else None,
		"expiring": get_next_expiry(customer, program.name, company),
		"to_make_up": say_to_make_up(left),
		"standing": get_gauge(program, get_spent(customer, program.name, company)),
		"moves": moves if show_all else moves[:MOVES],
		"has_more": not show_all and len(moves) > MOVES,
	}


def say_to_make_up(count: int) -> str | None:
	if count <= 0:
		return None
	if count == 1:
		return _(
			"You returned items after using the points they earned you. The next point you earn makes up for them."
		)
	return _(
		"You returned items after using the points they earned you. The next {0} points you earn make up for them."
	).format(say_number(count))


def get_next_expiry(customer: str, program: str, company: str) -> dict | None:
	"""The points that expire first and are still there: ERPNext spends the oldest ones first."""
	rows = frappe.get_all(
		"Loyalty Point Entry",
		filters={
			"customer": customer,
			"loyalty_program": program,
			"company": company,
			"expiry_date": [">=", today()],
		},
		fields=["name", "loyalty_points", "redeem_against", "expiry_date"],
		order_by="expiry_date, creation",
	)
	left = {row.name: row.loyalty_points for row in rows if row.loyalty_points > 0}
	held = 0
	for row in rows:
		if row.loyalty_points >= 0:
			continue
		if row.redeem_against in left:
			left[row.redeem_against] += row.loyalty_points
		else:
			held -= row.loyalty_points
	expiring, day = 0, None
	for row in rows:
		count = left.get(row.name, 0)
		taken = min(max(count, 0), held)
		held -= taken
		if count <= taken:
			continue
		if day and row.expiry_date != day:
			break
		day = row.expiry_date
		expiring += count - taken
	if not day or getdate(day) >= getdate(NEVER):
		return None
	return {"points": expiring, "text": say_points(expiring), "date": date(day)}


def get_moves(customer: str, program) -> list[dict]:
	"""The latest first, one line for an order's points even where ERPNext took them from several purchases."""
	entries = frappe.get_all(
		"Loyalty Point Entry",
		filters={
			"customer": customer,
			"loyalty_program": program.name,
			"posting_date": ["<=", today()],
			"loyalty_points": ["!=", 0],  # a gift card earns none, and ERPNext writes its entry all the same
		},
		fields=[
			"posting_date",
			"loyalty_points",
			"purchase_amount",
			"invoice_type",
			"invoice",
			"expiry_date",
			"redeem_against",
		],
		order_by="creation desc, name desc",
		limit=MOST_MOVES,
	)
	orders = get_orders_of(
		{entry.invoice for entry in entries if entry.invoice and entry.invoice_type == "Sales Invoice"}
	)
	returned = get_returned(entries)
	moves, spent_on = [], {}
	for entry in entries:
		if entry.redeem_against and entry.invoice in spent_on:
			spent_on[entry.invoice]["points"] += entry.loyalty_points
			continue
		move = {
			"label": get_move_label(entry, orders.get(entry.invoice), entry.invoice in returned),
			"date": date(entry.posting_date),
			"points": entry.loyalty_points,
			"expired": entry.loyalty_points > 0 and getdate(entry.expiry_date) < getdate(today()),
			"spends": bool(entry.redeem_against) or entry.invoice_type == HOLD_TYPE,
		}
		if entry.redeem_against:
			spent_on[entry.invoice] = move
		moves.append(move)
	for move in moves:
		value = points.money(-move["points"] * flt(program.conversion_factor))
		move["value"] = say_money(value) if move["spends"] and value > 0 else None
		move["points"] = ("+" if move["points"] > 0 else "\u2212") + say_number(abs(move["points"]))
	return moves


def get_returned(entries: list) -> set[str]:
	"""The purchases that came back whole, their points already used: those stay among the moves, fewer each time the next ones
	make up for them (neoffice_theme, loyalty/sales.py)."""
	emptied = [
		entry.invoice
		for entry in entries
		if entry.invoice and entry.loyalty_points > 0 and flt(entry.purchase_amount) <= 0
	]
	if not emptied:
		return set()
	filters = {"return_against": ["in", emptied], "is_return": 1, "docstatus": 1}
	return set(frappe.get_all("Sales Invoice", filters=filters, pluck="return_against"))


def get_move_label(entry, order: str | None, returned: bool = False) -> str:
	if entry.invoice_type == HOLD_TYPE:
		return _("Held for order {0}").format(entry.invoice)
	if not entry.invoice or entry.invoice_type not in INVOICES:
		return _("Adjustment")
	if entry.redeem_against:
		return _("Used on {0}").format(order or entry.invoice)
	label = _("Order {0}").format(order) if order else _("Purchase {0}").format(entry.invoice)
	return _("{0}: items returned, points already used").format(label) if returned else label


def get_orders_of(invoices: set[str]) -> dict[str, str]:
	"""The order a buyer knows, in place of the invoice that credited it."""
	if not invoices:
		return {}
	rows = frappe.get_all(
		"Sales Invoice Item",
		filters={"parent": ["in", sorted(invoices)], "sales_order": ["is", "set"]},
		fields=["parent", "sales_order"],
		distinct=True,
		order_by="sales_order desc",
	)
	return {row.parent: row.sales_order for row in rows}
