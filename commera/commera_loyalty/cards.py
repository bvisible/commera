# //// Neoffice — added file (no upstream equivalent). A gift card made, given, corrected or switched off.
"""Every card of the shop is made here: by a paid sale (sales.py), by the merchant who gives one, by an import
(card_import.py). Its balance is never written here: only an order, its cancellation or the till move it."""

import secrets
from collections import defaultdict

import frappe
from frappe import _
from frappe.utils.data import add_days, add_months, cint, cstr, flt, getdate, today

from commera.amount_limit import AMOUNT_LIMIT
from commera.commera_loyalty import ledger
from commera.commera_loyalty.orders import ORIGIN

VALUE = "custom_commera_value"
SOURCE = "custom_commera_source"
REASON = "custom_commera_reason"
DATE_BEFORE = "custom_commera_date_before"
GIVEN, IMPORTED = "Given", "Imported"
OFFERED = "Given for free"  # POS Next's word for a card no money came in for
# No 0/O nor 1/I: the code is read off a paper and typed.
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
KEPT_END = object()


def get_valid_months() -> int:
	return cint(frappe.db.get_single_value("Commera Gift Card Settings", "valid_months"))


def get_new_end() -> str | None:
	"""Until when a card made today is valid, None for ever. A card already made keeps its own date."""
	months = get_valid_months()
	return add_months(today(), months) if months > 0 else None


def new_code() -> str:
	for _attempt in range(20):
		code = "-".join("".join(secrets.choice(CODE_ALPHABET) for _ in range(4)) for _ in range(3))
		if not frappe.db.exists("Coupon Code", {"coupon_code": code}):
			return code
	frappe.throw(_("Please try again"))


def make_card(value: float, customer: str | None, *, code=None, valid_upto=KEPT_END, **values) -> str:
	value, code = flt(value, 2), code or new_code()
	end = get_new_end() if valid_upto is KEPT_END else valid_upto
	started = (
		min(getdate(today()), getdate(end)) if end else today()
	)  # a card brought over can be out of date
	card = frappe.get_doc(
		{
			"doctype": "Coupon Code",
			# The name shows in lists and links: it never carries the whole code.
			"coupon_name": f"{_('Gift Card')} {value:.2f} {ledger.masked(code)[1:]} {frappe.generate_hash(length=6)}",
			"coupon_type": "Gift Card",
			"coupon_code": code,
			"customer": customer,
			"pricing_rule": ledger.shared_rule(value),
			"maximum_use": int(
				bool(customer)
			),  # counted, the till saves the card, and ERPNext wants a customer
			"valid_from": started,
			"valid_upto": end,
			ledger.BALANCE: value,
			VALUE: value,
			**values,
		}
	)
	if card.meta.has_field("original_gift_card_amount"):  # POS Next reads it
		card.original_gift_card_amount = value
	# ERPNext wants a customer on a gift card; one given or brought over may be nobody's yet.
	card.flags.ignore_validate = not customer
	card.insert(ignore_permissions=True)
	return card.name


def give_card(amount, reason: str, *, customer: str | None = None, valid_upto=KEPT_END) -> str:
	"""A card nobody paid for. It is a discount of the order it pays, never a sale: no invoice, no money in.
	Its end is that of a card sold today unless another is given; "" is no end."""
	value, reason = flt(amount, 2), cstr(reason).strip()
	if not 0 < value < AMOUNT_LIMIT:
		frappe.throw(_("Write the amount of the card."))
	if not reason:
		frappe.throw(_("Say why this card is given: it stays written on the card."))
	end = valid_upto if valid_upto is KEPT_END else check_end(valid_upto)
	values = {SOURCE: GIVEN, REASON: reason}
	if frappe.get_meta("Coupon Code").has_field(ORIGIN):
		values[ORIGIN] = OFFERED
	name = make_card(value, customer, valid_upto=end, **values)
	text = _("Given: {0}. {1}").format(ledger.money(value), reason)
	ledger.note(name, "given", text, kind="given", change=value, left=value)
	return name


def check_end(day) -> str | None:
	if not day:
		return None
	if getdate(day) < getdate(today()):
		frappe.throw(_("The end date of a card is today or later. To stop a card, switch it off."))
	return cstr(getdate(day))


def get_card(ref: str, for_update: bool = False) -> frappe._dict:
	"""One card, by its address (ledger.get_ref)."""
	card = ledger.find_card(ref, for_update=for_update)
	if not card:
		frappe.throw(_("This gift card no longer exists."), frappe.DoesNotExistError)
	return card


