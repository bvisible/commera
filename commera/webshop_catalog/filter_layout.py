# //// Neoffice — added file (no upstream equivalent)
"""Where the product lists show their filters, as the merchant chose it in Commera Settings.
The standard theme and the Builder list both read it here: one setting, one set of facets."""

import re
import unicodedata

import frappe
from frappe import _

FIELD = "custom_filters_layout"
FILTERS_FIELD = "custom_shown_filters"
# What the merchant picks (the words of the Select) and the layout it stands for.
LAYOUT_OPTIONS = {
	"Filters on top": "top",
	"Filters on the side and on top": "side_and_top",
	"Filters on the side": "side",
	"Filters in a drawer": "drawer",
}
DEFAULT_OPTION = "Filters on top"
DEFAULT_LAYOUT = LAYOUT_OPTIONS[DEFAULT_OPTION]
# What each layout draws: the pills above the products, the side column, the drawer a button opens at every
# width, and the drawer a side column folds into on a phone (when no pills are left to filter with).
FLAGS = {
	"top": {"top": True, "side": False, "phone_drawer": False, "drawer": False},
	"side_and_top": {"top": True, "side": True, "phone_drawer": False, "drawer": False},
	"side": {"top": False, "side": True, "phone_drawer": True, "drawer": False},
	"drawer": {"top": False, "side": False, "phone_drawer": False, "drawer": True},
}
# The facets that are a list of boxes to tick, in the order the lists show them.
FACET_KEYS = ("sizes", "colors", "brands", "tags", "min_discount")


# Every filter of a list, in the order they come in when the merchant chose none. The sale box is no filter of its
# own then: it stays inside the price filter, as it always was. The merchant may list it on its own.
ALL_FILTERS = ("category", *FACET_KEYS, "in_stock", "condition", "price")
ON_SALE = "on_sale"
# What a merchant may write for a filter, in the languages of the shop; accents and case do not count.
FILTER_NAMES = {
	"category": "category", "categories": "category", "categorie": "category", "kategorie": "category",
	"kategorien": "category",
	"size": "sizes", "sizes": "sizes", "taille": "sizes", "tailles": "sizes", "grosse": "sizes",
	"grossen": "sizes", "taglia": "sizes", "taglie": "sizes",
	"colour": "colors", "colours": "colors", "color": "colors", "colors": "colors", "couleur": "colors",
	"couleurs": "colors", "farbe": "colors", "farben": "colors", "colore": "colors", "colori": "colors",
	"brand": "brands", "brands": "brands", "marque": "brands", "marques": "brands", "marke": "brands",
	"marken": "brands", "marca": "brands", "marche": "brands",
	"tag": "tags", "tags": "tags", "product tags": "tags", "etiquette": "tags", "etiquettes": "tags",
	"schlagwort": "tags", "schlagworter": "tags", "etichetta": "tags", "etichette": "tags",
	"in stock": "in_stock", "in_stock": "in_stock", "stock": "in_stock", "en stock": "in_stock",
	"auf lager": "in_stock", "disponibile": "in_stock", "disponibili": "in_stock",
	"second-hand": "condition", "second hand": "condition", "condition": "condition", "used": "condition",
	"occasion": "condition", "gebraucht": "condition", "usato": "condition",
	"price": "price", "prix": "price", "preis": "price", "prezzo": "price",
	"discount tranche": "min_discount", "discount tranches": "min_discount", "discount range": "min_discount",
	"discount level": "min_discount", "min discount": "min_discount", "min_discount": "min_discount",
	"remise": "min_discount", "remises": "min_discount", "tranche de remise": "min_discount",
	"tranches de remise": "min_discount", "rabais": "min_discount", "rabatt": "min_discount",
	"rabattstufe": "min_discount", "sconto": "min_discount", "sconti": "min_discount",
	"fascia di sconto": "min_discount", "fasce di sconto": "min_discount",
	"on sale": ON_SALE, "on_sale": ON_SALE, "sale": ON_SALE, "sales": ON_SALE, "discount": ON_SALE,
	"discounts": ON_SALE, "promo": ON_SALE, "promotion": ON_SALE, "promotions": ON_SALE,
	"en promotion": ON_SALE, "soldes": ON_SALE, "angebot": ON_SALE, "angebote": ON_SALE,
	"im angebot": ON_SALE, "aktion": ON_SALE, "aktionen": ON_SALE, "promozione": ON_SALE,
	"promozioni": ON_SALE, "in offerta": ON_SALE, "offerta": ON_SALE, "saldi": ON_SALE,
}  # fmt: skip


