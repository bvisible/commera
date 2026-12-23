# //// Neoffice — added file (no upstream equivalent)
"""A shop that sells from the store and from a supplier's warehouse (webshop_catalog/sources.py)."""

import unittest
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate

from commera.cart_stock import get_stock_shortfalls
from commera.checkout import payments
from commera.checkout_state import (  # //// Neoffice — moved by upstream
	_generate_quotation_for_cart,
	cart_needs_refresh,
	set_delivery_date,
)
from commera.commera_ecommerce.doctype.commera_cart.commera_cart import (
	get_session_cart,
	remove_ordered_quantities,
)
from commera.sdk import cart as cart_sdk
from commera.sdk import catalog as catalog_sdk
from commera.tests import ignore_erp_rule_options
from commera.tests.test_admin_orders import ensure_fiscal_year
from commera.utils import get_available_stock
from commera.webshop_catalog import sources

RATE = 100.0
STORE_DAYS = 2
SUPPLIER_DAYS = 10


class FakeEngine:
	"""The webshop's source module, as far as Commera reads it: the CI installs no webshop."""

	def __init__(self, store: str, supplier: str):
		self.store, self.supplier = store, supplier
		self.rows = {
			store: frappe._dict(
				warehouse=store, display_label="Store", is_supplier_source=0, days=STORE_DAYS
			),
			supplier: frappe._dict(
				warehouse=supplier, display_label="Supplier", is_supplier_source=1, days=SUPPLIER_DAYS
			),
		}
		# {item_code: {warehouse: quantity}}; an item absent from it has no source.
		self.quantities = {}

	def get_item_warehouse_sources(self, item_code):
		held = self.quantities.get(item_code)
		if held is None:
			return []
		# As the webshop's automatic mode: the store always, the supplier only while it holds something.
		listed = [self.store, *([self.supplier] if held.get(self.supplier) else [])]
		return [
			frappe._dict(
				warehouse=warehouse,
				label=self.get_source_label(warehouse),
				is_primary=int(warehouse == self.store),
				is_supplier_source=self.rows[warehouse].is_supplier_source,
				stock_qty=held.get(warehouse, 0),
				lead_days=self.rows[warehouse].days,
				estimated_delivery=str(self.estimate_delivery_date(self.rows[warehouse])),
			)
			for warehouse in listed
		]

	def get_source_for_warehouse(self, warehouse):
		return self.rows.get(warehouse)

	def get_source_label(self, warehouse):
		row = self.rows.get(warehouse)
		return row.display_label if row else warehouse

	def get_source_qty(self, item_code, row):
		return self.quantities.get(item_code, {}).get(row.warehouse, 0)

	def estimate_lead_days(self, row):
		return row.days

	def estimate_delivery_date(self, row):
		return add_days(getdate(), row.days)


