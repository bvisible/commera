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
from commera.commera_loyalty.orders import ORIGIN, SALE_ACCOUNT, SOLD_WITHOUT_VAT
from commera.discounts.allocations import get_allocations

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
		take_back_returned(invoice)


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
		if flt(frappe.db.get_value("Sales Invoice", name, "outstanding_amount"), 2) <= 0:
			continue
		cards = [card for card in sold_cards(name) if not card.get(VOIDED_BY)]
		for card in cards:
			if not is_unspent(card):
				refuse_spent(card)
		for card in cards:
			void(card, entry.name)


def is_voided_by_payment(card) -> bool:
	return bool(card.get(VOIDED_BY)) and bool(frappe.db.exists("Payment Entry", card.get(VOIDED_BY)))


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
	# Paid again after its payment was cancelled: the same cards, with the same codes.
	for card in filter(is_voided_by_payment, sold_cards(invoice.name)):
		restore(card, card.get(VOIDED_BY))
	if invoice.get("amended_from"):
		give_back_to_amendment(invoice, rows)
	new = []
	for row in rows:
		made = frappe.db.count("Coupon Code", {SOLD_ROW: row.name})
		new += [mint(invoice, row) for _unit in range(max(cint(row.qty) - made, 0))]
	if cards := [name for name in new if name]:
		emails.queue_card_codes(invoice.name, cards)


def get_value(invoice, row) -> float:
	"""What the buyer paid for one card, in the company's currency: the line's price, less its share of a code
	on the whole sale. A gift card used to pay is money, not a discount: it lowers nothing here.
	"""
	rows = get_allocations(invoice)
	discount = abs(sum(flt(entry["amount"]) for entry in rows if entry.get("discount_class") == "Order"))
	total = abs(sum(flt(other.amount) for other in invoice.items))
	value = abs(flt(row.base_rate))
	if discount and total:
		value *= max(1 - discount / total, 0)
	return flt(value, 2)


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
	if not frappe.get_meta("Coupon Code").has_field(OLD_SHOP_SALE):
		return False
	invoices = get_billed_invoices(order)
	return bool(invoices) and bool(frappe.db.exists("Coupon Code", {OLD_SHOP_SALE: ["in", invoices]}))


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
		return any(not card.get(VOIDED_BY) or is_voided_by_payment(card) for card in cards)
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
		# A cancelled credit note gives back the cards it had taken.
		for card in sold_cards(invoice.get("return_against")):
			if card.get(VOIDED_BY) == invoice.name:
				restore(card, invoice.name)
		return
	# Cards a cancelled payment took are the sale's now, so that its amendment finds them.
	for card in filter(is_voided_by_payment, sold_cards(invoice.name)):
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
	pool = [card for card in sold_cards(credit_note.return_against) if not card.get(VOIDED_BY)]
	sold_lines = {card.get(SOLD_ROW) for card in pool}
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
			same = [
				card
				for card in pool
				if (card.get(SOLD_ROW) == line if line else own is None or card.name in own)
			]
			same = [card for card in same if abs(flt(card.get(VALUE)) - value) < 0.01] or same
			if not same:
				break
			unspent = [card for card in same if is_unspent(card)]
			if not unspent:
				refuse_spent(same[0])
			pool.remove(unspent[0])
			void(unspent[0], credit_note.name)


def give_back_to_amendment(invoice, rows):
	"""The amendment of a cancelled sale takes back the cards the cancel had voided, row by row and by value."""
	cards = [card for card in sold_cards(invoice.amended_from) if card.get(VOIDED_BY) == invoice.amended_from]
	for row in rows:
		for _unit in range(cint(row.qty)):
			value = get_value(invoice, row)
			card = next((card for card in cards if abs(flt(card.get(VALUE)) - value) < 0.01), None)
			if not card:
				break
			cards.remove(card)
			restore(card, invoice.amended_from, **{SOLD_INVOICE: invoice.name, SOLD_ROW: row.name})
