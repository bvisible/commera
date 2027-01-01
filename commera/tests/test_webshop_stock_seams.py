# //// Neoffice — added file (no upstream equivalent)

# The stock seams of the webshop migration: what Commera showed as one warehouse's quantity, now a group's sum,
# in the sales unit, without expired batches, and orderable on backorder.

import frappe
from erpnext.stock.utils import get_or_make_bin
from frappe.utils import add_days, today

from commera.catalog.stock import get_available_stocks
from commera.tests.shop_sheet_support import use_sheets
from commera.tests.webshop_catalog_support import IsolatedOnboarding
from commera.webshop_catalog import shop_sheet

BATCHES_ON = "enable_serial_and_batch_no_for_item"


class StockSeamCase(IsolatedOnboarding):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		use_sheets(cls)

	def setUp(self):
		super().setUp()
		self.company = frappe.db.get_value("Warehouse", self.warehouse, "company")
		self.item = self.make_plain_item()

	def make_warehouse(self, label, parent=None, is_group=0):
		warehouse = frappe.new_doc("Warehouse")
		warehouse.warehouse_name = f"ZZ Seam {label} {self.suffix}"
		warehouse.company = self.company
		warehouse.is_group = is_group
		if parent:
			warehouse.parent_warehouse = parent
		warehouse.insert()
		return warehouse.name

	def set_bin(self, item_code, warehouse, actual, reserved=0):
		bin_name = get_or_make_bin(item_code, warehouse)
		frappe.db.set_value("Bin", bin_name, {"actual_qty": actual, "reserved_qty": reserved})

	def get_stock(self, warehouse, item_code=None):
		return get_available_stocks([item_code or self.item], warehouse)[item_code or self.item]


class TestGroupWarehouse(StockSeamCase):
	def make_group(self):
		group = self.make_warehouse("Group", is_group=1)
		return group, self.make_warehouse("Left", group), self.make_warehouse("Right", group)

	def test_a_group_warehouse_is_the_sum_of_its_leaves(self):
		group, left, right = self.make_group()
		self.set_bin(self.item, left, 5)
		self.set_bin(self.item, right, 7)

		stock = self.get_stock(group)

		self.assertEqual(stock["stock_qty"], 12)
		self.assertEqual(stock["in_stock"], 1)

	def test_each_leaf_loses_its_own_reservations_before_the_sum(self):
		group, left, right = self.make_group()
		self.set_bin(self.item, left, 10, reserved=3)
		self.set_bin(self.item, right, 4)

		self.assertEqual(self.get_stock(group)["stock_qty"], 11)

	def test_a_leaf_in_debt_does_not_eat_the_others(self):
		group, left, right = self.make_group()
		self.set_bin(self.item, left, -2)
		self.set_bin(self.item, right, 5)

		self.assertEqual(self.get_stock(group)["stock_qty"], 5)

	def test_groups_inside_groups_are_summed_through(self):
		group, left, _right = self.make_group()
		sub = self.make_warehouse("Sub", group, is_group=1)
		deep = self.make_warehouse("Deep", sub)
		self.set_bin(self.item, left, 1)
		self.set_bin(self.item, deep, 2)

		self.assertEqual(self.get_stock(group)["stock_qty"], 3)

	def test_a_group_with_no_stock_is_out_of_stock(self):
		group, _left, _right = self.make_group()

		stock = self.get_stock(group)

		self.assertEqual((stock["stock_qty"], stock["in_stock"]), (0, 0))

	def test_a_leaf_warehouse_reads_its_own_stock_less_its_reservations(self):
		self.set_bin(self.item, self.warehouse, 9, reserved=2)

		self.assertEqual(self.get_stock(self.warehouse)["stock_qty"], 7)

	def test_an_item_not_kept_in_stock_stays_unlimited_in_a_group(self):
		group, _left, _right = self.make_group()
		service = self.make_plain_item()
		frappe.db.set_value("Item", service, "is_stock_item", 0)

		stock = self.get_stock(group, service)

		self.assertEqual((stock["unlimited"], stock["in_stock"]), (1, 1))


