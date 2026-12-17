# //// Neoffice — added file (no upstream equivalent)
"""Where the product lists show their filters, as the merchant chose it in Commera Settings.
The standard theme and the Builder list both read it here: one setting, one set of facets."""

import frappe
from frappe import _

FIELD = "custom_filters_layout"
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
FACET_KEYS = ("sizes", "colors", "brands", "tags")


def get_filters_layout() -> str:
	"""The layout of the shop's lists: `top` unless the merchant chose another one."""
	chosen = frappe.db.get_single_value("Commera Settings", FIELD, cache=True)
	return LAYOUT_OPTIONS.get(chosen, DEFAULT_LAYOUT)


def get_layout_flags(layout: str | None = None) -> dict[str, bool]:
	"""What a layout draws; the default layout's when the name is not one."""
	return dict(FLAGS.get(layout or get_filters_layout(), FLAGS[DEFAULT_LAYOUT]))


def get_facet_labels() -> dict[str, str]:
	"""The heading of each list of boxes, by facet key."""
	return {"sizes": _("Size"), "colors": _("Colour"), "brands": _("Brand"), "tags": _("Product tags")}


def get_facet_groups(facets: dict) -> list[dict]:
	"""The lists of boxes a list read offers, each with its key, its heading and its options (each value counted)."""
	labels = get_facet_labels()
	return [
		{"key": key, "label": labels[key], "options": facets[key]} for key in FACET_KEYS if facets.get(key)
	]