def correct_card(card: frappe._dict, *, valid_upto=KEPT_END, customer=KEPT_END):
	"""The two things the merchant may change: until when it is valid, and whose it is."""
	if valid_upto is not KEPT_END and cstr(valid_upto or "") != cstr(card.valid_upto or ""):
		if cint(card.get(ledger.DISABLED)):
			frappe.throw(_("Switch the card on before you change its date."))
		end = check_end(valid_upto)
		write_end(card, end)
		before, after, endless = card.valid_upto, end, _("No end date", context="Gift card")
		ledger.note(
			card.name,
			"date",
			_("Valid until {0} (was: {1}).").format(after or endless, before or endless),
			kind="date",
			before=before,
			after=after,
		)
	if customer is not KEPT_END:
		held = frappe.db.get_value("Coupon Code", card.name, "customer")
		if (customer or None) != (held or None):
			if customer and not frappe.db.exists("Customer", customer):
				frappe.throw(_("This customer no longer exists."))
			owner = {"customer": customer or None}
			# A till's card is no « Gift Card » for ERPNext: with a number of uses, its second sale is refused.
			if card.coupon_type == "Gift Card":
				owner["maximum_use"] = int(bool(customer))
			frappe.db.set_value("Coupon Code", card.name, owner, update_modified=False)
			text = _("Customer: {0} (was: {1}).").format(customer or "—", held or "—")
			ledger.note(card.name, "customer", text, kind="customer", before=held, after=customer or None)


def write_end(card: frappe._dict, end, **values):
	values["valid_upto"] = end
	frappe.db.set_value("Coupon Code", card.name, values, update_modified=False)
	# A till's card has a Pricing Rule of its own, with the same date; the shop's cards share theirs.
	rule = card.get(ledger.TILL_FLAG) and card.pricing_rule
	if rule and frappe.db.count("Coupon Code", {"pricing_rule": rule}) == 1:
		frappe.db.set_value("Pricing Rule", rule, "valid_upto", end)


def switch_off(card: frappe._dict, order: str | None = None):
	"""The till and the old shop read a card's dates, not our switch: off, it ended yesterday, and keeps its date.
	`order`: the order that bought it, while its money goes back (sales.hold_cards)."""
	if cint(card.get(ledger.DISABLED)):
		return
	values = {ledger.DISABLED: 1, DATE_BEFORE: card.valid_upto}
	write_end(card, add_days(today(), -1), **values)
	if order:
		text = _("Switched off while the money of order {0} goes back.").format(order)
		return ledger.note(card.name, f"off {order}", text, kind="off", document=order)
	ledger.note(card.name, "off", _("Switched off."), kind="off")


def is_held_by(card: frappe._dict, order: str) -> bool:
	"""Off because the money of `order` goes back, not because the merchant said so."""
	if not cint(card.get(ledger.DISABLED)):
		return False
	filters = {"reference_doctype": "Coupon Code", "reference_name": card.name, "comment_type": "Info"}
	filters["content"] = ["like", "%(off%)"]
	notes = frappe.get_all("Comment", filters, pluck="content", order_by="creation desc")
	mine = f"(off {order})"
	return next((note.endswith(mine) for note in notes if note.endswith(("(off)", mine))), False)


def switch_on(card: frappe._dict):
	if not cint(card.get(ledger.DISABLED)):
		return
	before = frappe.db.get_value("Coupon Code", card.name, DATE_BEFORE, for_update=True)
	write_end(card, before, **{ledger.DISABLED: 0, DATE_BEFORE: None})
	ledger.note(card.name, "on", _("Switched on again."), kind="on")


def read_code(card: frappe._dict) -> str:
	"""The whole code, for who asks for it: a card is money, so the card says who read it."""
	ledger.note(card.name, "read", _("The whole code was shown."), kind="read")
	return card.coupon_code


def find_customers(emails: set[str]) -> dict[str, str]:
	"""{address: whose shop account has it, else the only customer it is written on}. The addresses are in small letters."""
	if not emails:
		return {}
	named = defaultdict(list)
	for row in frappe.get_all("Customer", {"email_id": ["in", list(emails)]}, ["name", "email_id"]):
		named[row.email_id.strip().lower()].append(row.name)
	accounts = frappe.get_all(
		"Portal User", {"user": ["in", list(emails)], "parenttype": "Customer"}, ["user", "parent"]
	)
	alone = {email: names[0] for email, names in named.items() if len(names) == 1}
	return alone | {row.user.lower(): row.parent for row in accounts}
