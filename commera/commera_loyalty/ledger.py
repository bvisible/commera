# //// Neoffice — added file (no upstream equivalent). The gift card ledger, shared with the till and the webshop.
"""A gift card is an ERPNext Coupon Code holding its balance in `gift_card_amount`.

The shop's cards have `coupon_type` "Gift Card", the till's have `pos_next_gift_card`. A spend is noted on the
card as "(<order>)", the mark the webshop reads too, so no order ever takes a card twice.
"""

import hashlib
import json

import frappe
from frappe import _
from frappe.query_builder import CustomFunction
from frappe.query_builder.functions import Concat
from frappe.utils.data import cint, cstr, flt, fmt_money, getdate, today
from frappe.utils.password import get_encryption_key

BALANCE = "gift_card_amount"
TILL_FLAG = "pos_next_gift_card"
DISABLED = "custom_commera_disabled"
CARD_FIELDS = ["name", "coupon_code", "coupon_type", "pricing_rule", "used", "valid_from", "valid_upto"]
NO_LONGER_COVERS = "This gift card no longer covers this amount. Remove it from the cart and apply it again."


def has_cards() -> bool:
	return frappe.get_meta("Coupon Code").has_field(BALANCE)


def get_card(code: str) -> frappe._dict | None:
	"""The card a buyer types, None for anything else (a promotion, an unknown code)."""
	code = (code or "").strip()
	if not code or not has_cards():
		return None
	name = frappe.db.get_value("Coupon Code", {"coupon_code": code})
	return read_card(name) if name else None


def read_card(name: str, for_update: bool = False) -> frappe._dict | None:
	if not name or not has_cards():
		return None
	fields = [*CARD_FIELDS, BALANCE]
	meta = frappe.get_meta("Coupon Code")
	fields += [field for field in (TILL_FLAG, DISABLED) if meta.has_field(field)]
	card = frappe.db.get_value("Coupon Code", name, fields, as_dict=True, for_update=for_update)
	if card and (card.coupon_type == "Gift Card" or card.get(TILL_FLAG)):
		return card
	return None


def get_ref(card_name: str) -> str:
	"""The address of a card on a page. A till's card has its whole code in its name: without the site's secret, the
	address and the end of the code would give the rest away."""
	return hashlib.sha1(f"{card_name}{get_salt()}".encode(), usedforsecurity=False).hexdigest()


def get_salt() -> str:
	return hashlib.sha256(f"gift-card-address:{get_encryption_key()}".encode()).hexdigest()


def find_card(ref: str, for_update: bool = False) -> frappe._dict | None:
	coupon = frappe.qb.DocType("Coupon Code")
	names = (
		frappe.qb.from_(coupon)
		.select(coupon.name)
		.where(CustomFunction("SHA1", ["name"])(Concat(coupon.name, get_salt())) == cstr(ref))
		.run(pluck=True)
	)
	return read_card(names[0], for_update=for_update) if names else None


def refusal(card: frappe._dict) -> str | None:
	"""Why the card cannot pay now, None when it can."""
	if cint(card.get(DISABLED)):
		return _("This gift card has been switched off by the shop.")
	if card.valid_from and getdate(card.valid_from) > getdate(today()):
		return _("This gift card is not valid yet.")
	if card.valid_upto and getdate(card.valid_upto) < getdate(today()):
		return _("This gift card has expired.")
	if flt(card.get(BALANCE), 2) <= 0:
		return _("This gift card has no balance left.")
	return None


def check_usable(card: frappe._dict):
	if reason := refusal(card):
		frappe.throw(reason)


