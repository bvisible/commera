# //// Neoffice — added file (no upstream equivalent). The shop's gift cards, created when their sale is paid.
"""Selling the gift card item of the shop (Commera Gift Card Settings), one card per unit once the sale is paid.

A sale cancelled or returned takes back the cards nobody spent, and is refused once one was spent: what to give
back for the rest is the business's decision. The amendment of a cancelled sale takes the same cards back.

A gift card item the webshop sells stays the webshop's: it creates those cards itself.
"""

import json

import frappe
from frappe import _
from frappe.utils.data import cint, flt

from commera import listed_addresses  # //// Neoffice
from commera.commera_loyalty import emails, ledger
from commera.commera_loyalty.cards import VALUE, is_held_by, make_card, switch_off, switch_on
from commera.commera_loyalty.cart import ADDED
from commera.commera_loyalty.orders import ORIGIN, SALE_ACCOUNT, SOLD_WITHOUT_VAT
from commera.shipping.shown_total import get_card_part_of

SOLD_INVOICE = "custom_commera_invoice"
SOLD_ROW = "custom_commera_invoice_row"
VOIDED_BY = "custom_commera_voided_by"
OLD_SHOP_SALE = "sales_invoice"
SOLD_WITH_VAT = "Sold with VAT"


def get_card_item() -> str | None:
	"""The gift card item the shop sells, None without one."""
	if not frappe.get_meta("Coupon Code").has_field(SOLD_INVOICE):
		return None
	return frappe.db.get_single_value("Commera Gift Card Settings", "gift_card_item") or None


def get_card_items() -> set[str]:
	"""Every item sold here as a gift card: Commera's own, and those the webshop still sells."""
	items = {get_card_item()} - {None}
	webshop = listed_addresses.is_webshop_installed() and frappe.db.exists("DocType", "Website Item")
	if webshop and frappe.get_meta("Website Item").has_field("is_gift_card"):
		items.update(frappe.get_all("Website Item", filters={"is_gift_card": 1}, pluck="item_code"))
	return items


def get_minted_item() -> str | None:
	"""The item whose sale creates cards here. While the webshop sells it, the webshop creates its cards."""
	item = get_card_item()
	return None if not item or is_sold_by_webshop(item) else item


def is_sold_by_webshop(item: str) -> bool:
	return bool(
		listed_addresses.is_webshop_installed()  # //// Neoffice — its doctypes outlive the app
		and frappe.db.exists("DocType", "Website Item")
		and frappe.get_meta("Website Item").has_field("is_gift_card")
		and frappe.db.exists("Website Item", {"item_code": item, "is_gift_card": 1})
	)


def on_invoice_submit(invoice, method=None):
	if not invoice.get("is_return"):
		mint_for(invoice)
	elif invoice.get("return_against"):
		lock_sale(invoice.return_against)
		take_back_returned(invoice)
		if flt(invoice.grand_total) and not cint(invoice.get("update_outstanding_for_self")):
			# What it took off may be all the sale still owed: the cards already paid are due.
			mint_for(frappe.get_doc("Sales Invoice", invoice.return_against))


def lock_sale(name: str):
	"""Before its cards, as its payments do."""
	frappe.db.get_value("Sales Invoice", name, "name", for_update=True)


def mint_paid_by(entry, method=None):
	"""Payment Entry on_submit: the sales it pays in full."""
	for name in {row.reference_name for row in entry.references if row.reference_doctype == "Sales Invoice"}:
		mint_for(frappe.get_doc("Sales Invoice", name))


def void_unpaid(entry, method=None):
	"""Payment Entry on_cancel: a sale unpaid again takes its cards back, and keeps its payment once one was
	used."""
	if not frappe.get_meta("Coupon Code").has_field(SOLD_INVOICE):
		return
	for name in {row.reference_name for row in entry.references if row.reference_doctype == "Sales Invoice"}:
		void_while_owed(name, entry.name)


def void_while_owed(invoice_name: str, document: str, keep_used: bool = False):
	"""`document`, just cancelled, had paid the sale or been taken off it. A used card keeps a payment, never a credit
	note made by mistake: nothing could undo it."""
	if flt(frappe.db.get_value("Sales Invoice", invoice_name, "outstanding_amount"), 2) <= 0:
		return
	cards = [card for card in sold_cards(invoice_name) if not card.get(VOIDED_BY)]
	used = [card for card in cards if not is_unspent(card)]
	if used and not keep_used:
		refuse_spent(used[0])
	for card in cards:
		if card not in used:
			void(card, document)