class TestSalesUnit(StockSeamCase):
	def make_boxed_item(self):
		frappe.get_doc({"doctype": "UOM", "uom_name": f"ZZ Box {self.suffix}"}).insert(
			ignore_if_duplicate=True
		)
		self.box = f"ZZ Box {self.suffix}"
		item = frappe.get_doc("Item", self.item)
		if not [row for row in item.uoms if row.uom == item.stock_uom]:
			item.append("uoms", {"uom": item.stock_uom, "conversion_factor": 1})
		item.append("uoms", {"uom": self.box, "conversion_factor": 12})
		item.sales_uom = self.box
		item.save()

	def test_stock_is_in_the_sales_unit(self):
		self.make_boxed_item()
		self.set_bin(self.item, self.warehouse, 36)

		self.assertEqual(self.get_stock(self.warehouse)["stock_qty"], 3)

	def test_a_part_of_a_box_is_no_box(self):
		self.make_boxed_item()
		self.set_bin(self.item, self.warehouse, 18)
		self.assertEqual(self.get_stock(self.warehouse)["stock_qty"], 1)

		self.set_bin(self.item, self.warehouse, 5)
		stock = self.get_stock(self.warehouse)
		self.assertEqual((stock["stock_qty"], stock["in_stock"]), (0, 0))

	def test_an_item_sold_in_its_stock_unit_is_unchanged(self):
		self.set_bin(self.item, self.warehouse, 8)

		self.assertEqual(self.get_stock(self.warehouse)["stock_qty"], 8)

	def test_a_sales_unit_with_no_conversion_row_counts_one_for_one(self):
		frappe.get_doc({"doctype": "UOM", "uom_name": f"ZZ Pack {self.suffix}"}).insert(
			ignore_if_duplicate=True
		)
		frappe.db.set_value("Item", self.item, "sales_uom", f"ZZ Pack {self.suffix}")
		self.set_bin(self.item, self.warehouse, 8)

		self.assertEqual(self.get_stock(self.warehouse)["stock_qty"], 8)


class TestExpiredBatches(StockSeamCase):
	def make_batches(self):
		frappe.db.set_value(
			"Item", self.item, {"has_batch_no": 1, "has_expiry_date": 1, "create_new_batch": 0}
		)
		# ERPNext 16 asks for the switch of the site first.
		if frappe.get_meta("Stock Settings").has_field(BATCHES_ON):
			frappe.db.set_single_value("Stock Settings", BATCHES_ON, 1)
		self.fresh = self.make_batch("FRESH", add_days(today(), 30))
		self.expired = self.make_batch("OLD", add_days(today(), -2))

	def make_batch(self, label, expiry):
		batch = frappe.get_doc(
			{
				"doctype": "Batch",
				"item": self.item,
				"batch_id": f"ZZ-{label}-{self.suffix}",
				"manufacturing_date": add_days(today(), -60),
				"expiry_date": expiry,
			}
		)
		batch.insert()
		return batch.name

	def put_batch_stock(self, batch, qty):
		from erpnext.stock.doctype.stock_entry.stock_entry_utils import make_stock_entry

		make_stock_entry(
			item_code=self.item, qty=qty, target=self.warehouse, batch_no=batch, rate=1, company=self.company
		)

	# role-check: ok the stock receipt is scenery, the act under test is a shopper reading the stock
	def test_an_expired_batch_is_taken_out(self):
		self.make_batches()
		self.put_batch_stock(self.fresh, 4)
		self.put_batch_stock(self.expired, 6)

		self.assertEqual(self.get_stock(self.warehouse)["stock_qty"], 4)

	# role-check: ok the stock receipt is scenery, the act under test is a shopper reading the stock
	def test_reading_the_stock_leaves_the_shoppers_request_as_it_was(self):
		# ERPNext's batch quantities need Administrator: the switch must not lose what the request holds.
		for has_batches in (False, True):
			with self.subTest(has_batches=has_batches):
				if has_batches:
					self.make_batches()
					self.put_batch_stock(self.expired, 6)
				user, sid = frappe.session.user, frappe.session.sid
				frappe.local.form_dict = frappe._dict(search="chair")
				frappe.session.sid = "shopper-session"
				self.addCleanup(setattr, frappe.session, "sid", sid)

				self.get_stock(self.warehouse)

				self.assertEqual(frappe.session.user, user)
				self.assertEqual(frappe.session.sid, "shopper-session")
				self.assertEqual(frappe.local.form_dict.get("search"), "chair")

	def test_a_batch_that_expires_today_is_taken_out(self):
		self.make_batches()
		frappe.db.set_value("Batch", self.fresh, "expiry_date", today())
		self.put_batch_stock(self.fresh, 4)

		self.assertEqual(self.get_stock(self.warehouse)["stock_qty"], 0)

	def test_an_item_with_no_batches_is_unchanged(self):
		self.set_bin(self.item, self.warehouse, 5)

		self.assertEqual(self.get_stock(self.warehouse)["stock_qty"], 5)

	def test_the_quantity_never_goes_below_zero(self):
		self.make_batches()
		self.put_batch_stock(self.expired, 6)
		frappe.db.set_value("Bin", get_or_make_bin(self.item, self.warehouse), "actual_qty", 2)

		self.assertEqual(self.get_stock(self.warehouse)["stock_qty"], 0)


