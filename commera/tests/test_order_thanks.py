# //// Neoffice — added file (no upstream equivalent)
"""The page that thanks for an order: its check mark stands beside the title, and a burst of confetti falls once."""

from bs4 import BeautifulSoup
from frappe.tests import IntegrationTestCase

from commera.shop_themes.tests import test_commera_standard_catalog as theme_pages


class TestOrderThanks(IntegrationTestCase):
	setUp = theme_pages.IntegrationTestCommeraStandardCatalog.setUp
	restore_locals = theme_pages.IntegrationTestCommeraStandardCatalog.restore_locals
	render = theme_pages.IntegrationTestCommeraStandardCatalog.render

	def read_page(self):
		status, html = self.render(
			"pages/account/orders/confirmation.html", "/en/account/orders/confirmation"
		)
		self.assertEqual(status, 200)
		return BeautifulSoup(html, "html.parser")

	def test_the_check_mark_stands_beside_the_title_and_centred_on_it(self):
		mark = self.read_page().select_one("[data-order-check]")
		self.assertIsNotNone(mark)
		self.assertEqual(mark.find_next_sibling().name, "h1")
		self.assertIn("items-center", mark.parent["class"])
		self.assertNotIn("flex-col", mark.parent["class"])

	def test_the_confetti_falls_for_an_order_placed_alone(self):
		"""Never for an order refunded, a payment that waits or one that failed."""
		page = self.read_page()
		burst = page.find("span", {"x-data": "neo_confetti(order?.name)"})
		self.assertIsNotNone(burst)
		self.assertEqual(burst.find_parent("template")["x-if"], "status === 'paid'")
		self.assertTrue(
			[script for script in page.select("script[src]") if "scripts/confetti.js" in script["src"]]
		)
