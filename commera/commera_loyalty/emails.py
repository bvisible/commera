# //// Neoffice — added file (no upstream equivalent). What the shop writes about a gift card.
"""The buyer of a card gets its code; the holder of a card that paid an order learns what is left.

Both are queued for after the commit: the payment or the order can still fail, and no mail may tell what did
not happen.
"""

import frappe
from frappe import _
from frappe.utils.data import flt, fmt_money, format_date

from commera.commera_loyalty import ledger


def queue_card_codes(invoice: str, cards: list[str]):
	frappe.enqueue(send_card_codes, queue="short", enqueue_after_commit=True, invoice=invoice, cards=cards)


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
	"""The codes a paid sale created, to its buyer. A Notification named in the settings writes them instead."""
	sale = frappe.db.get_value(
		"Sales Invoice", invoice, ["customer", "contact_email", "company"], as_dict=True
	)
	recipient = sale and get_recipient(sale.contact_email, sale.customer)
	if not recipient:
		return
	sold = [frappe.get_doc("Coupon Code", name) for name in cards]
	template = get_template()
	if template:
		for card in sold:
			context = {"doc": card}
			send(
				recipient,
				frappe.render_template(template.subject, context),
				frappe.render_template(template.message, context),
				invoice,
			)
		return
	lang = get_language(recipient)
	currency = frappe.get_cached_value("Company", sale.company, "default_currency")
	paragraphs = [_("Thank you for your purchase. Here is your gift card.", lang=lang)]
	for card in sold:
		worth = money(card.get(ledger.BALANCE), currency)
		line = _("Code {0}, worth {1}", lang=lang).format(f"<strong>{card.coupon_code}</strong>", worth)
		if card.valid_upto:
			line += ". " + _("Valid until: {0}", lang=lang).format(format_date(card.valid_upto))
		paragraphs.append(line)
	paragraphs.append(
		_("Enter the code at checkout. It pays your orders until the balance is used up.", lang=lang)
	)
	send(recipient, _("Your gift card", lang=lang), wrap(paragraphs), invoice)


def send_balance(card: str, order: str, spent: float, left: float):
	"""What a card paid of a shop order and what it holds now. Never the whole code."""
	row = frappe.db.get_value("Sales Order", order, ["customer", "contact_email", "currency"], as_dict=True)
	recipient = row and get_recipient(row.contact_email, row.customer)
	held = frappe.db.get_value("Coupon Code", card, ["coupon_code", "valid_upto"], as_dict=True)
	if not recipient or not held:
		return
	lang = get_language(recipient)
	paid = _("Your gift card {0} paid {1} of your order {2}.", lang=lang).format(
		ledger.masked(held.coupon_code), money(spent, row.currency), order
	)
	remaining = money(left, row.currency)
	paragraphs = [paid, "<strong>" + _("Left on the card: {0}", lang=lang).format(remaining) + "</strong>"]
	if flt(left, 2) > 0:
		if held.valid_upto:
			paragraphs.append(_("Valid until: {0}", lang=lang).format(format_date(held.valid_upto)))
		paragraphs.append(
			_("Keep the code of the card: it pays your next orders until the balance is used up.", lang=lang)
		)
	else:
		paragraphs.append(_("The card is now used up.", lang=lang))
	subject = _("Your gift card: {0} left", lang=lang).format(remaining)
	send(recipient, subject, wrap(paragraphs), order, "Sales Order")


def get_template() -> frappe._dict | None:
	name = frappe.db.get_single_value("Commera Gift Card Settings", "notification")
	return frappe.db.get_value("Notification", name, ["subject", "message"], as_dict=True) if name else None


def money(amount: float, currency: str) -> str:
	return fmt_money(flt(amount, 2), currency=currency)


def wrap(paragraphs: list[str]) -> str:
	return "".join(f"<p>{text}</p>" for text in paragraphs)


def send(recipient: str, subject: str, message: str, name: str, doctype: str = "Sales Invoice"):
	frappe.sendmail(
		recipients=[recipient],
		subject=subject,
		message=message,
		reference_doctype=doctype,
		reference_name=name,
	)