def waits_for_payment(card) -> bool:
	"""Taken back by void_while_owed: the sale paid again, the same card is on again. That document may be deleted since."""
	if not (document := card.get(VOIDED_BY)):
		return False
	invoice = frappe.db.get_value("Sales Invoice", document, ["is_return", "docstatus"], as_dict=True)
	return not invoice or bool(invoice.is_return and invoice.docstatus == 2)


def mint_for(invoice):
	"""Create the cards a paid sale still owes. A sale of the till creates none: the till makes its own."""
	if invoice.docstatus != 1 or invoice.get("is_return") or invoice.get("is_pos"):
		return
	item = get_minted_item()
	rows = [row for row in invoice.items if item and row.item_code == item]
	if not rows:
		return
	# Two payments of one sale arrive together: the second waits here, then finds the cards.
	if flt(frappe.db.get_value("Sales Invoice", invoice.name, "outstanding_amount", for_update=True), 2) > 0:
		return
	if was_never_paid(invoice) or were_made_by_the_old_shop(invoice):
		return
	new = []
	cards = sold_cards(invoice.name)
	old = read_cards_to_take_over(invoice)
	given_back = read_units_given_back(invoice, rows, cards)
	for row in rows:
		made = [card for card in cards if card.get(SOLD_ROW) == row.name]
		waiting = [card for card in made if waits_for_payment(card)]
		taken = [card for card in made if card.get(VOIDED_BY) and card not in waiting]
		live = len(made) - len(waiting) - len(taken)
		# A unit given back took its card, or its card was never made.
		due = max(cint(row.qty) - max(given_back[row.name], len(taken)) - live, 0)
		# Paid again after its payment was cancelled: the same cards, with the same codes.
		back = waiting[:due]
		for card in back:
			restore(card, card.get(VOIDED_BY))
		value = get_value(invoice, row)
		for _unit in range(due - len(back)):
			if card := next((card for card in old if abs(flt(card.get(VALUE)) - value) < 0.01), None):
				old.remove(card)
				restore(card, invoice.amended_from, **{SOLD_INVOICE: invoice.name, SOLD_ROW: row.name})
			else:
				new.append(mint(invoice, row))
	if made_now := [name for name in new if name]:
		emails.queue_card_codes(invoice.name, made_now)


def was_never_paid(invoice) -> bool:
	"""Credit notes alone brought it to nothing: a card would be money nobody gave."""
	from commera.orders.neo_payments import read_credited_whole

	return bool(read_credited_whole([invoice]))


def read_units_given_back(invoice, rows, cards) -> dict[str, int]:
	"""{line of the sale: the units its credit notes return}. A line typed by hand names none: it returns the card its
	note took back, else the one nearest in value."""
	units = {row.name: 0 for row in rows}
	filters = {"return_against": invoice.name, "is_return": 1, "docstatus": 1}
	for name in frappe.get_all("Sales Invoice", filters, pluck="name", order_by="creation asc"):
		note = frappe.get_doc("Sales Invoice", name)
		taken = [card.get(SOLD_ROW) for card in cards if card.get(VOIDED_BY) == name]
		by_hand = []
		for line in note.items:
			count = cint(abs(flt(line.qty)))
			if sold_line := line.get("sales_invoice_item"):
				if sold_line in units:
					units[sold_line] += count
				taken = [row for row in taken if row != sold_line]
			elif line.item_code == rows[0].item_code:
				by_hand += [line] * count
		for line in by_hand:
			left = [row for row in rows if units[row.name] < cint(row.qty)]
			if line.get("sales_order"):
				left = [row for row in left if row.get("sales_order") == line.sales_order]
			value = get_value(note, line)
			left.sort(key=lambda row: (row.name not in taken, abs(get_value(invoice, row) - value)))
			if left:
				units[left[0].name] += 1
				if left[0].name in taken:
					taken.remove(left[0].name)
	return units


def get_value(doc, row) -> float:
	"""What the buyer paid for one card, in the company's currency: the line's price, less its share of a discount on
	the whole document, a code's as much as one the desk or a rule of ERPNext gave."""
	return flt(abs(flt(row.base_rate)) * get_paid_share(doc, row), 2)