class TestBackorder(StockSeamCase):
	def test_a_flagged_item_can_be_ordered_beyond_its_stock(self):
		shop_sheet.write_item(self.item, {"on_backorder": 1})
		self.set_bin(self.item, self.warehouse, 2)

		stock = self.get_stock(self.warehouse)

		self.assertEqual((stock["in_stock"], stock["unlimited"], stock["backorder"]), (1, 1, 1))
		self.assertEqual(stock["stock_qty"], 2)

	def test_an_item_not_flagged_is_unchanged(self):
		stock = self.get_stock(self.warehouse)

		self.assertEqual((stock["in_stock"], stock["unlimited"]), (0, 0))
		self.assertFalse(stock.get("backorder"))

	def test_the_shop_setting_lets_every_item_be_ordered_out_of_stock(self):
		frappe.db.set_value("Commera Settings", None, "custom_allow_items_not_in_stock", 1)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

		stock = self.get_stock(self.warehouse)

		self.assertEqual((stock["in_stock"], stock["unlimited"], stock["backorder"]), (1, 1, 1))

	def test_the_cart_accepts_a_quantity_beyond_the_stock_of_a_flagged_item(self):
		from commera.checkout.stock import get_stock_shortfalls

		shop_sheet.write_item(self.item, {"on_backorder": 1})
		lines = [{"variant": {"item_code": self.item}, "qty": 5, "item": {"display_name": self.item}}]

		self.assertEqual(get_stock_shortfalls(lines), [])


class TestBackorderOnThePage(StockSeamCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_value("Style Attribute Variant", self.variant.name, "is_published", 1)
		self.first, self.second = self.size_item_codes
		self.set_price(self.first, 10)
		self.set_price(self.second, 10)
		self.set_bin(self.second, self.warehouse, 4)

	def get_variants(self):
		from commera.sdk import catalog

		product = catalog.get_product(self.variant.route)
		return product, {variant["id"]: variant for variant in product["variants"]}

	def test_a_flagged_size_out_of_stock_is_orderable_and_says_backorder(self):
		shop_sheet.write_item(self.first, {"on_backorder": 1})

		product, variants = self.get_variants()

		self.assertTrue(variants[self.first]["available"])
		self.assertTrue(variants[self.first]["backorder"])
		self.assertTrue(product["backorder"])

	def test_a_flagged_size_with_stock_is_sold_as_usual(self):
		shop_sheet.write_item(self.second, {"on_backorder": 1})

		product, variants = self.get_variants()

		self.assertNotIn("backorder", variants[self.second])
		self.assertNotIn("backorder", product)
