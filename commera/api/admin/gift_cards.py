# //// Neoffice — added file: ours in place of upstream's of this name, whose gift card is off
# //// (gift_cards/settings.py).
# //// The merchant's gift cards: the register, one card, the import.
"""Who may read the shop's gift card settings reads the register, who may change them acts on a card. A code leaves
masked, but where the merchant asks for it: that is an action, written on the card (commera_loyalty/cards.py)."""

import frappe
from frappe import _
from frappe.utils import cint, cstr, flt, validate_email_address

from commera.api.admin.shops import read_json
from commera.commera_loyalty import account, card_import, card_settings, cards, emails, ledger, register
from commera.commera_loyalty.card_look import SETTINGS, draw_gift_card
from commera.commera_loyalty.points import get_cart_company
from commera.orders.access import get_order_email_origin
from commera.platform.request_keys import run_once_per_request_key
from commera.search.spellings import anywhere

CHOICES = 20


def check(ptype: str) -> None:
	frappe.has_permission(SETTINGS, ptype=ptype, throw=True)


# The register


@frappe.whitelist()
def get_gift_cards(
	tab: str = "all",
	search: str | None = None,
	start: int = 0,
	page_length: int = register.PAGE_LENGTH,
	sort_by: str = "date",
	sort_order: str = "desc",
	conditions: list | str | None = None,
) -> dict:
	check("read")
	return register.get_cards(tab, search, start, page_length, sort_by, sort_order, conditions)


@frappe.whitelist()
def get_gift_card(ref: str) -> dict:
	check("read")
	return show(ref)


def show(ref: str) -> dict:
	card = register.get_one(ref)
	if not card:
		frappe.throw(_("This gift card no longer exists."), frappe.DoesNotExistError)
	document = get_document(ref)
	return {
		**card,
		"email": emails.get_card_recipient(document),
		"drawing": draw_gift_card(card["value"], stamp=account.get_card_stamp(document.name)),
	}


def get_document(ref: str):
	return frappe.get_doc("Coupon Code", cards.get_card(ref).name)


# One card


@frappe.whitelist(methods=["POST"])
def give_gift_card(
	amount: float,
	reason: str,
	customer: str | None = None,
	valid_upto: str | None = None,
	email: str | None = None,
	request_key: str | None = None,
) -> dict:
	"""A card nobody pays for, sent at once to `email` where there is one. Without `valid_upto`, it ends as a card sold
	today does; "" is no end."""
	check("write")
	recipient = check_email(email) if email else None
	if customer and not frappe.db.exists("Customer", customer):
		frappe.throw(_("This customer no longer exists."))
	end = cards.KEPT_END if valid_upto is None else valid_upto

	def give() -> str:
		name = cards.give_card(amount, reason, customer=customer or None, valid_upto=end)
		if recipient:
			emails.send_card(name, recipient)
		return ledger.get_ref(name)

	asked = [flt(amount, 2), cstr(reason).strip(), customer, valid_upto, recipient]
	return show(run_once_per_request_key("give_gift_card", request_key, asked, give))


@frappe.whitelist(methods=["POST"])
def save_gift_card(ref: str, values: dict | str) -> dict:
	"""Until when a card is valid and whose it is. Its balance is never written by hand."""
	check("write")
	sent = read_json(values, dict)
	changes = {key: cstr(sent[key]).strip() or None for key in ("valid_upto", "customer") if key in sent}
	if not changes or set(sent) - set(changes):
		frappe.throw(_("Only the date and the customer of a card can be changed."))
	cards.correct_card(cards.get_card(ref, for_update=True), **changes)
	return show(ref)


@frappe.whitelist(methods=["POST"])
def set_gift_card_enabled(ref: str, enabled: int) -> dict:
	check("write")
	card = cards.get_card(ref, for_update=True)
	(cards.switch_on if cint(enabled) else cards.switch_off)(card)
	return show(ref)


@frappe.whitelist(methods=["POST"])
def read_gift_card_code(ref: str) -> dict:
	check("write")
	return {"code": cards.read_code(cards.get_card(ref))}


