# //// Neoffice — added file (no upstream equivalent): what the cart proposes, from what is bought together.
from commera.api.storefront import neo_cart_suggestions as suggestions_api
from commera.tests import test_loyalty_recommendations as proposed_products
from commera.tests.test_product_details import ProductDetailPriceTestCase


class TestCartSuggestions(ProductDetailPriceTestCase):
	make_page = proposed_products.TestProposedProducts.make_page
	sell = proposed_products.TestProposedProducts.sell

	def setUp(self):
		super().setUp()
		self.shown, self.other = self.make_page("IN-CART"), self.make_page("ALSO-IN-CART")
		self.bought, self.once = self.make_page("BOUGHT"), self.make_page("BOUGHT-ONCE")

	def suggested(self, *pages, **kwargs):
		routes = [page.route for page in pages]
		return [card["handle"] for card in suggestions_api.get_cart_suggestions(routes, **kwargs)]

	def test_nothing_bought_together_proposes_nothing(self):
		self.assertEqual(self.suggested(self.shown), [])

	def test_what_is_bought_together_twice_is_proposed(self):
		self.sell(self.shown, self.bought)
		self.sell(self.shown, self.bought)
		self.sell(self.shown, self.once)

		self.assertEqual(self.suggested(self.shown), [self.bought.route])

	def test_what_is_already_in_the_cart_is_not_proposed(self):
		self.sell(self.shown, self.bought, self.other)
		self.sell(self.shown, self.bought, self.other)

		self.assertEqual(self.suggested(self.shown, self.other), [self.bought.route])

	def test_each_line_adds_what_is_bought_with_it_once(self):
		self.sell(self.shown, self.bought)
		self.sell(self.shown, self.bought)
		self.sell(self.other, self.bought)
		self.sell(self.other, self.bought)
		self.sell(self.other, self.once)
		self.sell(self.other, self.once)

		self.assertEqual(self.suggested(self.shown, self.other), [self.bought.route, self.once.route])

	def test_the_limit_is_kept(self):
		self.sell(self.shown, self.bought)
		self.sell(self.shown, self.bought)
		self.sell(self.shown, self.once)
		self.sell(self.shown, self.once)

		self.assertEqual(len(self.suggested(self.shown, limit=1)), 1)

	def test_the_routes_may_come_as_the_text_the_page_sends(self):
		self.sell(self.shown, self.bought)
		self.sell(self.shown, self.bought)

		cards = suggestions_api.get_cart_suggestions(f'["{self.shown.route}"]')

		self.assertEqual([card["handle"] for card in cards], [self.bought.route])

	def test_an_unknown_or_empty_cart_proposes_nothing(self):
		self.assertEqual(suggestions_api.get_cart_suggestions([]), [])
		self.assertEqual(suggestions_api.get_cart_suggestions(["no-such-product"]), [])
