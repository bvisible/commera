# //// Neoffice — added file (no upstream equivalent): what the online shop owns, read by neoffice_theme's
# //// `neoffice_trade_footprint` hook so that a site without `commera_active` shows none of it (14.12.2026).
"""What the online shop owns, for neoffice_theme's trade_footprint.py. Hidden, never deleted. Plain data."""

import frappe

SHARED_WITH_WEBSHOP = "Commera Catalogue"


def _own_fields():
	"""[[doctype, fieldname], …] from the lists create_customizations installs (customizations.py), every part.

	Never three parts picked by hand: gift cards, terms of sale and offline payments were left out of it.
	"""
	from commera.customizations import MODULES

	pairs = []
	for module in MODULES:
		for doctypes, fields in module.CUSTOM_FIELDS.items():
			for doctype in (doctypes,) if isinstance(doctypes, str) else doctypes:
				pairs += [[doctype, field["fieldname"]] for field in fields]
	return pairs


def _own_modules():
	"""Every module of the app. The types of the Website Item are the webshop's too, as long as it is installed: a site it
	serves while Commera sleeps goes on seeing its products and its settings."""
	modules = frappe.get_module_list("commera")
	if "webshop" in frappe.get_installed_apps():
		modules.remove(SHARED_WITH_WEBSHOP)
	return modules


def footprint():
	from commera.plugin_events import PLUGINS_USER
	from commera.roles import COMMERA_ADMIN, COMMERA_USER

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
