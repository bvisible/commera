# //// Neoffice — added file (no upstream equivalent)
"""What a person saw wrong on the screens of Commera 16.0.0 (02.01.2027)."""

from unittest.mock import patch

import frappe
from babel.messages.pofile import read_po
from frappe.tests import IntegrationTestCase

from commera.api.admin import discounts as admin_discounts
from commera.tests import test_admin_discounts
from commera.tests.test_discount_codes import DiscountCodeTestCase

# The words of the merchant and of the buyer that came out in English, in every language the shop is sold in
SAID = (
	"Enter a discount code or gift card code.",
	"Ready for pickup",
	"Business name",
	"A clean storefront for any catalog",
)


class TestTheHistoryOfADiscount(DiscountCodeTestCase):
	save = test_admin_discounts.TestAdminDiscounts.save
	get_history = test_admin_discounts.TestAdminDiscounts.get_history

	@patch.object(frappe, "in_test", False)
	def test_switching_a_discount_off_and_on_removes_nothing(self):
		for values in ({}, {"value_type": "Fixed Amount", "value": 5}, {"discount_type": "Free Shipping"}):
			name = self.save(**values)["name"]
			for enabled in (0, 1):  # as the buttons of the screen do
				admin_discounts.save_discount({"name": name, "enabled": enabled})

			history = self.get_history(name)

			self.assertEqual(len(history), 3, history)
			self.assertTrue(all(row.endswith("this discount") for row in history), history)


class TestThePageOfAnInvitation(IntegrationTestCase):
	def test_nobody_is_invited_from_the_shop_so_its_page_has_no_address(self):
		routes = [rule["from_route"] for rule in frappe.get_hooks("website_route_rules", app_name="commera")]

		self.assertIn("/commera/<path:app_path>", routes)
		self.assertNotIn("/commera/join", routes)


class TestTheWords(IntegrationTestCase):
	def test_what_a_person_reads_is_not_in_english(self):
		for language in ("fr", "de", "it"):
			with open(frappe.get_app_path("commera", "locale", f"{language}.po"), "rb") as file:
				catalog = read_po(file)
			for text in SAID:
				message = catalog.get(text)
				self.assertTrue(message and message.string and message.string != text, f"{language}: {text}")

	def test_the_button_of_the_stock_fits_a_phone(self):
		"""Beside the title, 390 px wide: « Sélectionner des articles pour ajouter du stock » went out of the screen."""
		for language in ("fr", "de", "it"):
			with open(frappe.get_app_path("commera", "locale", f"{language}.po"), "rb") as file:
				self.assertLessEqual(len(read_po(file).get("Select items to add stock").string), 22, language)
