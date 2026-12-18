# //// Neoffice — added file (no upstream equivalent). A shop discount IS the ERP's Pricing Rule and Coupon Code.
"""What the shop's "Discounts" screen saves is what the desk and the till read, and gives the same amount there."""

import frappe
from frappe.utils.data import add_days, flt, today

from commera.api.admin import discounts as admin_discounts
from commera.cart_charges import get_order_charge_lines
from commera.discounts.pricing import is_typed_at_the_desk, take_shop_coupon
from commera.notifications import get_order_totals
from commera.tests import shop_discounts
from commera.tests.test_discount_codes import SHIRT_RATE, DiscountCodeTestCase, as_role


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

	def shop_administrator(self) -> str:
		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": f"zz-shop-{frappe.generate_hash(length=8)}@example.com",
				"first_name": "ZZ Shop",
				"send_welcome_email": 0,
				"roles": [{"role": "Commera Admin"}],
			}
		).insert(ignore_permissions=True)
		return user.name

	def erp_rule(self) -> str:
		rule = frappe.get_doc(
			{
				"doctype": "Pricing Rule",
				"title": f"ZZ ERP {frappe.generate_hash(length=8)}",
				"apply_on": "Transaction",
				"selling": 1,
				"company": frappe.db.get_single_value("Commera Settings", "company")
				or frappe.defaults.get_global_default("company"),
				"price_or_product_discount": "Price",
				"rate_or_discount": "Discount Amount",
				"discount_amount": 1,
				"coupon_code_based": 1,
				"disable": 1,
			}
		).insert(ignore_permissions=True)
		return rule.name

	def gift_card(self, rule: str):
		card = frappe.get_doc(
			{
				"doctype": "Coupon Code",
				"coupon_name": f"ZZ Card {frappe.generate_hash(length=8)}",
				"coupon_code": f"ZZGC{frappe.generate_hash(length=8)}".upper(),
				"coupon_type": "Gift Card",
				"customer": self.customer.name,
				"pricing_rule": rule,
			}
		)
		card.flags.ignore_validate = True
		return card.insert(ignore_permissions=True)

	def test_the_shops_administrator_reaches_the_shops_records_and_no_other(self):
		saved = self.save(code="zz-mine")
		rule = self.erp_rule()
		card = self.gift_card(rule)
		user = self.shop_administrator()
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user(user)

		codes = frappe.get_list("Coupon Code", pluck="name", limit_page_length=0)
		rules = frappe.get_list("Pricing Rule", pluck="name", limit_page_length=0)

		self.assertNotIn(card.name, codes, "a gift card is money: its code stays out of reach")
		self.assertNotIn(rule, rules)
		self.assertIn(saved["name"], rules)
		self.assertIn(self.get_coupon("ZZ-MINE").name, codes)
		for ptype in ("read", "write", "delete"):
			self.assertFalse(frappe.has_permission("Coupon Code", ptype, doc=card.name), ptype)
			self.assertFalse(frappe.has_permission("Pricing Rule", ptype, doc=rule), ptype)
		minted = shop_discounts.desk_coupon(f"ZZMINT{frappe.generate_hash(length=6)}", saved["name"])
		minted.update({"coupon_type": "Gift Card", "customer": self.customer.name})
		with self.assertRaises(frappe.PermissionError):
			minted.insert()
		taken = frappe.get_doc("Pricing Rule", rule)
		taken.custom_applied_by_shop = 1
		with self.assertRaises(frappe.PermissionError):
			taken.save()

	def test_a_free_delivery_discount_takes_nothing_off_the_rules_own_value(self):
		saved = self.save(code="zz-free", discount_type="Free Shipping", value=10, shipping_percentage=100)

		rule = frappe.get_doc("Pricing Rule", saved["name"])

		self.assertEqual(
			(flt(rule.discount_percentage), flt(rule.discount_amount)),
			(0.0, 0.0),
			"the till reads the rule's value: a free delivery takes nothing off the articles",
		)

	def test_a_discount_that_gives_nothing_is_refused(self):
		for value in (0, "abc"):
			with self.assertRaises(frappe.ValidationError):
				self.save(code=f"zz{frappe.generate_hash(length=6)}", value=value)
		with self.assertRaises(frappe.ValidationError) as refused:
			self.save(code="zz<x>")
		self.assertNotIsInstance(refused.exception, frappe.NameError)

	def test_a_code_carries_its_discounts_dates_and_customer(self):
		saved = self.save(
			code="zz-terms",
			starts_on=add_days(today(), -5),
			ends_on=add_days(today(), 5),
			eligibility="Specific Customers",
			customers=[{"customer": self.customer.name}],
		)

		def terms():
			return frappe.db.get_value(
				"Coupon Code", {"coupon_code": "ZZ-TERMS"}, ["valid_from", "valid_upto", "customer"]
			)

		self.assertEqual(
			tuple(map(str, terms())),
			(str(add_days(today(), -5)), str(add_days(today(), 5)), self.customer.name),
		)
		shop_discounts.change(
			saved["name"], ends_on=add_days(today(), 9), eligibility="Everyone", customers=[]
		)
		self.assertEqual((str(terms()[1]), terms()[2]), (str(add_days(today(), 9)), None))
		shop_discounts.change(saved["name"], enabled=0)
		self.assertLess(str(terms()[1]), today(), "a switched-off discount's code is refused at the till too")

	def direct_invoice(self, code: str):
		invoice = frappe.new_doc("Sales Invoice")
		invoice.update(
			{
				"company": frappe.db.get_single_value("Commera Settings", "company"),
				"customer": self.customer.name,
				"selling_price_list": self.price_list,
				"due_date": add_days(today(), 10),
				"coupon_code": self.get_coupon(code).name,
			}
		)
		invoice.append("items", {"item_code": self.shirt, "qty": 1, "warehouse": self.warehouse})
		with as_role("accountant"):
			invoice.insert()
			invoice.submit()
		return invoice

	def test_an_invoice_made_straight_at_the_desk_counts_the_use(self):
		saved = self.save(code="zz-invoiced", usage_limit=1)

		first = self.direct_invoice("ZZ-INVOICED")

		self.assertEqual(flt(first.net_total), flt(SHIRT_RATE * 0.9))
		self.assertEqual(shop_discounts.get_uses("ZZ-INVOICED"), 1)
		self.assertEqual(shop_discounts.get_counters(saved["name"])[0], 1)
		second = self.direct_invoice("ZZ-INVOICED")
		self.assertEqual(flt(second.net_total), flt(SHIRT_RATE), "the limit holds on invoices too")

	def test_a_cancelled_desk_invoice_gives_its_use_back(self):
		saved = self.save(code="zz-cancelled", usage_limit=1)
		invoice = self.direct_invoice("ZZ-CANCELLED")

		with as_role("head_accountant"):  # cancelling a booked invoice is the head accountant's
			invoice.cancel()

		self.assertEqual(shop_discounts.get_uses("ZZ-CANCELLED"), 0)
		self.assertEqual(shop_discounts.get_counters(saved["name"]), (0, 0, 0))
		again = self.direct_invoice("ZZ-CANCELLED")
		self.assertEqual(flt(again.net_total), flt(SHIRT_RATE * 0.9))

	def test_a_code_the_desk_cannot_use_says_why(self):
		self.save(code="zz-late", ends_on=add_days(today(), -1), starts_on=add_days(today(), -9))
		frappe.clear_messages()

		order = self.desk_order({self.shirt: 1}, coupon=self.get_coupon("ZZ-LATE").name)

		said = " ".join(str(message.get("message")) for message in frappe.get_message_log())
		self.assertIn("ZZ-LATE", said, "a refused code is not dropped in silence")
		self.assertFalse(order.custom_discount_codes)

	# role-check: ok the shop writes a shopper's cart itself, and the screen's delete is the act
	def test_a_discount_in_an_open_cart_can_still_be_deleted(self):
		saved = self.save(code="zz-in-cart")
		cart = self.create_quotation({self.shirt: 1}, codes=["ZZ-IN-CART"])
		self.assertLess(flt(cart.grand_total), flt(SHIRT_RATE))

		admin_discounts.delete_discount(saved["name"])

		cart.reload()
		self.assertEqual(flt(cart.grand_total), flt(SHIRT_RATE), "the cart is priced again without it")

	def test_an_order_page_reads_the_vat_after_the_discount(self):
		company = frappe.db.get_single_value("Commera Settings", "company")
		self.save(code="zz-vat-page")
		order = self.desk_order({self.shirt: 1}, coupon=self.get_coupon("ZZ-VAT-PAGE").name)
		order.append(
			"taxes",
			{
				"charge_type": "On Net Total",
				"description": "VAT 8.1% included",
				"account_head": frappe.db.get_value(
					"Account",
					{"company": company, "root_type": "Liability", "account_type": "", "is_group": 0},
				),
				"rate": 8.1,
				"included_in_print_rate": 1,
			},
		)
		with as_role("sales_manager"):
			order.save()

		shown = get_order_charge_lines(order.name, order.shipping_rule)["taxes"]

		self.assertEqual([row["amount"] for row in shown], [flt(flt(order.grand_total) * 8.1 / 108.1, 2)])

	def test_the_confirmation_reads_the_vat_after_the_discount(self):
		tax = frappe._dict(
			charge_type="On Net Total",
			tax_amount=8.1,
			tax_amount_after_discount_amount=7.29,
			included_in_print_rate=1,
			description="VAT 8.1%",
			account_head="VAT",
		)
		order = frappe._dict(taxes=[tax], items=[], doctype="Sales Order", discount_amount=0)

		totals = get_order_totals(order, [{"amount": 90}], 90)

		self.assertEqual([row["amount"] for row in totals["included_taxes"]], [7.29])
