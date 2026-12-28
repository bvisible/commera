# //// Neoffice — added file (no upstream equivalent)
"""The request of one shop among several, as the Neoffice theme answers it from the domain (shop.py), and the public files
a screen looks for before it shows them."""

import os
from unittest.mock import patch

import frappe
from frappe.website import path_resolver

TRADE_SHOP = "ZZ Trade Shop"


def use_shop(test, name: str = TRADE_SHOP, **fields) -> None:
	"""Make the request of `test` the one of the shop `name` until the test ends."""
	for attribute in ("website_profile", "website_profile_doc"):
		test.addCleanup(setattr, frappe.local, attribute, getattr(frappe.local, attribute, None))
	frappe.local.website_profile = name
	frappe.local.website_profile_doc = frappe._dict(name=name, **fields)
	leave_maintenance_to_commera(test)


def leave_maintenance_to_commera(test) -> None:
	"""Our fork of Frappe 15 closes a shop in maintenance itself, before Commera, with a page the theme holds. No site
	runs one without the other but the CI, where the page is missing (500): Commera's own guard answers there, as on
	Frappe 16."""
	if "neoffice_theme" in frappe.get_installed_apps() or not hasattr(
		path_resolver, "website_route_stays_open"
	):
		return
	guard = patch.object(path_resolver, "website_route_stays_open", return_value=True)
	guard.start()
	test.addCleanup(guard.stop)


def leave_shop(test) -> None:
	"""The request of an ERP with no Website Profile at all."""
	for attribute in ("website_profile", "website_profile_doc"):
		test.addCleanup(setattr, frappe.local, attribute, getattr(frappe.local, attribute, None))
		setattr(frappe.local, attribute, None)


def open_on_the_shop(test) -> None:
	"""A website that named no home of its own, whatever the site the tests run on named: "/" is the shop's."""
	test.enterContext(patch("commera.site_home.find", return_value=None))


def put_public_files(test, *addresses: str | None) -> None:
	"""A file behind each `/files/…` address until the test ends; one the site has already is left as it is."""
	for address in filter(None, addresses):
		path = frappe.get_site_path("public", address.lstrip("/"))
		if not os.path.exists(path):
			with open(path, "wb") as file:
				file.write(b"RIFF")
			test.addCleanup(os.remove, path)
