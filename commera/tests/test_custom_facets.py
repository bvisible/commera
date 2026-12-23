# //// Neoffice — added file (no upstream equivalent)
"""The filters the merchant names himself: a field of his products or an attribute, written in the list of filters."""

import re
from unittest.mock import patch

import frappe
from frappe.website.serve import get_response_content
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from commera.localization.routing import localize_request
from commera.sdk import catalog
from commera.shop_themes import listing as shop_listing
from commera.tests import webshop_stand_ins
from commera.tests.page_scope import scope_to_the_two_pages
from commera.tests.shop_support import use_shop
from commera.tests.test_multi_shop_catalogue import ELSEWHERE, MAIN, list_for
from commera.tests.test_promotion import PromotionCase
from commera.webshop_catalog import custom_facets, filter_layout, migration

# A Select every site has, made public for these tests: it stands for "Gender" or "Condition".
FIELD = "valuation_method"
KEY = "f_valuation_method"
FIFO, AVERAGE = "FIFO", "Moving Average"


def set_filters(text):
	frappe.db.set_single_value("Commera Settings", filter_layout.FILTERS_FIELD, text)
	frappe.clear_document_cache("Commera Settings", "Commera Settings")


class CustomFacetsCase(PromotionCase):
	def setUp(self):
		super().setUp()
		public = patch.object(custom_facets, "PUBLIC_FIELDS", (*custom_facets.PUBLIC_FIELDS, FIELD))
		public.start()
		self.addCleanup(public.stop)
		self.brand = scope_to_the_two_pages(self)
		self.addCleanup(set_filters, "")
		self.carry(self.item_template, FIFO)
		self.carry(self.second_template, AVERAGE)

	def carry(self, template, value):
		frappe.db.set_value("Item", template, FIELD, value)
		self.refresh()

	def use(self, text):
		set_filters(text)
		self.refresh()

	def get_facet(self, key=KEY, **arguments):
		"""{value: count} of a list of boxes of a list read; None when the read has none."""
		facets = catalog.list_products(page_size=48, **arguments)["facets"]
		return {facet["value"]: facet["count"] for facet in facets[key]} if key in facets else None

	def get_pages(self, **arguments):
		return {card["id"] for card in catalog.list_products(page_size=48, **arguments)["products"]}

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


