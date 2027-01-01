# //// Neoffice — added file (no upstream equivalent): a product found by a code typed whole.
"""A professional customer types or scans what is on their list: a barcode, a manufacturer's part
number, a size's own code, or a supplier's reference when the shop allows it."""

import copy
from dataclasses import replace
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.catalog import grid as utils
from commera.localization.market_prices import MarketPrices
from commera.search.catalogue_fixtures import BLUE_STYLE_ITEM, STYLE_ITEM, SearchCatalogue
from commera.search.engine_cache import clear_search_engine
from commera.search.sqlite_product_search import SqliteProductSearch
from commera.search.typeahead import get_typeahead
from commera.tests.test_market_prices import make_price_list

TEST_INDEX_NAME = "test_commera_reference_search.db"
BARCODE = "7612345678900"
PART_NUMBER = "MFR-ZZ-4471"
MODEL_PART_NUMBER = "MFR-ZZ-MODEL"
SUPPLIER_REFERENCE = "SUP-ZZ-9033"


class TestSearchByReference(SearchCatalogue, IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.original_index_name = SqliteProductSearch.INDEX_NAME
		cls.original_indexable = SqliteProductSearch.INDEXABLE_DOCTYPES
		SqliteProductSearch.INDEX_NAME = TEST_INDEX_NAME

		settings = frappe.get_cached_doc("Commera Settings")
		cls.default_price_list = settings.default_price_list
		cls.sale_price_list = settings.sale_price_list
		cls.price_names = {}

		cls.drop_catalogue()
		cls.build_catalogue()
		cls.add_references()
		scoped = copy.deepcopy(cls.original_indexable)
		scoped["Style Attribute Variant"]["filters"] = {
			"is_published": 1,
			"name": ("in", [cls.red, cls.blue]),
		}
		SqliteProductSearch.INDEXABLE_DOCTYPES = scoped
		# Fixtures outlive one test method, so they are committed and torn down explicitly.
		frappe.db.commit()  # nosemgrep: frappe-manual-commit

	@classmethod
	def tearDownClass(cls):
		cls.drop_catalogue()
		frappe.db.commit()  # nosemgrep: frappe-manual-commit
		SqliteProductSearch().drop_index()
		SqliteProductSearch.INDEX_NAME = cls.original_index_name
		SqliteProductSearch.INDEXABLE_DOCTYPES = cls.original_indexable
		super().tearDownClass()

	@classmethod
	def add_references(cls):
		"""A barcode on a red size, a manufacturer's part number on a blue size and one on the red and
		green model, a supplier's reference on the blue model."""
		model = frappe.get_doc("Item", STYLE_ITEM)
		model.default_manufacturer_part_no = MODEL_PART_NUMBER
		model.save(ignore_permissions=True)

		red_size = frappe.get_doc("Item", "ZZ-RED-M")
		red_size.append("barcodes", {"barcode": BARCODE})
		red_size.save(ignore_permissions=True)

		blue_size = frappe.get_doc("Item", "ZZ-BLUE-S")
		blue_size.default_manufacturer_part_no = PART_NUMBER
		blue_size.save(ignore_permissions=True)

		supplier = frappe.db.get_value("Supplier", {}, "name") or cls.make_supplier()
		blue_model = frappe.get_doc("Item", BLUE_STYLE_ITEM)
		blue_model.append("supplier_items", {"supplier": supplier, "supplier_part_no": SUPPLIER_REFERENCE})
		blue_model.save(ignore_permissions=True)

	@classmethod
	def make_supplier(cls):
		return (
			frappe.get_doc(
				{
					"doctype": "Supplier",
					"supplier_name": "ZZ Test Supplier",
					"supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0}, "name"),
				}
			)
			.insert(ignore_permissions=True)
			.name
		)

	def setUp(self):
		clear_search_engine()
		engine = SqliteProductSearch()
		engine.drop_index()
		engine.build_index()
		self.supplier_references(False)

	def supplier_references(self, allowed):
		frappe.db.set_single_value("Commera Settings", "search_supplier_references", int(allowed))
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def found(self, term):
		"""What the listing shows for `term`, with its total, as a shopper's page asks for both."""
		frappe.local.request_cache.clear()
		cards = utils.get_product_list(filters={"search": term})
		total = utils.get_total_product_count(filters={"search": term})
		self.assertEqual(total, len(cards), term)
		return {card["name"] for card in cards}

	def test_a_barcode_typed_whole_finds_its_product(self):
		self.assertEqual(self.found(BARCODE), {self.red})
		# as it is often typed from a label
		self.assertEqual(self.found("761 2345 67890 0"), {self.red})

	def test_a_manufacturers_part_number_finds_its_product(self):
		self.assertEqual(self.found(PART_NUMBER), {self.blue})

	def test_the_code_of_one_size_finds_its_product(self):
		self.assertEqual(self.found("ZZ-RED-M"), {self.red})

	def test_a_reference_on_the_model_finds_every_colour(self):
		self.assertEqual(self.found(MODEL_PART_NUMBER), {self.red, self.green})

	def test_search_as_you_type_finds_the_reference_too(self):
		frappe.local.request_cache.clear()
		self.assertEqual({card["name"] for card in get_typeahead(PART_NUMBER)["products"]}, {self.blue})

	def test_a_suppliers_reference_finds_nothing_until_the_shop_allows_it(self):
		self.assertEqual(self.found(SUPPLIER_REFERENCE), set())
		self.supplier_references(True)
		self.assertEqual(self.found(SUPPLIER_REFERENCE), {self.blue})

	def test_a_buyer_with_prices_of_their_own_reads_them_as_they_type(self):
		own = make_price_list("Own", MarketPrices.current().currency)
		self.addCleanup(frappe.delete_doc, "Price List", own, force=True)
		self.addCleanup(frappe.db.delete, "Item Price", {"price_list": own})
		self.make_price("ZZ-RED-S", own, 55)
		frappe.local.request_cache.clear()
		theirs = replace(
			MarketPrices.current(), sale_price_list=own, compare_at_price_list=None, personal=True
		)

		with patch.object(MarketPrices, "current", return_value=theirs):
			found = get_typeahead("zzwidgt")

		prices = {card["name"]: card["effective_price"] for card in found["products"]}
		self.assertEqual(prices[self.red], 55)
		# and what the index alone knows is still there: the typing mistake put right, the category
		self.assertEqual(found["corrected_query"], "zzwidget")
		self.assertIn(self.category, [link["name"] for link in found["categories"]])

	def test_an_unpublished_product_stays_unfound(self):
		self.unpublish(self.red)
		self.assertEqual(self.found(BARCODE), set())


class TestSearchWordsThatStartWithMen(IntegrationTestCase):
	"""Upstream drops everything containing "women" from a search that starts with "men"."""

	def condition(self, term):
		return str(utils.search_condition(term))

	def test_the_word_men_still_leaves_women_out(self):
		for term in ("men", "Men", "mens", "men's"):
			self.assertIn("%women%", self.condition(term), term)

	def test_another_word_keeps_the_products_for_women(self):
		for term in ("menthol", "Menton", "mentor", "menu"):
			self.assertNotIn("%women%", self.condition(term), term)
