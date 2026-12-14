# //// Neoffice — added file (no upstream equivalent)
"""A merchant's ranking of pages, which puts a page ahead of the others in the default order of a list."""

import frappe

from commera.webshop_catalog.keys import is_on

FIELD = "custom_ranking"


def is_ready() -> bool:
	"""True when the part is on and its field is installed."""
	return is_on("ranking") and frappe.get_meta("Style Attribute Variant").has_field(FIELD)


def get_order_column(page):
	"""The ranking column of the page table when the part is ready, else None."""
	return getattr(page, FIELD) if is_ready() else None
