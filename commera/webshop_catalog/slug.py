# //// Neoffice — added file (no upstream equivalent)
"""The address of a product page made from the product's name, as the webshop did, behind `commera_slug_from_name`."""

import frappe
from frappe.utils import cstr
from frappe.website.utils import cleanup_page_name

from commera.webshop_catalog.keys import is_on


def get_route(page) -> str | None:
	"""A route from the page's display name, numbered when another page holds it; None to keep upstream's."""
	if not is_on("slug_from_name"):
		return None
	base = cleanup_page_name(cstr(page.display_name)).replace("_", "-").strip("-")
	if not base:
		return None
	route, number = base, 1
	while frappe.db.exists("Style Attribute Variant", {"route": route, "name": ["!=", page.name]}):
		number += 1
		route = f"{base}-{number}"
	return route
