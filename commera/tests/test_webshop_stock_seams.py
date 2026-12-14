# //// Neoffice — added file (no upstream equivalent)

# The stock seams of the webshop migration: what Commera showed as one warehouse's quantity, now a group's sum,
# in the sales unit, without expired batches, and orderable on backorder. Each is off without its key.

import frappe
from erpnext.stock.utils import get_or_make_bin
from frappe.utils import add_days, today

from commera.tests.webshop_catalog_support import IsolatedOnboarding, keys_on
from commera.utils import get_available_stocks
from commera.webshop_catalog.fields import install_fields


class StockSeamCase(IsolatedOnboarding):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		install_fields("backorder")
		frappe.db.commit()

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

	def test_without_the_key_a_group_warehouse_holds_nothing(self):
		group, left, right = self.make_group()
		self.set_bin(self.item, left, 5)
		self.set_bin(self.item, right, 7)

		self.assertEqual(self.get_stock(group)["stock_qty"], 0)

	def test_with_the_key_a_group_warehouse_is_the_sum_of_its_leaves(self):
		group, left, right = self.make_group()
		self.set_bin(self.item, left, 5)
		self.set_bin(self.item, right, 7)

		with keys_on("stock_group"):
			stock = self.get_stock(group)

		self.assertEqual(stock["stock_qty"], 12)
		self.assertEqual(stock["in_stock"], 1)

	def test_each_leaf_loses_its_own_reservations_before_the_sum(self):
		group, left, right = self.make_group()
		self.set_bin(self.item, left, 10, reserved=3)
		self.set_bin(self.item, right, 4)

		with keys_on("stock_group"):
			self.assertEqual(self.get_stock(group)["stock_qty"], 11)

	def test_a_leaf_in_debt_does_not_eat_the_others(self):
		group, left, right = self.make_group()
		self.set_bin(self.item, left, -2)
		self.set_bin(self.item, right, 5)

		with keys_on("stock_group"):
			self.assertEqual(self.get_stock(group)["stock_qty"], 5)

	def test_groups_inside_groups_are_summed_through(self):
		group, left, _right = self.make_group()
		sub = self.make_warehouse("Sub", group, is_group=1)
		deep = self.make_warehouse("Deep", sub)
		self.set_bin(self.item, left, 1)
		self.set_bin(self.item, deep, 2)

		with keys_on("stock_group"):
			self.assertEqual(self.get_stock(group)["stock_qty"], 3)

	def test_a_group_with_no_stock_is_out_of_stock(self):
		group, _left, _right = self.make_group()

		with keys_on("stock_group"):
			stock = self.get_stock(group)

		self.assertEqual((stock["stock_qty"], stock["in_stock"]), (0, 0))

	def test_a_leaf_warehouse_reads_the_same_with_the_key_on(self):
		self.set_bin(self.item, self.warehouse, 9, reserved=2)
		before = self.get_stock(self.warehouse)

		with keys_on("stock_group"):
			after = self.get_stock(self.warehouse)

		self.assertEqual(after, before)
		self.assertEqual(after["stock_qty"], 7)

	def test_an_item_not_kept_in_stock_stays_unlimited_in_a_group(self):
		group, _left, _right = self.make_group()
		service = self.make_plain_item()
		frappe.db.set_value("Item", service, "is_stock_item", 0)

		with keys_on("stock_group"):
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

	def test_without_the_key_stock_is_in_the_stock_unit(self):
		self.make_boxed_item()
		self.set_bin(self.item, self.warehouse, 36)

		self.assertEqual(self.get_stock(self.warehouse)["stock_qty"], 36)

	def test_with_the_key_stock_is_in_the_sales_unit(self):
		self.make_boxed_item()
		self.set_bin(self.item, self.warehouse, 36)

		with keys_on("stock_uom_factor"):
			self.assertEqual(self.get_stock(self.warehouse)["stock_qty"], 3)

	def test_a_part_of_a_box_is_kept_as_a_fraction(self):
		self.make_boxed_item()
		self.set_bin(self.item, self.warehouse, 18)

		with keys_on("stock_uom_factor"):
			self.assertEqual(self.get_stock(self.warehouse)["stock_qty"], 1.5)

	def test_an_item_sold_in_its_stock_unit_is_unchanged(self):
		self.set_bin(self.item, self.warehouse, 8)

		with keys_on("stock_uom_factor"):
			self.assertEqual(self.get_stock(self.warehouse)["stock_qty"], 8)

	def test_a_sales_unit_with_no_conversion_row_counts_one_for_one(self):
		frappe.get_doc({"doctype": "UOM", "uom_name": f"ZZ Pack {self.suffix}"}).insert(
			ignore_if_duplicate=True
		)
		frappe.db.set_value("Item", self.item, "sales_uom", f"ZZ Pack {self.suffix}")
		self.set_bin(self.item, self.warehouse, 8)

		with keys_on("stock_uom_factor"):
			self.assertEqual(self.get_stock(self.warehouse)["stock_qty"], 8)