@frappe.whitelist(methods=["POST"])
def get_gift_card_sheet(ref: str) -> dict:
	"""The address of the sheet to print: it shows the whole code, so asking for it is written like reading it."""
	check("write")
	card = cards.get_card(ref)
	cards.read_code(card)
	return {
		"url": account.get_print_link(card.name, get_order_email_origin(account.get_card_stamp(card.name)))
	}


@frappe.whitelist(methods=["POST"])
def email_gift_card(ref: str, email: str | None = None) -> dict:
	check("write")
	ledger.check_usable(cards.get_card(ref))
	card = get_document(ref)
	recipient = check_email(email or emails.get_card_recipient(card))
	emails.send_card(card.name, recipient)
	return show(ref)


def check_email(email: str | None) -> str:
	recipient = validate_email_address(cstr(email).strip())
	if not recipient or "," in recipient:
		frappe.throw(_("Write the email address this card is sent to."))
	return recipient


@frappe.whitelist()
def find_card_customers(search_text: str | None = None) -> list[dict]:
	"""Whose a card can be: any customer of the ERP, since the till sells cards too."""
	check("read")
	rows = frappe.get_list(
		"Customer",
		filters={"disabled": 0},
		or_filters=anywhere("Customer", cstr(search_text).strip(), ("name", "customer_name", "email_id")),
		fields=["name", "customer_name", "email_id"],
		order_by="customer_name asc",
		page_length=CHOICES,
	)
	return [
		{"value": row.name, "label": row.customer_name or row.name, "description": row.email_id}
		for row in rows
	]


# The import


@frappe.whitelist(methods=["POST"])
def check_gift_card_file(file_url: str, columns: dict | str | None = None) -> dict:
	"""What the file holds, by the columns the merchant chose. Nothing is made: how the cards were sold is asked first."""
	check("write")
	return {
		**card_import.check_file(file_url, read_columns(columns)),
		"accounts": card_import.get_card_accounts(get_cart_company()),
		"default_end": cards.get_new_end(),
	}


@frappe.whitelist(methods=["POST"])
def import_gift_cards(
	file_url: str,
	sold: str,
	columns: dict | str | None = None,
	account: str | None = None,
	default_end: str | None = None,
	start: int = 0,
	request_key: str | None = None,
) -> dict:
	"""Asked again with the same key, for an answer the network lost, it says again what was made."""
	check("write")
	columns, start = read_columns(columns), cint(start)

	def make() -> dict:
		return card_import.import_file(
			file_url,
			sold,
			columns=columns,
			account=account,
			default_end=default_end,
			company=get_cart_company(),
			start=start,
		)

	asked = [file_url, sold, columns, account, default_end, start]
	return run_once_per_request_key("import_gift_cards", request_key, asked, make)


@frappe.whitelist(methods=["POST"])
def forget_gift_card_file(file_url: str) -> None:
	"""An import left before its end: its list of codes does not stay on the server."""
	check("write")
	card_import.forget_file(file_url)


def read_columns(columns: dict | str | None) -> dict | None:
	return read_json(columns, dict) if columns else None


# The settings


@frappe.whitelist()
def get_gift_card_settings() -> dict:
	check("read")
	return card_settings.get_settings()


@frappe.whitelist(methods=["POST"])
def save_gift_card_settings(values: dict | str) -> dict:
	check("write")
	return card_settings.save_settings(read_json(values, dict))


@frappe.whitelist(methods=["POST"])
def start_gift_card() -> dict:
	"""The product « Gift card », made by who may make products: without it the shop sells no card."""
	check("write")
	return card_settings.start_selling()


@frappe.whitelist()
def draw_gift_card_preview(
	amount: float = card_settings.SAMPLE,
	shop: str | None = None,
	model: str | None = None,
	colour: str | None = None,
	photo: str | None = None,
) -> dict:
	check("read")
	return card_settings.draw_preview(amount, shop, model, colour, photo)


@frappe.whitelist()
def draw_gift_card_models(
	shop: str | None = None, colour: str | None = None, photo: str | None = None
) -> dict:
	check("read")
	return card_settings.draw_models(shop, colour, photo)
