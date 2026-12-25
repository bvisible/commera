# //// Neoffice — added file (no upstream equivalent): the products the newsletter studio offers, once the shop is Commera.
"""The theme's Email Studio asks for products through the `newsletter_product_rows` hook; the webshop's table is
the answer only where no shop declares this one."""

import frappe
from frappe.utils import get_url

from commera.localization.formatter import email_money
from commera.sdk import catalog, format


def get_rows(names: list[str] | None = None, txt: str = "", limit: int = 20) -> list[dict]:
	"""The published products the studio can pick or insert: `names` are values it was given earlier, `txt` a search."""
	if names:
		cards = catalog.get_product_cards_for(list(names), limit=len(names))
	else:
		cards = catalog.list_products(query=txt or None, page_size=limit, include_facets=False)["products"]
	return [get_row(card) for card in cards]


def get_row(card: dict) -> dict:
	price = card["price"]
	price_fmt = email_money(price, card["currency"]) if price is not None else ""
	image = card["image"] or ""
	return {
		"value": card["id"],
		"label": card["title"],
		"description": price_fmt,
		"item_code": card["id"],
		"price_fmt": price_fmt,
		"url": get_url(format.product_url(card["handle"])),
		"image": get_url(image) if image.startswith("/") else image,
	}
