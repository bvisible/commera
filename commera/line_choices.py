# //// Neoffice — added file (no upstream equivalent). A cart line that takes a choice which sets its price.
"""A product whose line takes a choice that prices it: the duration of a course, the amount of a gift card.

The gift card keeps its own code (commera_loyalty). Another app offers a choice of its own through three
hooks, so that this app never imports it:

	commera_line_choices = ["app.module.function"]  # function(item_codes) -> choice | None, for a product page
	commera_line_checks = ["app.module.function"]  # function(item_code, attributes), throws on a line it refuses
	commera_line_prices = ["app.module.function"]  # function(quotation), prices the lines the app owns

A choice is {"key", "title", "options": [{"id", "label", "price"}], "start"}. The cart line carries the chosen
id in its attributes under `key`; the three functions read it there, and the quotation line keeps it in
`custom_line_attributes` like every other attribute, so a change of the choice is another checkout.
"""

import frappe


def get_line_choice_of(product) -> dict | None:
	"""The choice the page of this product offers, from the first app that offers one; None on any other."""
	if not product:
		return None
	item_codes = [variant["id"] for variant in product["variants"]]
	for path in frappe.get_hooks("commera_line_choices"):
		if choice := frappe.get_attr(path)(item_codes):
			return choice
	return None


def check_line_choices(item_code: str, attributes):
	"""A new cart line: each app throws on a choice it does not sell, or on a line that names none."""
	for path in frappe.get_hooks("commera_line_checks"):
		frappe.get_attr(path)(item_code, attributes)


def price_choice_lines(quotation):
	"""Called before the lines are priced, where the gift card is: a price already set is kept by ERPNext."""
	for path in frappe.get_hooks("commera_line_prices"):
		frappe.get_attr(path)(quotation)
