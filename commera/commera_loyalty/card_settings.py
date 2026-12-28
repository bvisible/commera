# //// Neoffice — added file (no upstream equivalent). The shop's gift card as the merchant sets it.
"""What it is sold for and what it looks like. A card already sold keeps its value and its date: these settings are read
once, when a card is made."""

import erpnext
import frappe
from frappe import _
from frappe.model.naming import append_number_if_name_exists
from frappe.utils.data import cint, cstr, flt

from commera.catalog.collections import read_default_category
from commera.catalog.products import save_product
from commera.commera_loyalty import card_art, ledger
from commera.commera_loyalty.card_look import (
	SETTINGS,
	as_hex,
	get_look,
	get_site_look,
	read_photo,
	say_amount,
)
from commera.commera_loyalty.card_price import list_at_zero
from commera.commera_loyalty.cards import get_new_end, get_valid_months
from commera.commera_loyalty.points import get_cart_company
from commera.commera_loyalty.register import Register

SAMPLE = 50
FIRST_AMOUNTS = [25.0, 50.0, 100.0, 150.0]
FIELDS = {
	"item": "gift_card_item",
	"allow_custom": "allow_custom_amount",
	"min": "min_amount",
	"max": "max_amount",
	"valid_months": "valid_months",
	"model": "card_model",
	"colour": "card_colour",
	"photo": "card_photo",
}
NUMBERS = {"min": flt, "max": flt, "allow_custom": cint, "valid_months": cint}


def get_settings() -> dict:
	settings = frappe.get_cached_doc(SETTINGS)
	smallest, largest = settings.get_limits()
	return {
		"item": settings.gift_card_item or None,
		"currency": erpnext.get_company_currency(get_cart_company()),
		"amounts": sorted(set(settings.get_amounts())),
		"allow_custom": bool(cint(settings.allow_custom_amount)),
		"min": smallest,
		"max": largest,
		"valid_months": get_valid_months(),
		"new_end": get_new_end(),
		"model": settings.card_model or card_art.RIBBON,
		"models": list(card_art.MODELS),
		"colour": as_hex(settings.card_colour),
		"photo": settings.card_photo or None,
		"own_email": settings.notification or None,
		"cards": Register().count_tabs()["all"] if ledger.has_cards() else 0,
	}


def save_settings(values: dict) -> dict:
	settings = frappe.get_doc(SETTINGS)
	if "amounts" in values:
		settings.amounts = ", ".join(map(write_amount, read_amounts(values["amounts"])))
	for key in FIELDS.keys() & values.keys():
		settings.set(FIELDS[key], NUMBERS.get(key, lambda value: cstr(value).strip() or None)(values[key]))
	check_photo(settings.card_photo)
	if cint(settings.valid_months) < 0:
		frappe.throw(_("Write for how many months a card is valid, or leave it empty for no end date."))
	settings.save()
	return get_settings()


def start_selling() -> dict:
	"""Makes the product the shop sells its card with. It is not published: the merchant reads its page first."""
	if get_item_for_update():
		frappe.throw(_("Your shop already has its gift card."))
	amounts, title = frappe.get_doc(SETTINGS).get_amounts() or FIRST_AMOUNTS, _("Gift card")
	code = append_number_if_name_exists("Item", title)
	# A shop that sells nothing yet has no category to file it in: it gets one, which the merchant may rename.
	category = read_default_category() or _("Gift cards")
	made = save_product(
		title,
		category,
		new_category=category,
		item_code=code,
		is_stock_item=0,
		allow_background=False,
	)
	list_at_zero(made["name"])
	return save_settings({"item": made["name"], "amounts": amounts, "allow_custom": 1})


def get_item_for_update() -> str | None:
	"""Read under a lock: two people who start at the same moment make one product, not two."""
	single = frappe.qb.DocType("Singles")
	chosen = (single.doctype == SETTINGS) & (single.field == "gift_card_item")
	found = frappe.qb.from_(single).select(single.value).where(chosen).for_update().run(pluck=True)
	return found[0] if found else None


def write_amount(amount: float) -> str:
	return f"{amount:.2f}".removesuffix(".00")


def read_amounts(amounts) -> list[float]:
	if not isinstance(amounts, list):
		frappe.throw(_("What was sent cannot be read."))
	return sorted({flt(amount, 2) for amount in amounts})


def draw_preview(
	amount: float = SAMPLE, shop: str | None = None, model=None, colour=None, photo=None
) -> dict:
	"""The card of a shop with choices that are not saved yet. `colour` is "" for that of the shop itself."""
	look, amount = get_chosen_look(shop, model, colour, photo), flt(amount, 2)
	return {
		"drawing": draw(look, amount),
		"model": look["model"],
		"colour": look["colour"],
		"why": say_ground(look),
	}


def draw_models(shop: str | None = None, colour=None, photo=None) -> dict:
	"""Each drawing the merchant can choose, small. None for his photo while he has given none."""
	looks = {model: get_chosen_look(shop, model, colour, photo) for model in card_art.MODELS}
	return {
		model: draw(look, SAMPLE, small=True) if look["model"] == model else None
		for model, look in looks.items()
	}


def draw(look: dict, amount: float, **options) -> str:
	uid = f"gift{frappe.generate_hash(length=8)}"
	return card_art.draw_card(look, amount, say_amount(amount), _("Gift card"), uid=uid, **options)


def get_chosen_look(shop: str | None, model, colour, photo) -> dict:
	look = get_look(shop or None, model or None)
	if colour is not None:
		own = as_hex(get_site_look(shop or None)["colour"])
		look = {**look, "colour": as_hex(colour) or own or card_art.INK}
	if model == card_art.PHOTO and photo:
		check_photo(photo)
	if model == card_art.PHOTO and photo and (picture := read_photo(photo)):
		look = {**look, "model": model, "photo": picture}
	return look


def check_photo(photo: str | None):
	"""A card is seen by everybody: a private file goes on it only by who may open it, or it is on the card already."""
	kept = frappe.get_cached_doc(SETTINGS).card_photo
	if photo and photo != kept and photo.startswith("/private/"):
		frappe.get_doc("File", {"file_url": photo}).check_permission("read")


def say_ground(look: dict) -> str:
	"""Why the card has the ground it has, for a merchant who expected his colour there."""
	palette = card_art.get_palette(look["colour"], look.get("marks") or [])
	if not look.get("logo"):
		return _("Your shop has no logo: the card writes its name.")
	if look["logo"]["plate"]:
		return _("Your logo has a background of its own: it stays as it is, on a plate.")
	if palette["ink"] == card_art.WHITE:
		return _("The card takes your colour: your logo reads on it.")
	return _("Your logo is dark: the card takes a light ground, for it to read.")
