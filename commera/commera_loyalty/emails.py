# //// Neoffice — added file (no upstream equivalent). What the shop writes about a gift card.
"""The buyer of a card gets its code, the holder of one that paid learns what is left: two of the shop's e-mails
(commera/emails/notifications.py), sent once the payment or the order is committed."""

import frappe
from frappe import _
from frappe.translate import print_language
from frappe.utils.data import add_months, add_to_date, flt, now_datetime, today

from commera import shop
from commera.commera_loyalty import ledger
from commera.commera_loyalty.card_look import get_look, say_amount
from commera.commera_loyalty.points import say_money
from commera.orders.access import get_order_email_origin, get_order_link, set_order_access_key
from commera.sdk.format import date

CARD_EMAIL = "gift_card"
BALANCE_EMAIL = "gift_card_balance"
PICTURE = "gift-card.png"
SAMPLE_CODE = "KDNR-7WQ4-HT2M"
DAYS_LOOKED_AFTER = 7


def queue_card_codes(invoice: str, cards: list[str]):
	"""A job for each card: a hundred of them in one took four of the five minutes a job may last."""
	for card in cards:
		frappe.enqueue(
			send_card_codes, queue="short", enqueue_after_commit=True, invoice=invoice, cards=[card]
		)


def send_codes_left():
	"""Hourly. The code a buyer paid for depended on one job: a card whose code never left is sent."""
	from commera.commera_loyalty.sales import SOLD_INVOICE, VOIDED_BY

	if not frappe.get_meta("Coupon Code").has_field(SOLD_INVOICE):
		return
	now = now_datetime()
	window = [add_to_date(now, days=-DAYS_LOOKED_AFTER), add_to_date(now, hours=-1)]
	sold = {SOLD_INVOICE: ("is", "set"), VOIDED_BY: ("is", "not set"), "creation": ("between", window)}
	for card in frappe.get_all("Coupon Code", sold, ["name", SOLD_INVOICE], order_by="creation asc"):
		if not was_sent(card.name):
			queue_card_codes(card[SOLD_INVOICE], [card.name])


def was_sent(card: str) -> bool:
	return bool(frappe.db.exists("Comment", get_sent_notes(card)))


def get_sent_notes(card: str) -> dict:
	"""What `send_card` writes on it."""
	return {
		"reference_doctype": "Coupon Code",
		"reference_name": card,
		"content": ("like", "%(emailed)%"),
	}


def queue_balance(card: str, order: str, spent: float, left: float):
	frappe.enqueue(
		send_balance, queue="short", enqueue_after_commit=True, card=card, order=order, spent=spent, left=left
	)


def get_recipient(email: str | None, customer: str | None) -> str | None:
	"""The address the sale was made with, else the customer's shop account."""
	recipient = email or frappe.db.get_value(
		"Portal User", {"parent": customer, "parenttype": "Customer"}, "user"
	)
	return recipient if recipient and frappe.utils.validate_email_address(recipient) else None


def get_language(recipient: str) -> str:
	return frappe.db.get_value("User", recipient, "language") or frappe.db.get_default("lang") or "en"


def send_card_codes(invoice: str, cards: list[str]):
	"""The codes a paid sale created, to its buyer: one e-mail for each card, which he can send on as it is.
	A Notification named in the settings writes them instead."""
	sale = frappe.get_doc("Sales Invoice", invoice)
	recipient = get_recipient(sale.contact_email, sale.customer)
	if not recipient:
		return
	for name in cards:
		if not was_sent(name):  # by the hourly run, when this job waited long
			send_card(name, recipient, reference=sale)


def send_card(name: str, recipient: str, *, reference=None):
	"""One card to one address. The card says where its code went, so that nobody has to read it to know."""
	from commera.commera_loyalty.account import get_card_stamp
	from commera.emails.notifications import deliver_customer_email

	card = frappe.get_doc("Coupon Code", name)
	reference = reference or card
	if template := get_template():
		send_as_written(recipient, template, card, reference)
	else:
		language = get_language(recipient)
		with print_language(language):
			args = get_card_args(card, get_card_stamp(card.name), reference.get("company"))
		deliver_customer_email(CARD_EMAIL, [recipient], args, reference=reference, language=language)
	text = _("The code was sent to {0}.").format(recipient)
	ledger.note(card.name, "emailed", text, kind="emailed", to=recipient)


