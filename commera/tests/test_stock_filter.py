# //// Neoffice — added file (no upstream equivalent)
"""The shop's "In stock" filter: the products with at least one size a shopper can buy, behind its key."""

from unittest.mock import patch

import frappe
from frappe.website.serve import get_response_content
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from commera import utils
from commera.localization.routing import localize_request
from commera.sdk import catalog
from commera.storefront_cache import bump_epochs
from commera.tests.test_product_details import ProductDetailPriceTestCase

PRODUCT = "Style Attribute Variant"
KEY = {"commera_stock_filter": 1}


class IntegrationTestStockFilter(ProductDetailPriceTestCase):
	def setUp(self):
		super().setUp()
		self.stocked = self.make_product("INSTOCK")
		self.empty = self.make_product("EMPTY")
		self.service = self.make_product("SERVICE")
		frappe.get_doc(
			{
				"doctype": "Bin",
				"item_code": self.item_of(self.stocked),
				"warehouse": self.warehouse,
				"actual_qty": 5,
			}
		).insert(ignore_permissions=True)
		frappe.db.set_value("Item", self.item_of(self.service), "is_stock_item", 0)
		bump_epochs("stock", "catalog", immediate=True)
		self.addCleanup(bump_epochs, "stock", "catalog", immediate=True)

	def make_product(self, label):
		route = self.make_priced_variant(label, default_rate=30)
		return frappe.db.get_value(PRODUCT, {"route": route}, "name")

	def item_of(self, product):
		return frappe.get_doc(PRODUCT, product).sizes[0].item_code

	def listed(self):
		ours = [self.stocked, self.empty, self.service]
		cards = utils.get_product_list(filters={"in_stock": True}, product_list=ours, page_length=10)
		return sorted(card["name"] for card in cards)

	def test_only_what_can_be_bought_is_listed(self):
		# A product ERPNext does not count stock for is always available, as its card says.
		with patch.dict(frappe.local.conf, KEY):
			self.assertEqual(self.listed(), sorted([self.stocked, self.service]))

	def test_without_the_key_the_filter_changes_nothing(self):
		self.assertEqual(self.listed(), sorted([self.stocked, self.empty, self.service]))

	def test_the_shop_listing_takes_the_filter(self):
		with patch.dict(frappe.local.conf, KEY):
			page = catalog.list_products(in_stock=True, sort="new_arrival", page_size=100)

		handles = {card["id"] for card in page["products"]}
		self.assertIn(self.stocked, handles)
		self.assertNotIn(self.empty, handles)

	def shop_page(self, **query):
		for name in ("form_dict", "request", "lang"):
			self.addCleanup(setattr, frappe.local, name, getattr(frappe.local, name, None))
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.local.request = Request(EnvironBuilder(path="/products", query_string=query).get_environ())
		frappe.local.request_cache.clear()
		frappe.set_user("Guest")
		localize_request()
		frappe.local.form_dict = frappe._dict(query)
		return get_response_content(frappe.local.request.path)

	def test_the_shop_page_offers_and_keeps_the_filter(self):
		with patch.dict(frappe.local.conf, KEY):
			html = self.shop_page(in_stock="1", sort_by="new_arrival")

		self.assertIn('name="in_stock" value="1" checked', html)
		self.assertIn('aria-label="Remove In stock"', html)

	def test_the_shop_page_has_no_such_filter_without_the_key(self):
		self.assertNotIn('name="in_stock"', self.shop_page(in_stock="1"))