def normalize_filter_name(word: str) -> str:
	"""A word as a merchant may type it, lower case and without accents: "Grösse" and "grosse" are one."""
	plain = unicodedata.normalize("NFKD", word.strip().lower().replace("ß", "ss"))
	return "".join(char for char in plain if not unicodedata.combining(char))


def get_filters_layout() -> str:
	"""The layout of the shop's lists: `top` unless the merchant chose another one."""
	chosen = frappe.db.get_single_value("Commera Settings", FIELD, cache=True)
	return LAYOUT_OPTIONS.get(chosen, DEFAULT_LAYOUT)


def get_layout_flags(layout: str | None = None) -> dict[str, bool]:
	"""What a layout draws; the default layout's when the name is not one."""
	return dict(FLAGS.get(layout or get_filters_layout(), FLAGS[DEFAULT_LAYOUT]))


def get_facet_labels() -> dict[str, str]:
	"""The heading of each list of boxes, by facet key: the standard ones, then the ones the merchant named."""
	from commera.webshop_catalog import custom_facets

	return {
		"sizes": _("Size"),
		"colors": _("Colour"),
		"brands": _("Brand"),
		"tags": _("Product tags"),
		"min_discount": _("Discount"),
		**custom_facets.get_labels(),
	}


def get_facet_keys() -> list[str]:
	"""Every list of boxes a list may draw: the standard ones, then the fields and attributes the merchant listed."""
	from commera.webshop_catalog import custom_facets

	return [*FACET_KEYS, *custom_facets.get_keys()]


def get_facet_groups(facets: dict) -> list[dict]:
	"""The lists of boxes a list read offers, each with its key, its heading and its options (each value counted)."""
	labels = get_facet_labels()
	return [
		{"key": key, "label": labels[key], "options": facets[key]}
		for key in get_facet_keys()
		if facets.get(key)
	]


def get_filters_text() -> str:
	# Builder asks for the categories in its own after_migrate, which runs before ours lays this field: read without it,
	# the first migrate of a shop just switched on stopped there.
	if not frappe.get_meta("Commera Settings").has_field(FILTERS_FIELD):
		return ""
	return frappe.db.get_single_value("Commera Settings", FILTERS_FIELD, cache=True) or ""


def get_words() -> list[str]:
	"""The words of the merchant's list of filters, one per line (a comma or a semicolon parts them too)."""
	return [word for word in re.split(r"[\n,;]", get_filters_text()) if word.strip()]


def get_chosen_filters() -> list[str]:
	"""The filters the merchant wrote (one per line), in his order; none when he wrote none that is known. A word
	that is none of the standard ones may name a field of his products or an attribute (custom_facets.py)."""
	from commera.webshop_catalog import custom_facets

	chosen = []
	for word in get_words():
		key = FILTER_NAMES.get(normalize_filter_name(word)) or custom_facets.get_key(word)
		if key and key not in chosen:
			chosen.append(key)
	return chosen


def get_shown_filters() -> list[str]:
	"""The filters of the lists, in the order the merchant wrote them; all of them when none is known."""
	return get_chosen_filters() or list(ALL_FILTERS)


def get_filter_items(groups: list[dict]) -> list[dict]:
	"""What a list draws, in order: a key, and for a list of boxes its group; a list the products do not offer is
	left out. With none chosen the price filter keeps the sale box (`with_sale`); a chosen one has it if listed."""
	by_key = {group["key"]: group for group in groups}
	facet_keys = get_facet_keys()
	chosen = get_chosen_filters()
	items = []
	for key in chosen or ALL_FILTERS:
		if key == "price" and not chosen:
			items.append({"key": key, "with_sale": True})
		elif key not in facet_keys:
			items.append({"key": key})
		elif key in by_key:
			items.append({"key": key, "group": by_key[key]})
	return items


def get_shown_facet_keys() -> list[str]:
	"""The lists of boxes the merchant shows, in order: the Builder list has no other filter."""
	facet_keys = get_facet_keys()
	return [key for key in get_shown_filters() if key in facet_keys]
