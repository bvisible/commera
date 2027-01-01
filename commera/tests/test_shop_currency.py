# //// Neoffice — added file (no upstream equivalent): a shop shows its currency until its merchant hides it.
"""Upstream follows Global Defaults, where an ERP hides the currency on its own documents: a new shop, whose merchant had
chosen nothing, sold at « 86.50 »."""

import re
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils.data import fmt_money

from commera import newsletter_products
from commera.b2b import quotes
from commera.checkout import approval, refusals
from commera.discounts.shop_discount import ShopDiscount
from commera.localization.cart_currency import CartCurrency
from commera.localization.formatter import Formatter, email_money
from commera.localization.languages import Language


class TestShopCurrency(IntegrationTestCase):
	def setUp(self):
		self.shop, self.erp = "", "Yes"
		read = frappe.defaults.get_global_default

		def of_the_erp(key, *args, **kwargs):
			return self.erp if key == "hide_currency_symbol" else read(key, *args, **kwargs)

		self.enterContext(
			patch("commera.catalog.grid.guest_gates.get_rule", side_effect=lambda *_args: self.shop)
		)
		self.enterContext(patch("frappe.defaults.get_global_default", side_effect=of_the_erp))
		self.english = Formatter(Language.from_code("en"), "#,###.##")
		self.symbol = re.escape(frappe.db.get_value("Currency", "CHF", "symbol") or "CHF")

	def assert_says(self, text: str, amount: str):
		self.assertRegex(text, rf"{self.symbol}\s?{re.escape(amount)}")

	def test_a_shop_that_chose_nothing_shows_it_where_the_erp_hides_it(self):
		self.assert_says(self.english.money(1234.5, "CHF"), "1,234.50")
		self.assert_says(self.english.money_text(1234.5, "CHF"), "1,234.50")
		self.assert_says(email_money(24, "CHF"), "24.00")
		self.assertRegex(CartCurrency.of({"currency": "CHF"}).symbol, self.symbol)

	def test_a_shop_that_hides_it_does_so_where_the_erp_shows_it(self):
		self.shop = "Yes"
		for self.erp in ("Yes", "No"):
			for currency in ("CHF", "USD", "SAR"):
				with self.subTest(erp=self.erp, currency=currency):
					self.assertEqual(self.english.money(1234.5, currency), "1,234.50")
					self.assertEqual(self.english.money_text(-1234.5, currency), "-1,234.50")
					self.assertEqual(email_money(1234.5, currency), fmt_money(1234.5))

	def test_a_buyer_told_that_a_total_changed_reads_its_currency(self):
		cart = frappe._dict(currency="CHF", precision=lambda _field: 2)
		changed = refusals.CheckoutPriceChangedError
		with patch.object(approval, "get_payable_total", return_value=86.5):
			with self.assertRaises(changed) as at_the_payment:
				approval.validate_expected_total(cart, "COD", 80.0)
		with (
			patch.object(approval, "get_approved_cod_total", return_value=80.0),
			patch.object(approval, "get_charge_amount", return_value=86.5),
			self.assertRaises(changed) as at_delivery,
		):
			approval.validate_cod_total(cart)
		approved = {approval.REVIEWED_CHECKOUT_FIELD: "zz", approval.REVIEWED_TOTAL_FIELD: 80}
		quotation = frappe._dict({"currency": "CHF", **approved})
		with patch.object(quotes, "get_charge_amount", return_value=86.5):
			with self.assertRaises(quotes.CheckoutPriceChangedError) as of_a_quote:
				quotes.validate_quote_cod_order_total(quotation, cart)

		for refused in (at_the_payment, at_delivery, of_a_quote):
			self.assert_says(str(refused.exception), "86.50")

	def test_a_code_whose_minimum_is_not_reached_says_the_currency(self):
		code = {"title": "ZZ", "minimum_requirement": "Subtotal", "minimum_subtotal": 50}
		discount = ShopDiscount(code | {"get_money": lambda amount, _cart: amount})

		cart = frappe._dict(currency="CHF", get_eligible_subtotal=lambda _discount: 30)
		self.assert_says(discount.get_unmet_minimum(cart), "20.00")

	def test_a_product_put_in_a_newsletter_says_the_currency(self):
		card = {"id": "ZZ", "title": "ZZ", "handle": "zz", "price": 24, "currency": "CHF", "image": None}

		self.assert_says(newsletter_products.get_row(card)["price_fmt"], "24.00")
