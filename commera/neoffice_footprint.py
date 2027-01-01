# //// Neoffice — added file (no upstream equivalent): what the online shop owns, read by neoffice_theme's
# //// `neoffice_trade_footprint` hook so that a site without `commera_active` shows none of it (14.12.2026).
"""What the online shop owns, for neoffice_theme's trade_footprint.py. Hidden, never deleted. Plain data."""

import frappe

CATALOGUE = "Commera Catalogue"


def _own_fields():
	"""[[doctype, fieldname], …] from the lists create_customizations installs (customizations.py), every part.

	Never three parts picked by hand: gift cards, terms of sale and offline payments were left out of it.
	"""
	from commera.setup.customizations import MODULES

	pairs = []
	for module in MODULES:
		for doctypes, fields in module.CUSTOM_FIELDS.items():
			for doctype in (doctypes,) if isinstance(doctypes, str) else doctypes:
				pairs += [[doctype, field["fieldname"]] for field in fields]
	return pairs


def _own_modules():
	"""Every module of the app but the catalogue's. A site without a shop reads those types too: a booking takes its ways of
	paying from Webshop Settings. They came with the webshop, and stay on the desk when it leaves a site where Commera sleeps."""
	return [module for module in frappe.get_module_list("commera") if module != CATALOGUE]


def footprint():
	from commera.platform.roles import COMMERA_ADMIN, COMMERA_USER
	from commera.plugins.user import PLUGINS_USER

	return [
		{
			"name": "commera",
			"owns": {
				# The doctypes, reports, analytics page, print formats and dashboard: all in the modules of the app,
				# read from modules.txt so that a module added later is declared by itself
				"modules": _own_modules(),
				"apps": ["commera"],
				# The fields the shop put on the base's forms (Item, Item Group…), by their prefix or their link to a
				# doctype of the shop
				"custom_field_prefixes": ["commera_"],
				"custom_fields": _own_fields(),
				"roles": [COMMERA_ADMIN, COMMERA_USER],
				# the account the shop's plugins act through
				"users": [PLUGINS_USER],
			},
		}
	]
