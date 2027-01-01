# //// Neoffice — added file (no upstream equivalent): a used unit put on sale from the page of the new product is one piece,
# //// sold as it is said, and it leaves the lists once bought.

from unittest.mock import patch

import frappe
from frappe.utils import flt, today

from commera.api.admin.catalog import get_product
from commera.api.admin.orders import fulfil_order
from commera.api.admin.product_sheet import get_used_unit_choices, save_product_sheet, sell_used_unit
from commera.orders.serials import take_only_serials
from commera.patches import grant_commera_admin_serial_numbers
from commera.platform.compat import make_delivery_note
from commera.sdk import STORE_ORDER_TYPE, catalog
from commera.tests.shop_sheet_support import read, use_sheets
from commera.tests.test_admin_product_like_erp import MERCHANT
from commera.tests.test_admin_product_media import ProductMediaCase
from commera.tests.test_admin_product_sheet import COLOURS
from commera.webshop_catalog.sold_units import get_sold_items
from commera.webshop_catalog.used_units import describe_used_units, get_units_by_model

FOLLOWED = "enable_serial_and_batch_no_for_item"


class TestSellingAUsedUnit(ProductMediaCase):
	needs_webshop = False

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		use_sheets(cls)
		grant_commera_admin_serial_numbers.execute()
		frappe.db.commit()

	def setUp(self):
		super().setUp()
		self.follow_serial_numbers(1)

	def follow_serial_numbers(self, value: int):
		"""ERPNext 16 takes a serial number only where its stock settings say so; ERPNext 15 has no such setting."""
		if not frappe.get_meta("Stock Settings").has_field(FOLLOWED):
			return
		before = frappe.db.get_single_value("Stock Settings", FOLLOWED)
		self.addCleanup(frappe.db.set_single_value, "Stock Settings", FOLLOWED, before)
		frappe.db.set_single_value("Stock Settings", FOLLOWED, value)

	def sell(self, item_code, **kwargs):
		frappe.set_user(MERCHANT)
		asked = {"grade": "Very Good", "price": 89, "cost": 40, **kwargs}
		return sell_used_unit(item_code, **asked)

	def test_it_is_one_piece_described_by_the_new_product(self):
		item_code = self.online(price=149)
		save_product_sheet(
			item_code,
			{"short_description": "Grinds 60 g", "specifications": [{"label": "Bowl", "value": "Steel"}]},
		)
		cover, scratch = self.upload(2)
		self.add_photo(item_code, cover)

		unit = self.sell(
			item_code,
			defects=[{"text": "A scratch", "image": scratch}, {"text": "", "image": ""}],
			guarantee_months=12,
			contents=["Grinder", "Brush"],
		)

		self.assertEqual((unit["name"], unit["is_published"]), (f"{item_code}-O1", True))
		shown = self.shown(unit["name"])
		self.assertEqual((flt(shown["price"]), shown["images"][0]), (89, cover))
		self.assertEqual(shown["content"]["short_description"], "Grinds 60 g")
		specifications = {row["label"]: row["value"] for row in shown["content"]["specifications"]}
		self.assertEqual(specifications["Bowl"], "Steel")
		self.assertIn("Grinder, Brush", specifications.values())
		self.assertEqual(shown["variants"][0]["quantity_available"], 1)
		said = describe_used_units(shown, {"stock_display": "exact"})[unit["name"]]
		self.assertEqual((said["grade"], said["sold"], said["unique"]), ("Very Good", False, True))
		self.assertEqual(
			[(point["text"], point["image"]) for point in said["points"]], [("A scratch", scratch)]
		)
		self.assertIn("12", said["guarantee"])
		self.assertEqual(flt(said["new"]["price"]), 149)
		self.assertIn(unit["name"], get_units_by_model()[item_code])

	def test_the_next_one_has_its_own_reference(self):
		item_code = self.online()

		names = [self.sell(item_code)["name"], self.sell(item_code, grade="Fair", price=60)["name"]]

		self.assertEqual(names, [f"{item_code}-O1", f"{item_code}-O2"])

	def test_pressed_twice_it_is_made_once(self):
		item_code = self.online()
		key = frappe.generate_hash(length=20)

		self.assertEqual(self.sell(item_code, request_key=key), self.sell(item_code, request_key=key))
		self.assertFalse(frappe.db.exists("Item", f"{item_code}-O2"))

	def test_a_variant_is_named_and_the_product_alone_is_refused(self):
		item_code = self.online(options=COLOURS)
		variant = next(v for v in get_product(item_code)["variants"] if v["option"] == "Black")
		black = variant["sizes"][0]["item_code"]

		with self.assertRaises(frappe.ValidationError):
			self.sell(item_code)
		unit = self.sell(black)

		self.assertIn("(Black)", frappe.db.get_value("Item", unit["name"], "item_name"))
		self.assertEqual(read(unit["name"], "condition_of_item"), black)

	def test_without_a_text_of_the_shop_it_says_what_the_item_of_the_product_says(self):
		item_code = self.online(options=COLOURS)
		variant = next(v for v in get_product(item_code)["variants"] if v["option"] == "Black")
		frappe.db.set_value("Item", item_code, "description", "<p>Grinds sixty grams</p>")

		unit = self.sell(variant["sizes"][0]["item_code"])

		self.assertIn("Grinds sixty grams", get_product(unit["name"])["description"])

	def test_what_is_missing_is_said(self):
		item_code = self.online()

		for wrong in (
			{"grade": "Perfect"},
			{"price": 0},
			{"cost": 0},
			{"defects": [{"image": "/files/x.png"}]},
		):
			with self.assertRaises(frappe.ValidationError):
				self.sell(item_code, **wrong)
		self.assertFalse(frappe.db.exists("Item", f"{item_code}-O1"))
		unit = self.sell(item_code)
		with self.assertRaises(frappe.ValidationError):
			self.sell(unit["name"])

	def test_its_serial_number_goes_out_with_it(self):
		item_code = self.online()
		serial_no = f"MX-{frappe.generate_hash(length=8)}"

		unit = self.sell(item_code, serial_no=serial_no)["name"]

		self.assertEqual(frappe.db.get_value("Serial No", serial_no, "item_code"), unit)
		self.assertEqual(self.shown(unit)["variants"][0]["quantity_available"], 1)
		self.assertIn(unit, self.listed())
		self.deliver(unit)
		self.assertEqual(frappe.db.get_value("Serial No", serial_no, "status"), "Delivered")
		self.assertEqual(get_sold_items([unit]), {unit})
		self.assertNotIn(unit, self.listed())

	def test_a_site_that_follows_no_serial_number_is_not_asked_for_one(self):
		item_code = self.online()
		with patch("commera.stock_receipt.takes_serial_numbers", return_value=False):
			with self.assertRaisesRegex(frappe.ValidationError, "switched off"):
				self.sell(item_code, serial_no=f"MX-{frappe.generate_hash(length=8)}")
			self.assertFalse(frappe.db.exists("Item", f"{item_code}-O1"))
			self.assertTrue(self.sell(item_code)["is_published"])

	def test_the_window_asks_for_a_serial_number_only_where_the_stock_takes_one(self):
		if not frappe.get_meta("Stock Settings").has_field(FOLLOWED):
			return self.assertTrue(get_used_unit_choices()["serial_number"])
		for value in (0, 1):
			self.follow_serial_numbers(value)
			self.assertEqual(get_used_unit_choices()["serial_number"], bool(value))

	def test_a_serial_number_already_taken_names_the_product_that_has_it(self):
		taken = f"MX-{frappe.generate_hash(length=8)}"
		first, other = self.online(), self.online()
		self.sell(first, serial_no=taken)

		with self.assertRaisesRegex(frappe.ValidationError, frappe.db.get_value("Item", first, "item_name")):
			self.sell(other, serial_no=f" {taken} ")
		self.assertFalse(frappe.db.exists("Item", f"{other}-O1"))

	def listed(self) -> str:
		"""The second-hand units a visitor finds in the lists."""
		return str(catalog.list_products(condition="used", page_size=100, include_facets=False)["products"])

	def test_where_several_could_leave_none_is_chosen(self):
		item_code = self.sell(self.online(), serial_no=f"MX-{frappe.generate_hash(length=8)}")["name"]
		order = self.order(item_code)
		note = make_delivery_note(order)
		row = note.items[0]
		held = frappe.get_doc("Serial No", {"item_code": item_code})

		take_only_serials(note)
		self.assertEqual(row.serial_no, held.name)

		row.serial_no = None
		other = frappe.copy_doc(held)
		other.update({"name": f"{held.name}-2", "serial_no": f"{held.name}-2", "status": "Active"})
		other.db_insert()
		take_only_serials(note)
		self.assertFalse(row.serial_no)

	def deliver(self, item_code):
		"""As the shop's owner ships an order from the dashboard."""
		fulfil_order(self.order(item_code))

	def order(self, item_code) -> str:
		"""As a buyer leaves one in the shop."""
		warehouse = frappe.db.get_value("Bin", {"item_code": item_code}, "warehouse")
		company = frappe.db.get_value("Warehouse", warehouse, "company")
		frappe.set_user("Administrator")
		customer = frappe.new_doc("Customer")
		customer.update(
			{
				"customer_name": f"Like Erp Buyer {frappe.generate_hash(length=6)}",
				"customer_type": "Individual",
			}
		)
		customer.insert()
		order = frappe.new_doc("Sales Order")
		order.update(
			{
				"customer": customer.name,
				"company": company,
				"currency": frappe.db.get_value("Company", company, "default_currency"),
				"conversion_rate": 1,
				"delivery_date": today(),
				"order_type": STORE_ORDER_TYPE,
				"items": [{"item_code": item_code, "qty": 1, "rate": 89, "warehouse": warehouse}],
			}
		)
		order.insert()
		order.submit()
		frappe.set_user(MERCHANT)
		return order.name