class TestCustomFacets(CustomFacetsCase):
	def test_a_field_the_merchant_lists_becomes_a_list_of_boxes_with_counts(self):
		self.use("price\nValuation Method")

		self.assertEqual(self.get_facet(), {FIFO: 1, AVERAGE: 1})

	def test_the_fieldname_names_the_field_as_well_as_its_label(self):
		self.use("valuation_method")

		self.assertEqual(self.get_facet(), {FIFO: 1, AVERAGE: 1})
		self.assertEqual(custom_facets.get_key("valuation_method"), KEY)

		self.use("Valuation Method")

		self.assertEqual(self.get_facet(), {FIFO: 1, AVERAGE: 1})
		self.assertEqual(custom_facets.get_key("Valuation Method"), KEY)

	def test_a_box_ticked_keeps_the_pages_that_carry_it(self):
		self.use("Valuation Method")

		self.assertEqual(self.get_pages(fields={KEY: [FIFO]}), {self.variant.name})
		self.assertEqual(self.get_pages(fields={KEY: [AVERAGE]}), {self.second.name})
		self.assertEqual(self.get_pages(fields={KEY: [FIFO, AVERAGE]}), {self.variant.name, self.second.name})

	def test_the_values_come_in_the_order_of_the_options_of_the_field(self):
		self.use("Valuation Method")

		facets = catalog.list_products(page_size=48)["facets"]
		self.assertEqual([facet["value"] for facet in facets[KEY]], [FIFO, AVERAGE])

	def test_the_list_of_filters_gives_the_standard_ones_and_the_chosen_one_in_the_merchants_order(self):
		self.use("Valuation Method\nprice\nbrand")

		self.assertEqual(filter_layout.get_shown_filters(), [KEY, "price", "brands"])
		self.assertEqual(filter_layout.get_shown_facet_keys(), [KEY, "brands"])

	def test_each_shop_offers_only_the_values_of_what_it_sells(self):
		self.use("Valuation Method")
		list_for(self.second.name, ELSEWHERE)

		use_shop(self, MAIN, is_default=1)
		main = self.get_facet()
		use_shop(self, ELSEWHERE)
		elsewhere = self.get_facet()

		self.assertEqual(main, {FIFO: 1})
		self.assertEqual(elsewhere.get(AVERAGE), 1)

	def test_a_page_that_carries_no_value_is_in_no_box(self):
		self.carry(self.second_template, None)
		self.use("Valuation Method")

		self.assertEqual(self.get_facet(), {FIFO: 1})
		self.assertEqual(self.get_pages(fields={KEY: [FIFO]}), {self.variant.name})

	def test_the_count_of_a_box_follows_the_other_filters(self):
		self.carry(self.second_template, FIFO)
		self.use("Valuation Method")

		self.assertEqual(self.get_facet(), {FIFO: 2})
		# Only the first page has the size M.
		self.assertEqual(self.get_facet(sizes=["M"]), {FIFO: 1})

	def test_a_list_of_boxes_does_not_narrow_itself(self):
		self.use("Valuation Method")

		self.assertEqual(self.get_facet(fields={KEY: [FIFO]}), {FIFO: 1, AVERAGE: 1})

	def test_a_field_filter_goes_with_the_other_filters(self):
		self.carry(self.second_template, FIFO)
		self.use("Valuation Method")

		self.assertEqual(self.get_pages(fields={KEY: [FIFO]}, sizes=["M"]), {self.variant.name})
		self.assertEqual(self.get_pages(fields={KEY: [FIFO]}, brands=["No such brand"]), set())

	def test_a_filter_the_merchant_no_longer_lists_asks_nothing(self):
		self.use("price")

		self.assertEqual(self.get_pages(fields={KEY: [FIFO]}), {self.variant.name, self.second.name})
		self.assertIsNone(self.get_facet())

	def test_a_webshop_table_left_without_its_doctype_is_no_source(self):
		table_exists, exists = frappe.db.table_exists, frappe.db.exists
		self.use("Valuation Method")

		with (
			patch.object(
				frappe.db,
				"table_exists",
				lambda name, *a, **k: name == "Website Item" or table_exists(name, *a, **k),
			),
			patch.object(
				frappe.db,
				"exists",
				lambda dt, dn=None, *a, **k: None if dn == "Website Item" else exists(dt, dn, *a, **k),
			),
		):
			self.assertEqual(custom_facets.get_source_fields("Website Item"), [])
			self.assertIn(KEY, custom_facets.get_state()["definitions"])

	def test_a_word_that_names_nothing_is_ignored(self):
		self.use("Nothing of the kind\nprice")

		self.assertEqual(filter_layout.get_shown_filters(), ["price"])
		self.assertEqual(custom_facets.get_keys(), [])

	def test_a_text_search_offers_no_box_of_the_merchant(self):
		self.use("Valuation Method")

		self.assertIsNone(self.get_facet(query="Linen"))

	def test_an_attribute_is_a_list_of_boxes_over_the_sizes_of_the_pages(self):
		self.use(self.attribute)
		key = custom_facets.get_key(self.attribute)

		self.assertTrue(key.startswith("f_attribute_"))
		self.assertEqual(self.get_facet(key), {"M": 1, "S": 2})
		self.assertEqual(self.get_pages(fields={key: ["M"]}), {self.variant.name})

	def test_a_field_filter_goes_with_the_on_sale_filter(self):
		self.use("Valuation Method")

		self.assertEqual(self.get_pages(fields={KEY: [FIFO]}, on_sale=True), set())
		self.make_rule([self.size_item_codes[0]])
		self.assertEqual(self.get_pages(fields={KEY: [FIFO]}, on_sale=True), {self.variant.name})
		self.assertEqual(self.get_pages(fields={KEY: [AVERAGE]}, on_sale=True), set())