def get_paid_share(doc, row) -> float:
	"""A gift card used to pay is money, not a discount: it lowers nothing here."""
	discount = abs(flt(doc.get("discount_amount")))
	if not discount:
		return 1.0
	on_net = doc.get("apply_discount_on") == "Net Total"
	fixed = sum(flt(tax.tax_amount) for tax in doc.get("taxes") or [] if tax.charge_type == "Actual")
	base = abs(flt(doc.net_total)) if on_net else abs(flt(doc.grand_total) - fixed)
	part = discount / (base + discount)
	orders = {line.sales_order for line in doc.items if line.get("sales_order")}
	if any(flt(line.get("mapped_additional_discount_amount")) for line in doc.items):
		# several orders, each with its own discount and its own card: elsewhere the cents of a line would show
		net, discount = abs(flt(row.net_amount)), abs(flt(row.get("distributed_discount_amount")))
		if not discount:
			return 1.0
		part, orders = discount / (net + discount), {row.get("sales_order")} & orders
	by_card = get_card_part_of(discount, orders) if orders else min(flt(doc.get(ADDED)), discount)
	return 1 - part * (discount - by_card) / discount


def mint(invoice, row):
	value = get_value(invoice, row)
	if value <= 0:
		return
	return make_card(
		value,
		invoice.customer,
		**{SOLD_INVOICE: invoice.name, SOLD_ROW: row.name},
		**get_origin(invoice, row),
	)


def get_origin(invoice, row) -> dict:
	"""How the card was sold, which decides how it pays later (orders.py). Nothing without POS Next's columns."""
	meta = frappe.get_meta("Coupon Code")
	if not (meta.has_field(ORIGIN) and meta.has_field(SALE_ACCOUNT)):
		return {}
	if was_taxed(invoice, row):
		return {ORIGIN: SOLD_WITH_VAT}
	return {ORIGIN: SOLD_WITHOUT_VAT, SALE_ACCOUNT: row.income_account}


def was_taxed(invoice, row) -> bool:
	"""Its item tax template names a rate, or leaves an account the invoice charges VAT on to the invoice's rate."""
	try:
		rates = json.loads(row.get("item_tax_rate") or "{}")
	except ValueError:
		rates = {}
	if not isinstance(rates, dict):
		rates = {}
	if any(flt(rate) > 0 for rate in rates.values()):
		return True
	return any(tax.account_head not in rates for tax in invoice.get("taxes") or [] if flt(tax.rate) > 0)


def sold_cards(invoice_name: str) -> list[frappe._dict]:
	"""The cards a sale created, each under its row's lock."""
	names = frappe.get_all("Coupon Code", {SOLD_INVOICE: invoice_name}, pluck="name", order_by="creation asc")
	return [read_sold_card(name) for name in names]


def read_sold_card(name: str, for_update: bool = True) -> frappe._dict:
	fields = ["name", "coupon_code", ledger.BALANCE, VALUE, VOIDED_BY, SOLD_ROW]
	return frappe.db.get_value("Coupon Code", name, fields, as_dict=True, for_update=for_update)


def get_sold_cards(order: str) -> list[str]:
	"""Every card this order bought, the ones taken back too. One invoice can bill several orders."""
	if not frappe.get_meta("Coupon Code").has_field(SOLD_ROW):
		return []
	rows = frappe.get_all("Sales Invoice Item", {"sales_order": order, "docstatus": 1}, pluck="name")
	if not rows:
		return []
	return frappe.get_all("Coupon Code", {SOLD_ROW: ["in", rows]}, pluck="name", order_by="creation, name")


def get_live_cards(order: str, for_update: bool = False) -> list[frappe._dict]:
	"""The cards of this order that nothing took back, used or not."""
	cards = [read_sold_card(name, for_update) for name in get_sold_cards(order)]
	return [card for card in cards if not card.get(VOIDED_BY)]


def refuse_used_cards(order: str, notes: list):
	"""The credit notes about to be made would be refused by a card already used: said before the provider gives any
	money back."""
	lines = {row.get("sales_invoice_item") for note in notes for row in note.items if flt(row.qty)}
	for card in get_live_cards(order, for_update=True):
		if card.get(SOLD_ROW) in lines and not is_unspent(card):
			refuse_spent(card)
	if has_other_cards(order) and listed_addresses.is_webshop_installed():
		for note in notes:
			refuse_used_webshop_cards(note)


