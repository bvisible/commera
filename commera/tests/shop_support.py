# //// Neoffice — added file (no upstream equivalent)
"""The request of one shop among several, as the Neoffice theme answers it from the domain (shop.py)."""

import frappe

TRADE_SHOP = "ZZ Trade Shop"


def use_shop(test, name: str = TRADE_SHOP, **fields) -> None:
	"""Make the request of `test` the one of the shop `name` until the test ends."""
	for attribute in ("website_profile", "website_profile_doc"):
		test.addCleanup(setattr, frappe.local, attribute, getattr(frappe.local, attribute, None))
	frappe.local.website_profile = name
	frappe.local.website_profile_doc = frappe._dict(name=name, **fields)


def leave_shop(test) -> None:
	"""The request of an ERP with no Website Profile at all."""
	for attribute in ("website_profile", "website_profile_doc"):
		test.addCleanup(setattr, frappe.local, attribute, getattr(frappe.local, attribute, None))
		setattr(frappe.local, attribute, None)