class TestExpiredBatches(StockSeamCase):
	def make_batches(self):
		frappe.db.set_value(
			"Item", self.item, {"has_batch_no": 1, "has_expiry_date": 1, "create_new_batch": 0}
		)
		self.fresh = self.make_batch("FRESH", add_days(today(), 30))
		self.expired = self.make_batch("OLD", add_days(today(), -2))

	def make_batch(self, label, expiry):
		batch = frappe.get_doc(
			{
				"doctype": "Batch",
				"item": self.item,
				"batch_id": f"ZZ-{label}-{self.suffix}",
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

	def test_without_the_key_an_expired_batch_still_counts(self):
		self.make_batches()
		self.put_batch_stock(self.fresh, 4)
		self.put_batch_stock(self.expired, 6)

		self.assertEqual(self.get_stock(self.warehouse)["stock_qty"], 10)

	def test_with_the_key_an_expired_batch_is_taken_out(self):
		self.make_batches()
		self.put_batch_stock(self.fresh, 4)
		self.put_batch_stock(self.expired, 6)

		with keys_on("stock_expired_batches"):
			self.assertEqual(self.get_stock(self.warehouse)["stock_qty"], 4)

	def test_a_batch_that_expires_today_is_taken_out(self):
		self.make_batches()
		frappe.db.set_value("Batch", self.fresh, "expiry_date", today())
		self.put_batch_stock(self.fresh, 4)

		with keys_on("stock_expired_batches"):
			self.assertEqual(self.get_stock(self.warehouse)["stock_qty"], 0)

	def test_an_item_with_no_batches_is_unchanged(self):
		self.set_bin(self.item, self.warehouse, 5)

		with keys_on("stock_expired_batches"):
			self.assertEqual(self.get_stock(self.warehouse)["stock_qty"], 5)

	def test_the_quantity_never_goes_below_zero(self):
		self.make_batches()
		self.put_batch_stock(self.expired, 6)
		frappe.db.set_value("Bin", get_or_make_bin(self.item, self.warehouse), "actual_qty", 2)

		with keys_on("stock_expired_batches"):
			self.assertEqual(self.get_stock(self.warehouse)["stock_qty"], 0)


class TestBackorder(StockSeamCase):
	def test_without_the_key_a_flagged_item_out_of_stock_is_out_of_stock(self):
		frappe.db.set_value("Item", self.item, "custom_on_backorder", 1)

		stock = self.get_stock(self.warehouse)

		self.assertEqual((stock["in_stock"], stock["unlimited"]), (0, 0))
		self.assertNotIn("backorder", stock)

	def test_with_the_key_a_flagged_item_can_be_ordered_beyond_its_stock(self):
		frappe.db.set_value("Item", self.item, "custom_on_backorder", 1)
		self.set_bin(self.item, self.warehouse, 2)

		with keys_on("backorder"):
			stock = self.get_stock(self.warehouse)

		self.assertEqual((stock["in_stock"], stock["unlimited"], stock["backorder"]), (1, 1, 1))
		self.assertEqual(stock["stock_qty"], 2)

	def test_an_item_not_flagged_is_unchanged(self):
		with keys_on("backorder"):
			stock = self.get_stock(self.warehouse)

		self.assertEqual((stock["in_stock"], stock["unlimited"]), (0, 0))
		self.assertFalse(stock.get("backorder"))

	def test_the_shop_setting_lets_every_item_be_ordered_out_of_stock(self):
		frappe.db.set_value("Commera Settings", None, "custom_allow_items_not_in_stock", 1)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

		with keys_on("backorder"):
			stock = self.get_stock(self.warehouse)
		key_off = self.get_stock(self.warehouse)

		self.assertEqual((stock["in_stock"], stock["unlimited"], stock["backorder"]), (1, 1, 1))
		self.assertEqual((key_off["in_stock"], key_off["unlimited"]), (0, 0))

	def test_the_cart_accepts_a_quantity_beyond_the_stock_of_a_flagged_item(self):
		from commera.api.cart import get_stock_shortfalls

		frappe.db.set_value("Item", self.item, "custom_on_backorder", 1)
		lines = [{"variant": {"item_code": self.item}, "qty": 5, "item": {"display_name": self.item}}]

		self.assertEqual(len(get_stock_shortfalls(lines)), 1)
		with keys_on("backorder"):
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
		frappe.db.set_value("Item", self.first, "custom_on_backorder", 1)

		with keys_on("backorder"):
			product, variants = self.get_variants()

		self.assertTrue(variants[self.first]["available"])
		self.assertTrue(variants[self.first]["backorder"])
		self.assertTrue(product["backorder"])

	def test_a_flagged_size_with_stock_is_sold_as_usual(self):
		frappe.db.set_value("Item", self.second, "custom_on_backorder", 1)

		with keys_on("backorder"):
			product, variants = self.get_variants()

		self.assertNotIn("backorder", variants[self.second])
		self.assertNotIn("backorder", product)

	def test_without_the_key_an_empty_size_stays_sold_out(self):
		frappe.db.set_value("Item", self.first, "custom_on_backorder", 1)

		product, variants = self.get_variants()

		self.assertFalse(variants[self.first]["available"])
		self.assertNotIn("backorder", variants[self.first])
		self.assertNotIn("backorder", product)