def refuse_used_webshop_cards(note):
	"""The old webshop judges its own cards once the credit note is submitted: its rule, asked before."""
	webshop = frappe.get_module("webshop.webshop.shopping_cart.gift_card_sale")
	if not (values := webshop._card_units_returned(note)):
		return
	sale = frappe.get_doc("Sales Invoice", note.return_against)
	pool = [card for card in webshop._cards_created_by(sale) if not card.taken_by]
	for value in values:
		same = [card for card in pool if abs(flt(card.value) - value) < 0.01] or pool
		if not same:
			return
		unspent = [card for card in same if webshop._unspent(card)]
		if not unspent:
			webshop._refuse_a_spent_card(same[0], note)
		pool.remove(unspent[0])


def hold_cards(order: str):
	"""The provider's answer takes seconds, sometimes days: meanwhile the unused cards of this order are off, for the
	till and the old shop too."""
	for card in get_live_cards(order, for_update=True):
		if is_unspent(card):
			switch_off(ledger.read_card(card.name, for_update=True), order)


def release_cards(order: str):
	"""On again, the cards hold_cards switched off, never one the merchant did."""
	for name in get_sold_cards(order):
		card = ledger.read_card(name, for_update=True)
		if card and is_held_by(card, order):
			switch_on(card)


def has_other_cards(order: str) -> bool:
	"""The old webshop made its own cards for this order: nothing here knows how to take them back."""
	return count_old_shop_cards(get_billed_invoices(order)) > 0


def count_old_shop_cards(invoices: list[str]) -> int:
	if not invoices or not frappe.get_meta("Coupon Code").has_field(OLD_SHOP_SALE):
		return 0
	return frappe.db.count("Coupon Code", {OLD_SHOP_SALE: ["in", invoices]})


def were_made_by_the_old_shop(invoice) -> bool:
	"""More cards than the items it still sells ask for: it had made those of our item too."""
	theirs = sum(cint(row.qty) for row in invoice.items if is_sold_by_webshop(row.item_code))
	return count_old_shop_cards([invoice.name]) > theirs


def get_billed_invoices(order: str) -> list[str]:
	filters = {"sales_order": order, "docstatus": 1}
	return frappe.get_all("Sales Invoice Item", filters, pluck="parent", distinct=True)


def can_take_cards_back(order) -> bool:
	"""Cards alone, made here (get_live_cards says if one was used), or none yet: billed or not, their order can be undone."""
	cards = [read_sold_card(name, for_update=False) for name in get_sold_cards(order.name)]
	items = get_card_items() | get_items_of_rows({card.get(SOLD_ROW) for card in cards})
	if any(line.item_code not in items for line in order.items) or has_other_cards(order.name):
		return False
	if cards:  # all given back by credit notes: nothing is left to undo
		return any(not card.get(VOIDED_BY) or waits_for_payment(card) for card in cards)
	invoices = get_billed_invoices(order.name)
	paid = {"name": ["in", invoices], "is_return": 0, "outstanding_amount": ["<=", 0]}
	return not invoices or not frappe.db.exists("Sales Invoice", paid)


def get_items_of_rows(rows: set[str]) -> set[str]:
	"""The items of these invoice lines: the shop may sell its cards under another item since."""
	return (
		set(frappe.get_all("Sales Invoice Item", {"name": ["in", list(rows)]}, pluck="item_code"))
		if rows
		else set()
	)


def is_unspent(card) -> bool:
	return flt(card.get(ledger.BALANCE)) >= flt(card.get(VALUE)) - 0.005


def refuse_spent(card):
	frappe.throw(
		_(
			"Gift card {0} has already been used: {1} of {2} is left on it. Its sale cannot be cancelled or returned."
		).format(
			ledger.masked(card.coupon_code),
			ledger.money(card.get(ledger.BALANCE)),
			ledger.money(card.get(VALUE)),
		),
		title=_("Gift card already used"),
	)


def void(card, document: str):
	# Never the Pricing Rule: every shop card of this amount shares it.
	values = {ledger.BALANCE: 0, "used": 1, VOIDED_BY: document}
	frappe.db.set_value("Coupon Code", card.name, values, update_modified=False)
	text = _("Voided: {0} took back the sale of this gift card.").format(document)
	change = -flt(card.get(ledger.BALANCE), 2)
	ledger.note(
		card.name, f"void {document}", text, kind="taken_back", document=document, change=change, left=0
	)