class TestWhatAShopperMayRead(CustomFacetsCase):
	def test_a_private_field_of_the_item_is_no_filter_even_when_listed(self):
		frappe.db.set_value("Item", self.item_template, "default_material_request_type", "Purchase")
		self.use("default_material_request_type\ncustomer\npurchase_uom\ndefault_bom")

		self.assertEqual(custom_facets.get_definitions(), {})
		self.assertIsNone(self.get_facet("f_default_material_request_type"))

	def test_a_field_an_app_added_is_private_and_the_merchants_own_is_not(self):
		made = {"is_custom_field": 1, "fieldtype": "Data", "fieldname": "custom_fabric"}
		for expected, values in (
			(True, {}),
			(False, {"is_system_generated": 1}),
			(False, {"module": "Stock"}),
			(False, {"is_custom_field": 0}),
			(True, {"fieldtype": "Link", "options": "Country"}),
			(False, {"fieldtype": "Link", "options": "Supplier"}),
			(False, {"fieldtype": "Link", "options": "Warehouse"}),
		):
			with self.subTest(values=values):
				self.assertIs(custom_facets.is_public(frappe._dict(made | values)), expected)


class TestCustomFacetsInTheShop(CustomFacetsCase):
	def test_the_list_draws_the_boxes_with_their_counts_and_the_ticked_one(self):
		self.use("Valuation Method\nprice")

		html = self.shop_page(**{KEY: FIFO})

		self.assertIn('data-filter="' + KEY + '"', html)
		self.assertRegex(html, rf'name="{KEY}" value="{FIFO}" checked')
		self.assertRegex(html, rf'name="{KEY}" value="{AVERAGE}"\s+class')

	def test_the_chip_of_a_ticked_value_drops_only_that_value(self):
		self.use("Valuation Method")

		html = self.shop_page(**{KEY: FIFO})

		# The words of the label depend on the site's language: the chip is told by its shape.
		chips = re.findall(r'<a href="([^"]*)"[^>]*rounded-full[^>]*aria-label=', html)
		self.assertTrue(chips)
		self.assertTrue(all(KEY not in chip for chip in chips))

	def test_the_address_of_the_selection_is_kept_in_the_links(self):
		self.use("Valuation Method")
		form = {KEY: f"{FIFO},{AVERAGE}"}

		selected = shop_listing.get_selected_filters(form)

		self.assertEqual(selected[KEY], [FIFO, AVERAGE])


class TestTheOldShopsFilters(CustomFacetsCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		created = webshop_stand_ins.ensure()
		cls.addClassCleanup(webshop_stand_ins.drop, created)

	def move_the_shop(self, words):
		set_filters("")
		with (
			patch.object(migration, "get_old_filter_words", return_value=words),
			patch.object(migration, "get_webshop_settings", return_value=frappe._dict()),
		):
			migration.run_settings({}, [], {})
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def test_the_fields_the_old_shop_filtered_on_open_the_new_shops_list(self):
		self.move_the_shop([FIELD, "brand", "Nothing of the kind"])

		self.assertEqual(filter_layout.get_words(), [*filter_layout.ALL_FILTERS, FIELD])
		self.assertEqual(custom_facets.get_keys(), [KEY])
		self.assertEqual(self.get_facet(), {FIFO: 1, AVERAGE: 1})

	def test_an_old_shop_with_no_filter_the_new_one_can_read_leaves_the_list_empty(self):
		self.move_the_shop(["brand", "Nothing of the kind"])

		self.assertEqual(filter_layout.get_words(), [])
		self.assertEqual(filter_layout.get_shown_filters(), list(filter_layout.ALL_FILTERS))

	def test_a_list_the_merchant_already_wrote_is_kept(self):
		set_filters("price")
		with (
			patch.object(migration, "get_old_filter_words", return_value=[FIELD]),
			patch.object(migration, "get_webshop_settings", return_value=frappe._dict()),
		):
			migration.run_settings({}, [], {})
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

		self.assertEqual(filter_layout.get_words(), ["price"])
