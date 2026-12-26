# //// Neoffice — added file (no upstream equivalent)
"""The address of a product page made from the product's name, as the webshop did."""

import frappe
from frappe.utils import cstr
from frappe.website.utils import cleanup_page_name

PRODUCT_PREFIX = "products/"
MAX_LENGTH = 140


def get_route(page) -> str | None:
	"""A route from the page's display name, numbered when another page holds it; None to keep upstream's."""
	base = cleanup_page_name(cstr(page.display_name)).replace("_", "-").strip("-")
	if not base:
		return None
	route, number = base, 1
	while frappe.db.exists("Style Attribute Variant", {"route": route, "name": ["!=", page.name]}):
		number += 1
		route = f"{base}-{number}"
	return route


def get_address(website_item) -> str:
	"""The address a Website Item gives its page: its route without `products/`."""
	return cstr(website_item.get("route")).strip("/").removeprefix(PRODUCT_PREFIX)


def is_free(route: str, page: str = "") -> bool:
	"""Whether `page`, or a page to come, may answer at this route."""
	if not route or len(route) > MAX_LENGTH:
		return False
	return not frappe.db.exists("Style Attribute Variant", {"route": route, "name": ["!=", page]})
