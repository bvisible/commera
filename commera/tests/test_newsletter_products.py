# //// Neoffice — added file (no upstream equivalent): the products the newsletter studio offers on a shop of Commera.
import frappe

from commera import newsletter_products
from commera.sdk import catalog
from commera.tests.test_market_card_prices import CardPriceTestCase


class TestTheNewsletterProducts(CardPriceTestCase):
	def test_the_studio_finds_a_published_product_by_a_word_of_its_name(self):
		name, _codes = self.make_product("NEWSLETTER", {"M": (80, None)})
		frappe.db.set_value("Style Attribute Variant", name, "display_name", "Zz newsletter oak table")

		rows = newsletter_products.get_rows(txt="Zz newsletter oak")

		self.assertEqual([row["value"] for row in rows], [name])
		self.assertEqual(rows[0]["label"], "Zz newsletter oak table")

	def test_a_row_carries_what_a_block_prints_a_price_a_picture_and_the_product_page(self):
		name, _codes = self.make_product("PRINTED", {"M": (80, None)})
		card = catalog.get_product_cards_for([name])[0]

		row = newsletter_products.get_rows([name])[0]

		self.assertEqual(row["value"], name)
		self.assertIn("80", row["price_fmt"])
		self.assertTrue(row["url"].startswith("http"))
		self.assertTrue(row["url"].endswith(f"/products/{card['handle']}"))
		self.assertTrue(row["image"] == "" or row["image"].startswith("http"))

	def test_the_products_come_back_in_the_order_they_were_asked(self):
		first, _codes = self.make_product("ORDER-A", {"M": (80, None)})
		second, _codes = self.make_product("ORDER-B", {"M": (90, None)})

		self.assertEqual(
			[row["value"] for row in newsletter_products.get_rows([second, first])], [second, first]
		)

	def test_a_product_that_is_not_published_is_not_offered(self):
		name, _codes = self.make_product("HIDDEN-NEWS", {"M": (80, None)})
		frappe.db.set_value("Style Attribute Variant", name, "is_published", 0)

		self.assertEqual(newsletter_products.get_rows([name]), [])

	def test_a_product_with_no_price_shows_none(self):
		name, _codes = self.make_product("NOPRICE-NEWS", {"M": (None, None)})

		rows = newsletter_products.get_rows([name])

		self.assertTrue(all(row["price_fmt"] == "" for row in rows))

	def test_the_theme_finds_the_rows_in_the_hooks(self):
		hooks = frappe.get_hooks(app_name="commera")

		self.assertEqual(hooks["newsletter_product_rows"], ["commera.newsletter_products.get_rows"])
