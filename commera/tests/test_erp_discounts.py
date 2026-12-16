# //// Neoffice — added file (no upstream equivalent). A shop discount IS the ERP's Pricing Rule and Coupon Code.
"""What the shop's "Discounts" screen saves is what the desk and the till read, and gives the same amount there."""

import contextlib

import frappe
from frappe.utils.data import add_days, flt, today

from commera.api.admin import discounts as admin_discounts
from commera.discounts.pricing import is_typed_at_the_desk, take_shop_coupon
from commera.tests import shop_discounts
from commera.tests.test_discount_codes import SHIRT_RATE, DiscountCodeTestCase

try:
	from frappe.tests.roles import as_role
except ImportError:  # upstream Frappe has no personas

	def as_role(persona: str):
		return contextlib.nullcontext()


class TestShopDiscountsAreTheErps(DiscountCodeTestCase):
	def setUp(self):
		super().setUp()
		sale_price_list = frappe.db.get_single_value("Commera Settings", "sale_price_list")
		self.addCleanup(self.set_sale_price_list, sale_price_list)
		self.set_sale_price_list(self.price_list)

	def set_sale_price_list(self, price_list: str):
		frappe.db.set_single_value("Commera Settings", "sale_price_list", price_list)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def save(self, **values) -> dict:
		draft = {
			"title": f"ZZ {frappe.generate_hash(length=6)}",
			"method": "Code",
			"discount_type": "Amount Off Order",
			"value_type": "Percentage",
			"value": 10,
			"code": f"zz{frappe.generate_hash(length=6)}",
			**values,
		}
		saved = admin_discounts.save_discount(draft)
		# A live rule would price every later cart and order of the class.
		self.addCleanup(shop_discounts.switch_off, saved["name"])
		return saved

	def get_coupon(self, code: str) -> frappe._dict | None:
		return frappe.db.get_value(
			"Coupon Code",
			{"coupon_code": code},
			["name", "pricing_rule", "maximum_use", "used"],
			as_dict=True,
		)

	def desk_order(self, lines: dict[str, int], coupon: str | None = None):
		company = frappe.db.get_single_value("Commera Settings", "company")
		order = frappe.new_doc("Sales Order")
		order.update(
			{
				"company": company,
				"customer": self.customer.name,
				"selling_price_list": self.price_list,
				"delivery_date": add_days(today(), 2),
				"coupon_code": coupon,
			}
		)
		for item_code, qty in lines.items():
			order.append("items", {"item_code": item_code, "qty": qty, "warehouse": self.warehouse})
		with as_role("sales_manager"):
			order.insert()
		return order

	def test_a_code_discount_saved_in_the_shop_is_a_pricing_rule_and_a_coupon(self):
		saved = self.save(code="zz-erp-order")

		rule = frappe.get_doc("Pricing Rule", saved["name"])
		self.assertEqual(
			(rule.apply_on, rule.selling, rule.coupon_code_based, flt(rule.discount_percentage)),
			("Transaction", 1, 1, 10.0),
		)
		self.assertEqual(self.get_coupon("ZZ-ERP-ORDER").pricing_rule, rule.name)
		self.assertFalse(frappe.db.exists("DocType", "Commera Discount"), "the engine beside the ERP is gone")

	def test_a_product_discount_saved_in_the_shop_is_a_rule_on_its_items(self):
		saved = self.save(
			method="Automatic",
			code=None,
			discount_type="Amount Off Products",
			applies_to="Specific Products",
			targets=[{"role": "Applies To", "target_type": "Item", "target": self.shirt}],
		)

		rule = frappe.get_doc("Pricing Rule", saved["name"])
		self.assertEqual((rule.apply_on, rule.coupon_code_based), ("Item Code", 0))
		self.assertEqual([row.item_code for row in rule.items], [self.shirt])

	def test_an_automatic_discount_of_the_shop_reaches_a_desk_order(self):
		self.save(
			method="Automatic",
			code=None,
			discount_type="Amount Off Products",
			applies_to="Specific Products",
			targets=[{"role": "Applies To", "target_type": "Item", "target": self.shirt}],
		)

		order = self.desk_order({self.shirt: 2})

		self.assertEqual(flt(self.get_line(order, self.shirt).rate), flt(SHIRT_RATE * 0.9))

	def test_the_cart_and_the_desk_give_the_same_amount_for_a_code(self):
		self.save(code="zz-same")
		coupon = self.get_coupon("ZZ-SAME")

		cart = self.create_quotation(
			{self.shirt: 2}, codes=["ZZ-SAME"]
		)  # role-check: ok the shop writes a shopper's cart itself
		order = self.desk_order({self.shirt: 2}, coupon=coupon.name)

		self.assertEqual(order.custom_discount_codes, "ZZ-SAME", "the desk's coupon joins the shop's codes")
		self.assertFalse(order.coupon_code, "the ERP's own engine does not apply it a second time")
		self.assertEqual(flt(cart.grand_total, 2), flt(order.grand_total, 2))
		self.assertEqual(flt(order.grand_total, 2), flt(SHIRT_RATE * 2 * 0.9, 2))

	def test_another_companys_order_is_not_priced_by_the_shop(self):
		shop = frappe.db.get_single_value(
			"Commera Settings", "company"
		) or frappe.defaults.get_global_default("company")
		order = frappe.new_doc("Sales Order")
		order.company = shop
		self.assertTrue(is_typed_at_the_desk(order))

		order.company = "ZZ Another Company"

		self.assertFalse(is_typed_at_the_desk(order), "the ERP's own rules stay inside their company")

	def test_a_till_sale_keeps_its_coupon_for_the_erp_to_count(self):
		self.save(code="zz-till")
		coupon = self.get_coupon("ZZ-TILL").name
		sale = frappe.new_doc("Sales Invoice")
		sale.update({"is_pos": 1, "coupon_code": coupon})

		take_shop_coupon(sale)

		self.assertEqual(sale.coupon_code, coupon)
		self.assertFalse(sale.get("custom_discount_codes"))

	def test_a_code_without_a_usage_limit_can_be_ordered(self):
		saved = self.save(code="zz-no-limit")

		order = self.desk_order({self.shirt: 1}, coupon=self.get_coupon("ZZ-NO-LIMIT").name)
		with as_role("sales_manager"):
			order.submit()

		self.assertEqual(order.docstatus, 1)
		self.assertEqual(shop_discounts.get_uses("ZZ-NO-LIMIT"), 1)
		self.assertEqual(shop_discounts.get_counters(saved["name"])[0], 1)

	def test_a_desk_order_counts_its_use_when_it_is_confirmed(self):  # role-check: ok shop's own cart
		self.save(code="zz-confirmed", usage_limit=1)

		order = self.desk_order({self.shirt: 1}, coupon=self.get_coupon("ZZ-CONFIRMED").name)
		self.assertEqual(shop_discounts.get_uses("ZZ-CONFIRMED"), 0)
		with as_role("sales_manager"):
			order.submit()

		self.assertEqual(shop_discounts.get_uses("ZZ-CONFIRMED"), 1)
		cart = self.create_quotation(
			{self.shirt: 1}, codes=["ZZ-CONFIRMED"]
		)  # role-check: ok the shop writes a shopper's cart itself
		self.assertEqual(flt(cart.net_total), flt(SHIRT_RATE), "a used-up code gives nothing")

	def test_the_shops_administrator_manages_discounts_on_the_erps_records(self):
		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": f"zz-shop-{frappe.generate_hash(length=8)}@example.com",
				"first_name": "ZZ Shop",
				"send_welcome_email": 0,
				"roles": [{"role": "Commera Admin"}],
			}
		).insert(ignore_permissions=True)
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user(user.name)

		saved = self.save(code="zz-by-role")
		listed = [row["name"] for row in admin_discounts.get_discounts(search="zz-by-role")["discounts"]]
		admin_discounts.delete_discount(saved["name"])

		self.assertEqual(listed, [saved["name"]])
		self.assertFalse(frappe.db.exists("Coupon Code", {"coupon_code": "ZZ-BY-ROLE"}))