def restore(card, document: str, **values):
	values |= {ledger.BALANCE: flt(card.get(VALUE), 2), "used": 0, VOIDED_BY: None}
	frappe.db.set_value("Coupon Code", card.name, values, update_modified=False)
	text = _("Given back: {0} no longer holds this gift card's sale back.").format(document)
	worth = flt(card.get(VALUE), 2)
	ledger.note(
		card.name, f"back {document}", text, kind="sale_back", document=document, change=worth, left=worth
	)


def on_invoice_cancel(invoice, method=None):
	if not frappe.get_meta("Coupon Code").has_field(SOLD_INVOICE):
		return
	if invoice.get("is_return"):
		if not invoice.get("return_against"):
			return
		lock_sale(invoice.return_against)
		# A cancelled credit note gives back the cards it had taken, and those it kept from being made.
		for card in sold_cards(invoice.return_against):
			if card.get(VOIDED_BY) == invoice.name:
				restore(card, invoice.name)
		void_while_owed(invoice.return_against, invoice.name, keep_used=True)
		if any(row.item_code == get_minted_item() for row in invoice.items) and was_paid_since(invoice):
			mint_for(frappe.get_doc("Sales Invoice", invoice.return_against))
		return
	# Cards a cancelled payment took are the sale's now, so that its amendment finds them.
	for card in filter(waits_for_payment, sold_cards(invoice.name)):
		frappe.db.set_value("Coupon Code", card.name, VOIDED_BY, invoice.name, update_modified=False)
	cards = [card for card in sold_cards(invoice.name) if not card.get(VOIDED_BY)]
	for card in cards:
		if not is_unspent(card):
			refuse_spent(card)
	for card in cards:
		void(card, invoice.name)


def take_back_returned(credit_note):
	"""A credit note takes back as many unspent cards as it returns units, of the same value first."""
	if not frappe.get_meta("Coupon Code").has_field(SOLD_INVOICE):
		return
	cards = sold_cards(credit_note.return_against)
	pool = [card for card in cards if not card.get(VOIDED_BY)]
	waiting = [card for card in cards if waits_for_payment(card)]
	sold_lines = {card.get(SOLD_ROW) for card in pool + waiting}
	items = get_items_of_rows(sold_lines)
	for row in credit_note.items:
		# One invoice can bill two orders, and the shop's card item can change: a line takes back its own cards. Typed
		# by hand at the desk, it may name no invoice line, only its order or nothing.
		line, order = row.get("sales_invoice_item"), row.get("sales_order")
		if line not in sold_lines if line else row.item_code not in items:
			continue
		own = set(get_sold_cards(order)) if order and not line else None
		value = get_value(credit_note, row)
		for _unit in range(cint(abs(flt(row.qty)))):
			live = pick_cards(pool, line, own, value)
			if unspent := [card for card in live if is_unspent(card)]:
				pool.remove(unspent[0])
				void(unspent[0], credit_note.name)
			elif same := pick_cards(waiting, line, own, value, exact=bool(live) and not line):
				# Off since its payment was cancelled: the credit note keeps it off, whatever is paid after.
				waiting.remove(same[0])
				values = {VOIDED_BY: credit_note.name}
				frappe.db.set_value("Coupon Code", same[0].name, values, update_modified=False)
			elif live:
				refuse_spent(live[0])
			else:
				break


def was_paid_since(credit_note) -> bool:
	"""Only a payment that came after it can have left a card unmade: an old sale may have paid for a paper one."""
	filters = {
		"against_voucher_type": "Sales Invoice",
		"against_voucher_no": credit_note.return_against,
		"voucher_no": ["!=", credit_note.name],
		"creation": [">", credit_note.creation],
		"delinked": 0,
	}
	return bool(frappe.db.exists("Payment Ledger Entry", filters))


def pick_cards(cards, line, own, value, exact=False) -> list:
	same = [
		card for card in cards if (card.get(SOLD_ROW) == line if line else own is None or card.name in own)
	]
	# the nearest, as `read_units_given_back` counts
	same.sort(key=lambda card: abs(flt(card.get(VALUE)) - value))
	return [card for card in same if abs(flt(card.get(VALUE)) - value) < 0.01] or ([] if exact else same)


def read_cards_to_take_over(invoice) -> list[frappe._dict]:
	"""The amendment of a cancelled sale takes back the cards the cancel had voided."""
	old = invoice.get("amended_from")
	return [card for card in sold_cards(old) if card.get(VOIDED_BY) == old] if old else []
