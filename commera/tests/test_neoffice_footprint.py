# //// Neoffice — added file (no upstream equivalent): what the shop declares it leaves on the base.
"""What the shop declares it owns (`neoffice_footprint`), read by the desk when `commera_active` is off.

Written out by hand on purpose: derived from the install lists, a part the declaration forgot would pass.
"""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera import neoffice_footprint

# What the shop put on the forms of the base, field by field (not on its own doctypes)
FIELDS_ON_THE_BASE = {
	"Coupon Code": [
		"custom_commera_invoice",
		"custom_commera_invoice_row",
		"custom_commera_value",
		"custom_commera_voided_by",
	],
	"Quotation": [
		"custom_gift_card",
		"custom_gift_card_amount",
		"custom_gift_card_discount",
		"custom_loyalty_points",
		"custom_loyalty_amount",
		"custom_offline_method",
		"custom_terms_accepted_on",
	],
	"Sales Order": [
		"custom_gift_card",
		"custom_gift_card_amount",
		"custom_gift_card_discount",
		"custom_gift_card_journal",
		"custom_loyalty_points",
		"custom_loyalty_amount",
		"custom_terms_accepted_on",
	],
	"Payment Entry": ["commera_sales_order", "commera_freed_amount"],
}

# Every module of the app: its doctypes, reports, pages and print formats are the shop's
MODULES_OF_THE_SHOP = [
	"Commera",
	"Commera Ecommerce",
	"Shop Themes",
	"Discounts",
	"Shipping",
	"Commera Payment Gateways",
	"Commera Swiss Payments",
	"Commera B2B",
	"Commera Loyalty",
	"Commera Catalogue",
]


def _declared_fields(owns):
	return {tuple(pair) for pair in owns["custom_fields"]}


def _is_declared(owns, doctype, fieldname):
	return (doctype, fieldname) in _declared_fields(owns) or fieldname.startswith(
		tuple(owns["custom_field_prefixes"])
	)


class TestTheShopDeclaresEverythingItLeavesOnTheBase(IntegrationTestCase):
	def setUp(self):
		# The types the webshop shares with us are declared once it is gone (test_the_types_of_the_shop_are_commeras.py).
		apps = [app for app in frappe.get_installed_apps() if app != "webshop"]
		with patch.object(frappe, "get_installed_apps", return_value=apps):
			(self.declaration,) = neoffice_footprint.footprint()
		self.owns = self.declaration["owns"]

	def test_each_field_the_shop_put_on_a_form_of_the_base_is_declared(self):
		missing = [
			(doctype, fieldname)
			for doctype, fieldnames in FIELDS_ON_THE_BASE.items()
			for fieldname in fieldnames
			if not _is_declared(self.owns, doctype, fieldname)
		]
		self.assertEqual(missing, [])

	def test_each_module_of_the_shop_is_declared(self):
		self.assertEqual(sorted(set(MODULES_OF_THE_SHOP) - set(self.owns["modules"])), [])

	def test_its_roles_and_its_account_are_declared(self):
		self.assertEqual(sorted(self.owns["roles"]), ["Commera Admin", "Commera User"])
		self.assertEqual(self.owns["users"], ["commera-plugins@commera.local"])

	def test_a_part_that_installs_fields_is_never_left_out_of_the_declaration(self):
		# Derived from the lists that install, to catch a declaration that picks its parts by hand again
		from commera.customizations import MODULES

		missing = [
			(doctype, field["fieldname"])
			for module in MODULES
			for doctypes, fields in module.CUSTOM_FIELDS.items()
			for doctype in ((doctypes,) if isinstance(doctypes, str) else doctypes)
			for field in fields
			if not _is_declared(self.owns, doctype, field["fieldname"])
		]
		self.assertEqual(missing, [])