def get_card_recipient(card) -> str | None:
	"""Who this card was sent to last, else the buyer it was sold to, else its customer."""
	from commera.commera_loyalty.sales import SOLD_INVOICE

	order = "creation desc, name desc"
	last = frappe.get_all("Comment", get_sent_notes(card.name), pluck="subject", order_by=order, limit=1)
	if last and (sent_to := frappe.parse_json(last[0] or "{}").get("to")):
		return sent_to
	invoice = card.get(SOLD_INVOICE)
	buyer = invoice and frappe.db.get_value("Sales Invoice", invoice, "contact_email")
	return get_recipient(buyer, card.customer)


def get_card_args(card, stamp: str | None, company: str | None) -> dict:
	from commera.commera_loyalty.account import describe_card, get_print_link, get_worth

	shown = describe_card(card, stamp=stamp)
	return {
		**get_shop_args(company, stamp),
		"code": card.coupon_code,
		"worth": shown["worth"],
		"valid_upto": shown["valid_upto"],
		"print_url": get_print_link(card.name, get_order_email_origin(stamp)),
		"pictures": {PICTURE: draw_picture(get_worth(card), stamp)},
	}


def get_shop_args(company: str | None = None, stamp: str | None = None) -> dict:
	from commera.commera_loyalty.card_page import is_taken_at_till
	from commera.emails.notifications import get_brand_context

	origin = get_order_email_origin(stamp)
	return {
		"brand": get_brand_context(company, origin=origin),
		"store_name": get_look(stamp)["name"],
		"shop_url": origin,
		"at_till": is_taken_at_till(),
	}


def draw_picture(amount: float, stamp: str | None = None) -> bytes | None:
	"""The card as an image. An e-mail that cannot have it still goes: the code is what the buyer paid for."""
	from commera.commera_loyalty.card_image import get_card_png

	try:
		return get_card_png(amount, stamp=stamp)
	except Exception:
		frappe.log_error(
			title="Gift card: the picture of the email cannot be drawn", message=frappe.get_traceback()
		)
		return None


def send_balance(card: str, order: str, spent: float, left: float):
	"""What a card paid of a shop order and what it holds now. Never the whole code."""
	from commera.emails.notifications import send_customer_email

	held = frappe.db.get_value("Coupon Code", card, ["coupon_code", "valid_upto"], as_dict=True)
	if not held or not frappe.db.exists("Sales Order", order):
		return
	sale = frappe.get_doc("Sales Order", order)
	recipient = get_recipient(sale.contact_email, sale.customer)
	if not recipient:
		return
	language = get_language(recipient)
	with print_language(language):
		args = get_balance_args(held, sale, flt(spent), flt(left, 2))
	send_customer_email(BALANCE_EMAIL, [recipient], args, reference=sale, language=language)


def get_balance_args(held, order, spent: float, left: float) -> dict:
	set_order_access_key(order)
	return {
		**get_shop_args(order.company, order.get(shop.STAMP_FIELD)),
		"code": ledger.masked(held.coupon_code),
		"order_number": order.name,
		"order_url": get_order_link(order),
		"paid": say_money(spent),
		"left": say_money(left),
		"used_up": left <= 0,
		"valid_upto": date(held.valid_upto) if held.valid_upto and left > 0 else None,
	}


def get_template() -> frappe._dict | None:
	name = frappe.db.get_single_value("Commera Gift Card Settings", "notification")
	return frappe.db.get_value("Notification", name, ["subject", "message"], as_dict=True) if name else None


def send_as_written(recipient: str, template: frappe._dict, card, reference):
	from commera.commera_loyalty.account import get_card_stamp
	from commera.emails.notifications import send_in_shop_frame

	context = {"doc": card}
	send_in_shop_frame(
		recipient,
		frappe.render_template(template.subject, context),
		frappe.render_template(template.message, context),
		brand=get_shop_args(reference.get("company"), get_card_stamp(card.name))["brand"],
		reference_doctype=reference.doctype,
		reference_name=reference.name,
	)


# What the merchant sees of these e-mails before a card is sold (api/admin/customer_emails.py)


def get_sample_card_args() -> dict:
	args = get_shop_args()
	return {
		**args,
		"code": SAMPLE_CODE,
		"worth": say_amount(50),
		"valid_upto": get_sample_end(),
		"print_url": args["shop_url"],
		"pictures": {PICTURE: draw_picture(50)},
	}


def get_sample_balance_args() -> dict:
	args = get_shop_args()
	return {
		**args,
		"code": ledger.masked(SAMPLE_CODE),
		"order_number": "SAL-ORD-0001",
		"order_url": args["shop_url"],
		"paid": say_money(30),
		"left": say_money(20),
		"used_up": False,
		"valid_upto": get_sample_end(),
	}


def get_sample_end() -> str | None:
	from commera.commera_loyalty.card_page import get_valid_months

	months = get_valid_months()
	return date(add_months(today(), months)) if months > 0 else None