def masked(code: str) -> str:
	"""Enough to tell two cards apart, never enough to spend one: an old shop's code can be four signs long."""
	code = (code or "").strip()
	shown = min(4, len(code) // 2)
	return f"…{code[len(code) - shown:]}" if code else code


def was_noted(card_name: str, mark: str) -> bool:
	filters = {
		"reference_doctype": "Coupon Code",
		"reference_name": card_name,
		"comment_type": "Info",
		"content": ["like", f"%({mark})%"],
	}
	return bool(frappe.db.exists("Comment", filters))


def spend(card_name: str, amount: float, order: str, strict: bool = True) -> float | None:
	"""Take what `order` really paid off the card, once. Returns what was taken, None when nothing was.

	Strict, a balance that no longer covers it refuses the order. Not strict (a gateway took the money for the
	rest already), the card gives what it has and the shortfall goes to the Error Log.
	"""
	amount = flt(amount, 2)
	card = read_card(card_name, for_update=True)
	if not card or amount <= 0 or was_noted(card_name, order):
		return None
	balance = flt(card.get(BALANCE), 2)
	# Switched off since the cart was priced, by the merchant or while its own sale is being given back.
	if strict and cint(card.get(DISABLED)):
		frappe.throw(_(NO_LONGER_COVERS))
	if amount > balance:
		if strict:
			frappe.throw(_(NO_LONGER_COVERS))
		frappe.log_error(
			title="A gift card did not cover its order",
			message=f"card={card_name} order={order} asked={amount} balance={balance}",
		)
		amount = balance
	remaining = flt(balance - amount, 2)
	write_balance(card, remaining)
	text = _("Spent: {0}. Left on the card: {1}.").format(money(amount), money(remaining))
	note(card_name, order, text, kind="spent", document=order, change=-amount, left=remaining)
	return amount


def give_back(card_name: str, order: str, amount: float):
	"""A cancelled order gives the card what it took, once."""
	card = read_card(card_name, for_update=True)
	mark = f"back {order}"
	if not card or not was_noted(card_name, order) or was_noted(card_name, mark):
		return
	balance = flt(flt(card.get(BALANCE)) + flt(amount), 2)
	write_balance(card, balance)
	text = _("Given back: {0}. Left on the card: {1}.").format(money(amount), money(balance))
	note(card_name, mark, text, kind="given_back", document=order, change=flt(amount, 2), left=balance)


def money(amount: float) -> str:
	return fmt_money(flt(amount, 2), currency=frappe.db.get_default("currency"))


def write_balance(card: frappe._dict, remaining: float):
	# db.set_value: a save() of a Coupon Code leaves the balance as it was.
	values = {BALANCE: remaining, "used": 0 if remaining else 1}
	frappe.db.set_value("Coupon Code", card.name, values, update_modified=False)
	rule_follows_the_balance(card, remaining)


def rule_follows_the_balance(card: frappe._dict, remaining: float):
	"""A document naming a card takes its Pricing Rule's amount as its discount: the rule says the balance."""
	if not remaining:
		return
	if not card.get(TILL_FLAG):
		frappe.db.set_value(
			"Coupon Code", card.name, "pricing_rule", shared_rule(remaining), update_modified=False
		)
	elif card.pricing_rule:
		frappe.db.set_value("Pricing Rule", card.pricing_rule, "discount_amount", remaining)


def shared_rule(amount: float) -> str:
	"""The Pricing Rule of the shop cards worth `amount`: they share it."""
	filters = {
		"apply_on": "Transaction",
		"price_or_product_discount": "Price",
		"is_cumulative": 1,
		"valid_upto": "2999-12-31",
		"selling": 1,
		"buying": 0,
		"coupon_code_based": 1,
		"disable": 0,
		"margin_type": "Amount",
		"rate_or_discount": "Discount Amount",
		"discount_amount": amount,
	}
	if rule := frappe.db.exists("Pricing Rule", filters):
		return rule
	title = f"{_('Gift Card')} {amount:.2f}"
	return (
		frappe.get_doc({"doctype": "Pricing Rule", "title": title, **filters})
		.insert(ignore_permissions=True)
		.name
	)


def note(card_name: str, mark: str, text: str, **facts):
	"""What happened to the card, in words, and as `facts` for the merchant's register (register.py)."""
	frappe.get_doc(
		{
			"doctype": "Comment",
			"comment_type": "Info",
			"reference_doctype": "Coupon Code",
			"reference_name": card_name,
			"subject": json.dumps(facts, default=str) if facts else None,
			"content": f"{text} ({mark})",
		}
	).insert(ignore_permissions=True)