class TestStockSources(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_fiscal_year()
		settings = frappe.get_cached_doc("Commera Settings")
		cls.price_list = settings.get_default_price_list()
		cls.store = settings.ecommerce_warehouse
		cls.supplier = (
			frappe.get_doc(
				{
					"doctype": "Warehouse",
					"warehouse_name": f"ZZ Supplier {frappe.generate_hash(length=6)}",
					"company": frappe.db.get_value("Warehouse", cls.store, "company"),
				}
			)
			.insert(ignore_permissions=True)
			.name
		)

	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		ignore_erp_rule_options(self)
		self.engine = FakeEngine(self.store, self.supplier)
		patcher = patch.object(sources, "get_engine", lambda: self.engine)
		patcher.start()
		self.addCleanup(patcher.stop)
		self.item = self.create_item(store=2, supplier=10)
		self.promise_delay("")
		self.shopper = self.create_shopper()
		frappe.set_user(self.shopper)

	# -- fixtures ---------------------------------------------------------------------------------

	def promise_delay(self, delay: str):
		frappe.db.set_single_value("Commera Settings", "custom_delivery_delay", delay)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")

	def create_shopper(self) -> str:
		email = f"zz-sources-{frappe.generate_hash(length=8)}@example.com"
		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": "ZZ Shopper",
				"send_welcome_email": 0,
				"user_type": "Website User",
			}
		)
		user.append("roles", {"role": "Customer"})
		user.insert(ignore_permissions=True)
		return email

	def create_item(self, store: float | None = None, supplier: float = 0) -> str:
		"""An item priced at RATE; `store` None gives it no source, only the shop warehouse's 4 units."""
		item_code = f"ZZ-SRC-{frappe.generate_hash(length=8)}"
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": item_code,
				"item_name": "ZZ Sourced Item",
				"item_group": frappe.get_all("Item Group", {"is_group": 0}, pluck="name", limit=1)[0],
				"stock_uom": "Nos",
				"is_stock_item": 1,
			}
		).insert(ignore_permissions=True)
		frappe.get_doc(
			{
				"doctype": "Item Price",
				"item_code": item_code,
				"price_list": self.price_list,
				"price_list_rate": RATE,
			}
		).insert(ignore_permissions=True)
		frappe.get_doc(
			{"doctype": "Bin", "item_code": item_code, "warehouse": self.store, "actual_qty": 4}
		).insert(ignore_permissions=True)
		if store is not None:
			self.engine.quantities[item_code] = {self.store: store, self.supplier: supplier}
		return item_code

	def add(self, item_code: str, qty: int = 1, warehouse: str | None = None) -> dict:
		line = {"item_code": item_code, "qty": qty, **({"warehouse": warehouse} if warehouse else {})}
		# The items are sold by no published product: that rule has its own tests.
		with patch.object(cart_sdk, "validate_items_for_sale"):
			return cart_sdk.add_lines([line])

	def lines(self) -> list[tuple[str, str | None, int]]:
		return [(row.item_code, row.warehouse or None, row.qty) for row in get_session_cart().lines]

	# -- the cart ---------------------------------------------------------------------------------

	def test_without_a_source_the_shop_warehouse_sells_as_before(self):
		item = self.create_item()

		self.add(item, 4)

		self.assertEqual(self.lines(), [(item, None, 4)])
		with self.assertRaisesRegex(frappe.ValidationError, "out of stock"):
			self.add(item, 1)

	def test_the_products_stock_is_the_sum_of_its_sources(self):
		self.assertEqual(get_available_stock(self.item, self.store)["stock_qty"], 12)

	def test_a_line_takes_the_first_source_that_covers_it(self):
		self.add(self.item, 5)

		self.assertEqual(self.lines(), [(self.item, self.supplier, 5)])

	def test_two_sources_of_one_product_give_two_lines(self):
		self.add(self.item, 1)
		priced = self.add(self.item, 3, warehouse=self.supplier)

		self.assertEqual(self.lines(), [(self.item, self.store, 1), (self.item, self.supplier, 3)])
		self.assertEqual(
			[line["source_note"] for line in priced["lines"]],
			[
				f"Store · Delivery in about {STORE_DAYS} days",
				f"Supplier · Delivery in about {SUPPLIER_DAYS} days",
			],
		)
		self.assertEqual([line["quantity_available"] for line in priced["lines"]], [2, 10])

	def test_the_stores_own_stock_leaves_at_the_delay_the_product_page_promises(self):
		self.promise_delay("2 to 4 working days")
		self.add(self.item, 1)
		priced = self.add(self.item, 3, warehouse=self.supplier)

		self.assertEqual(
			[line["source_note"] for line in priced["lines"]],
			[
				"Store · Delivered to you in 2 to 4 working days",
				f"Supplier · Delivery in about {SUPPLIER_DAYS} days",
			],
		)

	def test_adding_again_grows_the_line_the_cart_holds(self):
		self.add(self.item, 1, warehouse=self.supplier)

		self.add(self.item, 1)

		self.assertEqual(self.lines(), [(self.item, self.supplier, 2)])

	def test_a_source_cannot_sell_more_than_it_holds(self):
		with self.assertRaisesRegex(frappe.ValidationError, "out of stock"):
			self.add(self.item, 3, warehouse=self.store)

		self.assertFalse(get_session_cart())

	def test_a_warehouse_the_product_is_not_sold_from_is_refused(self):
		other = self.create_item(store=1)

		with self.assertRaisesRegex(frappe.ValidationError, "Invalid stock source"):
			self.add(other, 1, warehouse=self.supplier)

	def test_a_stock_that_fell_caps_each_source_on_its_own(self):
		self.add(self.item, 2, warehouse=self.store)
		self.add(self.item, 6, warehouse=self.supplier)
		self.engine.quantities[self.item] = {self.store: 2, self.supplier: 4}

		cart = get_session_cart()
		cart.cap_at_stock()

		self.assertEqual(
			[(row.warehouse, row.qty) for row in cart.lines], [(self.store, 2), (self.supplier, 4)]
		)

	def test_the_order_takes_the_ordered_source_off_the_cart(self):
		self.add(self.item, 2, warehouse=self.store)
		self.add(self.item, 3, warehouse=self.supplier)

		remove_ordered_quantities(
			get_session_cart().name,
			[frappe._dict(item_code=self.item, qty=3, warehouse=self.supplier)],
		)

		self.assertEqual(self.lines(), [(self.item, self.store, 2)])

	# -- the order --------------------------------------------------------------------------------

	def test_each_quotation_line_is_sold_from_its_own_source(self):
		self.add(self.item, 1, warehouse=self.store)
		self.add(self.item, 3, warehouse=self.supplier)

		quotation = _generate_quotation_for_cart({}, defer_save=True)

		self.assertEqual(
			[(row.warehouse, row.qty) for row in quotation.items], [(self.store, 1), (self.supplier, 3)]
		)

	def test_the_lines_of_one_source_are_counted_together(self):
		lines = [
			{"variant": {"item_code": self.item}, "qty": qty, "warehouse": self.supplier} for qty in (6, 5)
		]

		self.assertEqual(
			get_stock_shortfalls(lines), ["ZZ Sourced Item (Supplier) - Requested: 11, In Stock: 10"]
		)

	def test_at_payment_a_source_does_not_sell_what_only_the_other_holds(self):
		"""The buyer reviewed the cart, then the store sold one: the supplier's ten do not fill the store's line."""
		self.add(self.item, 2, warehouse=self.store)
		self.add(self.item, 3, warehouse=self.supplier)
		quotation = _generate_quotation_for_cart({}, defer_save=True)
		self.validate_at_payment(quotation)

		self.engine.quantities[self.item] = {self.store: 1, self.supplier: 10}

		with self.assertRaisesRegex(
			frappe.ValidationError, r"ZZ Sourced Item \(Store\) - Requested: 2, In Stock: 1"
		):
			self.validate_at_payment(quotation)

	def test_units_moved_to_the_other_source_refresh_the_checkout(self):
		"""The total does not change: the checkout kept the old sources and payment refused a cart already mended."""
		self.add(self.item, 2, warehouse=self.store)
		self.add(self.item, 3, warehouse=self.supplier)
		quotation = _generate_quotation_for_cart({}, defer_save=True)
		quotation.set("__islocal", 0)
		self.assertFalse(cart_needs_refresh(quotation))

		cart = get_session_cart()
		cart.lines[0].qty, cart.lines[1].qty = 1, 4
		cart.save(ignore_permissions=True)

		self.assertTrue(cart_needs_refresh(quotation))

	def test_a_line_that_names_no_source_does_not_refresh_the_checkout_for_ever(self):
		self.add(self.create_item(), 1)
		quotation = _generate_quotation_for_cart({}, defer_save=True)
		quotation.set("__islocal", 0)

		self.assertTrue(quotation.items[0].warehouse)
		self.assertFalse(cart_needs_refresh(quotation))

	def test_a_gift_out_of_stock_does_not_hold_the_payment(self):
		self.add(self.item, 1, warehouse=self.store)
		quotation = _generate_quotation_for_cart({}, defer_save=True)
		gift = self.create_item(store=0)
		quotation.append("items", {"item_code": gift, "qty": 1, "warehouse": self.store, "is_free_item": 1})

		self.validate_at_payment(quotation)

	def validate_at_payment(self, quotation):
		# The items are sold by no published product: that rule has its own tests.
		with patch.object(payments, "validate_cart_market"):
			payments.validate_cart(quotation)

	def test_a_single_supplier_line_is_quoted_from_the_supplier(self):
		self.add(self.item, 5)

		quotation = _generate_quotation_for_cart({}, defer_save=True)

		self.assertEqual([(row.warehouse, row.qty) for row in quotation.items], [(self.supplier, 5)])

	def test_the_order_is_dated_by_its_slowest_source(self):
		order = frappe.new_doc("Sales Order")
		order.transaction_date = getdate()
		for warehouse in (self.store, self.supplier):
			order.append("items", {"warehouse": warehouse})

		set_delivery_date(order)

		self.assertEqual(
			[row.delivery_date for row in order.items],
			[add_days(getdate(), STORE_DAYS), add_days(getdate(), SUPPLIER_DAYS)],
		)
		self.assertEqual(order.delivery_date, add_days(getdate(), SUPPLIER_DAYS))

	# -- the product page -------------------------------------------------------------------------

	def test_the_product_page_offers_each_source(self):
		sizes = [
			{
				"item_code": self.item,
				"size": "One Size",
				"stock_detail": get_available_stock(self.item, self.store),
			}
		]
		variant = catalog_sdk.get_variants(catalog_sdk.MarketPrices.current(), sizes)[0]

		self.assertEqual(
			[
				(source["warehouse"], source["label"], source["quantity_available"], source["stock_note"])
				for source in variant["sources"]
			],
			[(self.store, "Store", 2, "2 in stock"), (self.supplier, "Supplier", 10, "10 in stock")],
		)
		self.assertEqual(variant["sources"][1]["delivery_note"], f"Delivery in about {SUPPLIER_DAYS} days")

	def test_a_product_of_one_source_offers_no_choice(self):
		item = self.create_item(store=3)
		sizes = [
			{"item_code": item, "size": "One Size", "stock_detail": get_available_stock(item, self.store)}
		]

		variant = catalog_sdk.get_variants(catalog_sdk.MarketPrices.current(), sizes)[0]

		self.assertNotIn("sources", variant)


@unittest.skipUnless("webshop" in frappe.get_installed_apps(), "the webshop is not installed")
class TestTheWebshopEngine(IntegrationTestCase):
	def test_the_engine_has_what_commera_reads(self):
		engine = frappe.get_module(sources.ENGINE)

		for name in (
			"is_enabled",
			"get_item_warehouse_sources",
			"get_source_for_warehouse",
			"get_source_label",
			"get_source_qty",
			"estimate_lead_days",
			"estimate_delivery_date",
		):
			with self.subTest(name=name):
				self.assertTrue(callable(getattr(engine, name, None)))
