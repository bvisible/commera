# //// Neoffice — added file (no upstream equivalent)
"""What a person saw wrong on the screens of Commera 16.0.0 (02.01.2027)."""

from unittest.mock import patch

import frappe
from babel.messages.pofile import read_po
from frappe.tests import IntegrationTestCase
from frappe.utils.data import flt

from commera.api.admin import discounts as admin_discounts
from commera.tests import test_admin_discounts
from commera.tests.test_discount_codes import DiscountCodeTestCase, as_role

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
			with as_role("sales_manager"):
				name = self.save(**values)["name"]
				for enabled in (0, 1):  # as the buttons of the screen do
					admin_discounts.save_discount({"name": name, "enabled": enabled})

			history = self.get_history(name)

			self.assertEqual(len(history), 3, history)
			self.assertTrue(all(row.endswith("this discount") for row in history), history)


class TestTheRoundingOfACart(DiscountCodeTestCase):
	use_store_rate = test_admin_discounts.TestAdminDiscounts.use_store_rate
	restore_store_rate = test_admin_discounts.TestAdminDiscounts.restore_store_rate

	def test_the_figures_of_the_cart_add_up_to_what_it_asks(self):
		"""39.00 less 4.88 read « To pay 34.10 »: the two cents were said at the checkout only."""
		self.use_store_rate(8.1, prices_include_tax="Yes")
		frappe.db.set_single_value("Commera Settings", "sale_price_list", self.price_list)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")
		cart = frappe.get_doc(
			{
				"doctype": "Commera Cart",
				"cart_key": frappe.generate_hash(length=20),
				"lines": [{"item_code": self.cap, "qty": 1, "selected": 1}],
			}
		)
		cart.add_discount_code(self.create_code(amount=4.88))

		priced = cart.get_priced_cart()

		given = sum(flt(row["amount"]) for row in priced["discounts"])
		self.assertTrue(priced["rounding_adjustment"], priced)
		self.assertEqual(
			flt(priced["items_total"] - given + priced["rounding_adjustment"], 2),
			flt(priced["total"], 2),
			priced,
		)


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

	def test_the_head_of_the_stock_fits_a_phone(self):
		"""390 px wide: « Sélectionner des articles pour ajouter du stock » went out of the screen, and cut its title."""
		for language in ("fr", "de", "it"):
			with open(frappe.get_app_path("commera", "locale", f"{language}.po"), "rb") as file:
				catalog = read_po(file)
			self.assertLessEqual(len(catalog.get("Select items to add stock").string), 22, language)
			self.assertLessEqual(len(catalog.get("Website stock").string), 14, language)
