# //// Neoffice — added file (no upstream equivalent): what a product page proposes next.
import unittest
from unittest.mock import patch

import frappe
from frappe.utils import add_days, today

from commera.api.storefront import search as search_api
from commera.catalog import recommendations as details
from commera.catalog.collection_products import add_collection_products
from commera.tests.test_product_details import ProductDetailPriceTestCase


class TestProposedProducts(ProductDetailPriceTestCase):
	def setUp(self):
		super().setUp()
		self.shown, self.neighbour = self.make_page("SHOWN"), self.make_page("NEIGHBOUR")
		self.picked, self.bought = self.make_page("PICKED"), self.make_page("BOUGHT")
		# `neighbour` shares the shown product's collection: it is what Commera proposes on its own.
		collection = frappe.get_doc(
			{"doctype": "Commera Collection", "title": f"Proposed {self.suffix}"}
		).insert()
		add_collection_products({collection.name: [self.shown.product, self.neighbour.product]})

	def make_page(self, label):
		route = self.make_priced_variant(label, default_rate=40)
		product = f"{label} {self.suffix}"
		name = frappe.db.get_value("Style Attribute Variant", {"route": route})
		frappe.db.set_value("Style Attribute Variant", name, "configurator", product)
		item_code = frappe.db.get_value("Color Size Item", {"parent": name}, "item_code")
		return frappe._dict(name=name, route=route, product=product, item_code=item_code)

	def pick(self, page):
		frappe.get_doc(
			{
				"doctype": "Recommended Variant",
				"name": frappe.generate_hash(length=10),
				"parent": self.shown.product,
				"parenttype": "Style Attribute Configurator",
				"parentfield": "recommended_items",
				"idx": 1,
				"item_variant": page.name,
			}
		).db_insert()

	def sell(self, *pages, days_ago=1):
		invoice = frappe.get_doc(
			{"doctype": "Sales Invoice", "docstatus": 1, "posting_date": add_days(today(), -days_ago)}
		)
		invoice.name = f"ZZ-SINV-{frappe.generate_hash(length=8)}"
		invoice.db_insert()
		for page in pages:
			row = frappe.get_doc(
				{
					"doctype": "Sales Invoice Item",
					"parent": invoice.name,
					"parenttype": "Sales Invoice",
					"parentfield": "items",
					"item_code": page.item_code,
				}
			)
			row.name = frappe.generate_hash(length=10)
			row.db_insert()

	def proposed(self):
		return [card["handle"] for card in search_api.get_recommendations(self.shown.route)]

	def test_with_nothing_picked_or_bought_only_the_collection_is_proposed(self):
		self.assertEqual(self.proposed(), [self.neighbour.route])

	def test_the_picks_come_first_then_what_is_bought_with_it(self):
		self.pick(self.picked)
		self.sell(self.shown, self.bought)
		self.sell(self.shown, self.bought)

		self.assertEqual(self.proposed(), [self.picked.route, self.bought.route, self.neighbour.route])

	def test_a_site_that_still_holds_the_gone_key_is_read_no_differently(self):
		self.pick(self.picked)
		for left in (0, 1):
			with self.subTest(left=left), patch.dict(frappe.local.conf, {"commera_loyalty_active": left}):
				self.assertEqual(self.proposed(), [self.picked.route, self.neighbour.route])

	def test_one_basket_or_an_old_one_is_no_habit(self):
		self.sell(self.shown, self.bought)
		self.sell(self.shown, self.picked, days_ago=400)
		self.sell(self.shown, self.picked, days_ago=400)

		self.assertEqual(self.proposed(), [self.neighbour.route])

	def test_a_pick_no_longer_published_is_left_out(self):
		self.pick(self.picked)
		frappe.db.set_value("Style Attribute Variant", self.picked.name, "is_published", 0)

		self.assertEqual(self.proposed(), [self.neighbour.route])


class TestTheProductPageProposesThemWithNoKey(unittest.TestCase):
	"""The picks and the habit are replaced and the one read the page makes (the products of a group no one has) finds
	nothing: no row is written, so this one runs on a clone of the site as it is."""

	PAGE = frappe._dict(configurator="ZZ SHOWN", item_group="ZZ no such item group")

	def recommended(self, proposed):
		with (
			patch.object(details, "get_proposed_pages", return_value=proposed),
			patch.object(details, "get_cards_in_order", side_effect=list),
			patch.object(details, "get_first_collections", return_value={}),
		):
			return details.get_recommended_products(self.PAGE, limit=3)

	def test_the_picks_and_what_is_bought_with_it_come_first_in_their_order(self):
		self.assertEqual(self.recommended(["PICKED", "BOUGHT"]), ["PICKED", "BOUGHT"])

	def test_a_site_that_still_holds_the_gone_key_is_read_no_differently(self):
		for left in (0, 1):
			with self.subTest(left=left), patch.dict(frappe.local.conf, {"commera_loyalty_active": left}):
				self.assertEqual(self.recommended(["PICKED"]), ["PICKED"])

	def test_with_nothing_proposed_the_page_is_as_before(self):
		self.assertEqual(self.recommended([]), [])
