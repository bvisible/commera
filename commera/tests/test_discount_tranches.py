# //// Neoffice — added file (no upstream equivalent)
"""The shop list's discount tranches ("20% off or more"): the price cut a card shows and the Pricing Rules that take
off a share for one piece reach a tranche; the boxes offer the tranches something reaches, each with its count."""

from unittest.mock import patch

import frappe

from commera import guest_gates
from commera.sdk import catalog
from commera.shop_themes import listing as shop_listing
from commera.tests.page_scope import scope_to_the_two_pages
from commera.tests.shop_support import use_shop
from commera.tests.test_multi_shop_catalogue import ELSEWHERE, MAIN, list_for
from commera.tests.test_promotion import PromotionCase


class TestDiscountTranches(PromotionCase):
	def setUp(self):
		super().setUp()
		self.brand = scope_to_the_two_pages(self)
		# The compare-at list is `default_price_list` (10 a size): a sale price under it is a cut.
		self.cut(self.size_item_codes, 9)  # the first page: 10 % off
		self.cut([self.second_size], 7)  # the second page: 30 % off
		self.refresh()

	def cut(self, item_codes, rate):
		for item_code in item_codes:
			price = frappe.new_doc("Item Price")
			price.item_code = item_code
			price.price_list = self.sale_price_list
			price.price_list_rate = rate
			price.insert()

	def reach(self, percent, **arguments):
		page = catalog.list_products(min_discount=percent, page_size=48, **arguments)
		return {card["id"] for card in page["products"]}

	def test_a_tranche_keeps_the_pages_whose_price_is_cut_that_much(self):
		self.assertEqual(self.reach(10), {self.variant.name, self.second.name})
		self.assertEqual(self.reach(20), {self.second.name})
		self.assertEqual(self.reach(30), {self.second.name})
		self.assertEqual(self.reach(50), set())

	def test_a_number_that_is_no_tranche_keeps_every_page(self):
		self.assertEqual(self.reach(25), {self.variant.name, self.second.name})

	def test_a_rule_in_percent_reaches_the_tranches_up_to_its_share(self):
		self.make_rule([self.size_item_codes[0], self.size_item_codes[1]], discount_percentage=50)

		self.assertEqual(self.reach(50), {self.variant.name})
		self.assertEqual(self.reach(20), {self.variant.name, self.second.name})

	def test_a_rule_that_waits_for_pieces_is_no_tranche_and_an_amount_is_the_cut_of_the_card(self):
		self.make_rule([self.second_size], min_qty=5, discount_percentage=50)
		self.assertEqual(self.reach(50), set())

		self.make_rule(
			self.size_item_codes, rate_or_discount="Discount Amount", discount_amount=5, discount_percentage=0
		)
		self.assertEqual(self.reach(50), {self.variant.name})  # 9 less 5, the first price 10 struck through

	def test_the_boxes_offer_the_tranches_something_reaches_each_with_its_count(self):
		page = catalog.list_products(page_size=48)

		self.assertEqual(
			[(row["value"], row["count"]) for row in page["facets"]["min_discount"]],
			[("10", 2), ("20", 1), ("30", 1)],
		)
		self.assertEqual(page["facets"]["min_discount"][1]["label"], "20% off or more")

	def test_the_count_of_a_tranche_follows_the_other_filters(self):
		# Only the first page has a size M: the second page's 30 % is not in this list.
		page = catalog.list_products(sizes=["M"], page_size=48)

		self.assertEqual(
			[(row["value"], row["count"]) for row in page["facets"]["min_discount"]], [("10", 1)]
		)

	def test_the_count_of_a_tranche_follows_the_price_bounds_and_on_sale(self):
		def boxes(**filters):
			facets = catalog.list_products(page_size=48, **filters)["facets"]
			return [(row["value"], row["count"]) for row in facets.get("min_discount", [])]

		self.assertEqual(boxes(min_price=8), [("10", 1)])  # the first page sells at 9, the second at 7
		self.assertEqual(boxes(max_price=8), [("10", 1), ("20", 1), ("30", 1)])
		self.assertEqual(boxes(min_price=20), [])
		self.assertEqual(boxes(on_sale=True), [("10", 2), ("20", 1), ("30", 1)])

	def test_each_shop_offers_only_the_tranches_of_what_it_sells(self):
		list_for(self.second.name, ELSEWHERE)

		use_shop(self, MAIN, is_default=1)
		main = [
			(row["value"], row["count"])
			for row in catalog.list_products(page_size=48)["facets"]["min_discount"]
		]
		main_reach = self.reach(20)
		use_shop(self, ELSEWHERE)
		elsewhere = [
			(row["value"], row["count"])
			for row in catalog.list_products(page_size=48)["facets"]["min_discount"]
		]

		self.assertEqual((main, main_reach), ([("10", 1)], set()))
		self.assertIn(("30", 1), elsewhere)

	def test_a_shop_with_no_price_cut_offers_no_tranche(self):
		frappe.db.delete("Item Price", {"price_list": self.sale_price_list})
		self.refresh()

		self.assertNotIn("min_discount", catalog.list_products(page_size=48)["facets"])

	def test_a_visitor_who_sees_no_price_gets_neither_tranche_nor_filter(self):
		with patch.object(guest_gates, "hides_prices", return_value=True):
			page = catalog.list_products(min_discount=50, page_size=48)

		self.assertEqual({card["id"] for card in page["products"]}, {self.variant.name, self.second.name})
		self.assertNotIn("min_discount", page["facets"])

	def test_two_tranches_ticked_keep_the_highest_alone(self):
		selected = shop_listing.get_selected_filters({"min_discount": "10,30,12"})

		self.assertEqual(selected.min_discount, ["30"])
		self.assertEqual(shop_listing.get_selected_filters({"min_discount": "12"}).min_discount, [])

	def test_a_visitor_who_sees_no_price_has_no_tranche_in_the_address(self):
		with patch.object(guest_gates, "hides_prices", return_value=True):
			selected = shop_listing.get_selected_filters({"min_discount": "20"})

		self.assertEqual(selected.min_discount, [])
