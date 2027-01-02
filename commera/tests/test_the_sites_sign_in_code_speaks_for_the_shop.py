# //// Neoffice — added file (no upstream equivalent)
"""The code our fork of Frappe mails from the site's own sign-in page follows the shop, as the webshop made it do."""

import unittest
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera import shop
from commera.storefront.access import get_store_name

try:
	from frappe import passwordless
except ImportError:  # upstream's Frappe has no such code
	passwordless = None


@unittest.skipUnless(passwordless, "this Frappe mails no sign-in code")
class TestTheSitesSignInCodeSpeaksForTheShop(IntegrationTestCase):
	def is_open(self, business_only: int) -> bool:
		with (
			patch.object(shop, "get_profile", return_value=frappe._dict(b2b_only=business_only)),
			patch("frappe.website.utils.is_signup_disabled", return_value=False),
		):
			return passwordless.signup_is_open()

	def test_a_shop_for_businesses_offers_no_account_to_an_unknown_address(self):
		self.assertFalse(self.is_open(business_only=1))

	def test_a_shop_for_everybody_does(self):
		self.assertTrue(self.is_open(business_only=0))

	def test_the_email_names_the_shop(self):
		settings = frappe.get_cached_doc("Commera Settings")
		with patch.object(settings, "store_name", "Fromagerie du Lac"):
			self.assertEqual(get_store_name(), "Fromagerie du Lac")
			self.assertEqual(passwordless._brand(), "Fromagerie du Lac")
