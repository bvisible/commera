# //// Neoffice — added file (no upstream equivalent). The shop's gift cards, created when their sale is paid.
"""Selling the gift card item of the shop (Commera Gift Card Settings), one card per unit once the sale is paid.

A sale cancelled or returned takes back the cards nobody spent, and is refused once one was spent: what to give
back for the rest is the business's decision. The amendment of a cancelled sale takes the same cards back.

A gift card item the webshop sells stays the webshop's: it creates those cards itself.
"""

import json
import secrets

import frappe
from frappe import _
from frappe.utils.data import add_months, cint, flt, today

from commera import listed_addresses  # //// Neoffice
from commera.commera_loyalty import emails, ledger
from commera.commera_loyalty.orders import ORIGIN, SALE_ACCOUNT, SOLD_WITHOUT_VAT
from commera.discounts.allocations import get_allocations

SOLD_INVOICE = "custom_commera_invoice"
SOLD_ROW = "custom_commera_invoice_row"
VALUE = "custom_commera_value"
VOIDED_BY = "custom_commera_voided_by"
SOLD_WITH_VAT = "Sold with VAT"
# No 0/O nor 1/I: the code is read off a paper and typed.
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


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
	code = new_code()
	months = cint(frappe.db.get_single_value("Commera Gift Card Settings", "valid_months"))
	card = frappe.get_doc(
		{
			"doctype": "Coupon Code",
			# The name shows in lists and links: it never carries the whole code.
			"coupon_name": f"{_('Gift Card')} {value:.2f} {code[-4:]} {frappe.generate_hash(length=6)}",
			"coupon_type": "Gift Card",
			"coupon_code": code,
			"customer": invoice.customer,
			"pricing_rule": ledger.shared_rule(value),
			"valid_from": today(),
			"valid_upto": add_months(today(), months) if months > 0 else None,
			ledger.BALANCE: value,
			VALUE: value,
			SOLD_INVOICE: invoice.name,
			SOLD_ROW: row.name,
			**get_origin(invoice, row),
		}
	)
	if card.meta.has_field("original_gift_card_amount"):  # POS Next reads it
		card.original_gift_card_amount = value
	card.insert(ignore_permissions=True)
	return card.name


def new_code() -> str:
	for _attempt in range(20):
		code = "-".join("".join(secrets.choice(CODE_ALPHABET) for _ in range(4)) for _ in range(3))
		if not frappe.db.exists("Coupon Code", {"coupon_code": code}):
			return code
	frappe.throw(_("Please try again"))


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
	fields = ["name", "coupon_code", ledger.BALANCE, VALUE, VOIDED_BY]
	return [frappe.db.get_value("Coupon Code", name, fields, as_dict=True, for_update=True) for name in names]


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
	ledger.note(
		card.name, f"void {document}", _("Voided: {0} took back the sale of this gift card.").format(document)
	)


def restore(card, document: str, **values):
	values |= {ledger.BALANCE: flt(card.get(VALUE), 2), "used": 0, VOIDED_BY: None}
	frappe.db.set_value("Coupon Code", card.name, values, update_modified=False)
	text = _("Given back: {0} no longer holds this gift card's sale back.").format(document)
	ledger.note(card.name, f"back {document}", text)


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
	item = get_card_item()
	rows = [row for row in credit_note.items if item and row.item_code == item]
	if not rows:
		return
	pool = [card for card in sold_cards(credit_note.return_against) if not card.get(VOIDED_BY)]
	for row in rows:
		value = get_value(credit_note, row)
		for _unit in range(cint(abs(flt(row.qty)))):
			same = [card for card in pool if abs(flt(card.get(VALUE)) - value) < 0.01] or pool
			if not same:
				return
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
