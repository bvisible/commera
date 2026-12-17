# //// Neoffice — added file (no upstream equivalent). The till prices a sale with the shop's own discount code: what the
# //// provider gives pos_next is what the web cart and the desk give, and its limits hold.
"""A shop discount gives the same amount at the till as in the web cart and at the desk, and keeps its limits there."""

import contextlib
from unittest.mock import patch

import frappe
from frappe.utils.data import add_days, flt, today

from commera.discounts.till import get_provider
from commera.tests import shop_discounts
from commera.tests.test_discount_codes import CAP_RATE, SHIRT_RATE, DiscountCodeTestCase, as_role


class TestTillDiscounts(DiscountCodeTestCase):
	def setUp(self):
		super().setUp()
		sale_price_list = frappe.db.get_single_value("Commera Settings", "sale_price_list")
		self.addCleanup(self.set_sale_price_list, sale_price_list)
		self.set_sale_price_list(self.price_list)
		self.till = get_provider()
		self.set_aside_the_legacy_shop_check()

	def set_aside_the_legacy_shop_check(self):
		"""Where the legacy shop app (webshop) is installed beside Commera, its hook refuses a shopping-cart quotation whose items have no Website
		Item; the web cart this test compares the till with is not that shop's. The CI installs Commera alone: there is nothing to set aside."""
		try:
			from webshop.webshop.crud_events.quotation import validate_shopping_cart_items as legacy
		except ImportError:
			return
		patcher = patch.object(legacy, "execute")
		patcher.start()
		self.addCleanup(patcher.stop)

	def set_sale_price_list(self, price_list: str):
		frappe.db.set_single_value("Commera Settings", "sale_price_list", price_list)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def a_shoppers_cart(self, lines: dict[str, int], codes=()):
		return self.create_quotation(lines, codes=codes)  # role-check: ok the shop writes the cart

	def cart(
		self, lines: dict[str, int], codes=(), customer=None, offer_rates: dict[str, float] | None = None
	):
		"""What the till sends: its lines (the unit rate is what the ERP's offers left), the codes typed, who buys.

		`customer` is a Customer, "walk-in" for the till's customer of passage, or the test's own customer by default."""
		rates = {self.shirt: SHIRT_RATE, self.cap: CAP_RATE}
		offer_rates = offer_rates or {}
		walk_in = customer == "walk-in"
		buyer = customer if customer not in (None, "walk-in") else self.customer
		return {
			"company": frappe.db.get_single_value("Commera Settings", "company")
			or frappe.defaults.get_global_default("company"),
			"currency": self.currency,
			"customer": buyer.name,
			"walk_in": walk_in,
			"codes": list(codes),
			"items": [
				{
					"item_code": item_code,
					"qty": qty,
					"price_list_rate": rates[item_code],
					"rate": offer_rates.get(item_code, rates[item_code]),
				}
				for item_code, qty in lines.items()
			],
		}

	def price(self, *args, **kwargs) -> dict:
		return self.till["price_cart"](self.cart(*args, **kwargs))

	def taken(self, priced: dict) -> float:
		return flt(
			sum(row["unit_discount"] * row["qty"] for row in priced["lines"]) + priced["order_discount"], 2
		)

	def desk_invoice(self, lines: dict[str, int], codes=()):
		invoice = frappe.new_doc("Sales Invoice")
		invoice.update(
			{
				"company": frappe.db.get_single_value("Commera Settings", "company"),
				"customer": self.customer.name,
				"selling_price_list": self.price_list,
				"due_date": add_days(today(), 10),
				"custom_discount_codes": "\n".join(codes),
			}
		)
		for item_code, qty in lines.items():
			invoice.append("items", {"item_code": item_code, "qty": qty, "warehouse": self.warehouse})
		with as_role("accountant"):
			invoice.insert()
		return invoice

	def test_the_till_the_web_cart_and_the_desk_give_the_same_amount_for_a_code(self):
		code = self.create_code(percentage=10, item_codes=(self.shirt,))
		lines = {self.shirt: 2, self.cap: 1}

		priced = self.price(lines, codes=[code])
		cart = self.a_shoppers_cart(lines, codes=[code])
		invoice = self.desk_invoice(lines, codes=[code])

		web = flt(SHIRT_RATE * 2 + CAP_RATE - flt(cart.grand_total), 2)
		# The desk invoice carries the site's default VAT, the web cart does not: what the code takes off is read before the VAT.
		desk = flt(SHIRT_RATE * 2 + CAP_RATE - flt(invoice.net_total), 2)
		self.assertGreater(web, 0)
		self.assertEqual(self.taken(priced), web)
		self.assertEqual(self.taken(priced), desk)
		self.assertEqual(priced["codes"], [{"code": code, "applied": True, "message": None}])

	def test_an_order_discount_is_priced_like_the_web_cart(self):
		code = self.create_code(percentage=10)
		lines = {self.shirt: 1, self.cap: 3}

		priced = self.price(lines, codes=[code])
		cart = self.a_shoppers_cart(lines, codes=[code])

		self.assertEqual(priced["lines"], [])
		self.assertEqual(priced["order_discount"], flt(SHIRT_RATE + CAP_RATE * 3 - flt(cart.grand_total), 2))
		self.assertIn(priced["apply_discount_on"], ("Net Total", "Grand Total"))

	def test_an_automatic_discount_is_applied_at_the_till_without_a_code(self):
		self.create_automatic_discount(percentage=20, item_codes=(self.shirt,))

		priced = self.price({self.shirt: 2, self.cap: 1})

		self.assertEqual(len(priced["lines"]), 1)
		self.assertEqual(priced["lines"][0]["unit_discount"], flt(SHIRT_RATE * 0.2, 2))
		self.assertEqual(priced["codes"], [])

	def test_the_discount_comes_off_what_the_offers_left(self):
		code = self.create_code(percentage=10, item_codes=(self.shirt,))

		priced = self.price({self.shirt: 1}, codes=[code], offer_rates={self.shirt: SHIRT_RATE - 10})

		self.assertEqual(priced["lines"][0]["unit_discount"], flt((SHIRT_RATE - 10) * 0.1, 2))

	def test_a_code_that_takes_nothing_says_why(self):
		code = self.create_code(
			percentage=10, minimum_requirement="Subtotal", minimum_subtotal=SHIRT_RATE * 50
		)

		priced = self.price({self.shirt: 1}, codes=[code])

		self.assertEqual(self.taken(priced), 0)
		self.assertFalse(priced["codes"][0]["applied"])
		self.assertIn("more to use", priced["codes"][0]["message"])

	def test_a_code_nobody_knows_is_refused_with_its_name(self):
		priced = self.price({self.shirt: 1}, codes=["zz-nothing"])

		self.assertFalse(priced["codes"][0]["applied"])
		self.assertIn("ZZ-NOTHING", priced["codes"][0]["message"])

	def test_a_first_order_discount_is_for_a_known_new_customer_not_the_walk_in(self):
		code = self.create_code(percentage=10, eligibility="First Order")

		known = self.price({self.shirt: 1}, codes=[code])
		walk_in = self.price({self.shirt: 1}, codes=[code], customer="walk-in")

		self.assertTrue(known["codes"][0]["applied"])
		self.assertFalse(walk_in["codes"][0]["applied"])
		self.assertIn("needs a customer", walk_in["codes"][0]["message"])
		self.assertEqual(self.taken(walk_in), 0)

	def test_a_first_order_discount_is_refused_to_a_customer_who_has_ordered(self):
		code = self.create_code(percentage=10, eligibility="First Order")
		self.place_order(self.a_shoppers_cart({self.cap: 1}))

		priced = self.price({self.shirt: 1}, codes=[code])

		self.assertFalse(priced["codes"][0]["applied"])
		self.assertIn("first order", priced["codes"][0]["message"])

	def test_a_customer_billed_at_the_desk_or_the_till_is_not_a_first_order(self):
		code = self.create_code(percentage=10, eligibility="First Order")
		invoice = frappe.new_doc("Sales Invoice")
		invoice.update(
			{
				"company": frappe.db.get_single_value("Commera Settings", "company"),
				"customer": self.customer.name,
				"selling_price_list": self.price_list,
				"due_date": add_days(today(), 10),
			}
		)
		invoice.append("items", {"item_code": self.cap, "qty": 1, "warehouse": self.warehouse})
		with as_role("accountant"):
			invoice.insert()
			before = self.price({self.shirt: 1}, codes=[code])
			invoice.submit()

		after = self.price({self.shirt: 1}, codes=[code])

		self.assertTrue(before["codes"][0]["applied"], "a draft is no order yet")
		self.assertFalse(after["codes"][0]["applied"])
		self.assertIn("first order", after["codes"][0]["message"])

	def test_the_till_asks_whether_a_typed_code_is_the_shops_or_the_erps(self):
		code = self.create_code(percentage=10)

		self.assertTrue(self.till["is_shop_code"](code))
		self.assertTrue(self.till["is_shop_code"](code.lower()))
		self.assertFalse(self.till["is_shop_code"]("ZZ-NOT-OURS"))

	def test_a_once_per_customer_discount_holds_at_the_till(self):
		name = self.create_discount(percentage=10, once_per_customer=1)
		code = self.add_code_to(name)
		frappe.get_doc(
			{
				"doctype": "Commera Discount Use",
				"discount": name,
				"code": code,
				"amount": 1,
				"base_amount": 1,
				"customer": self.customer.name,
			}
		).insert(ignore_permissions=True)

		again = self.price({self.shirt: 1}, codes=[code])
		walk_in = self.price({self.shirt: 1}, codes=[code], customer="walk-in")

		self.assertFalse(again["codes"][0]["applied"])
		self.assertIn("already used", again["codes"][0]["message"])
		self.assertFalse(walk_in["codes"][0]["applied"])
		self.assertIn("needs a customer", walk_in["codes"][0]["message"])

	def add_code_to(self, discount: str) -> str:
		from commera.discounts.codes import add_code

		return add_code(discount, f"zz{frappe.generate_hash(length=8)}")

	def test_a_discount_for_customer_groups_and_for_listed_customers_holds_at_the_till(self):
		group = frappe.get_all("Customer Group", {"is_group": 0}, pluck="name", limit=1)[0]
		by_group = self.create_code(
			percentage=10,
			eligibility="Customer Groups",
			customer_groups=[{"customer_group": group}],
		)
		by_name = self.create_code(
			percentage=10, eligibility="Specific Customers", customers=[{"customer": self.customer.name}]
		)
		other = self.create_customer()

		listed = self.price({self.shirt: 1}, codes=[by_name])
		unlisted = self.price({self.shirt: 1}, codes=[by_name], customer=other)
		walk_in = self.price({self.shirt: 1}, codes=[by_group, by_name], customer="walk-in")

		self.assertTrue(listed["codes"][0]["applied"])
		self.assertFalse(unlisted["codes"][0]["applied"])
		self.assertIn("kept for another customer", unlisted["codes"][0]["message"])
		self.assertEqual([row["applied"] for row in walk_in["codes"]], [False, False])

	def test_an_excluded_item_is_not_discounted_at_the_till(self):
		name = self.create_discount(
			percentage=10,
			applies_to="All Products",
			discount_type="Amount Off Products",
			targets=[{"role": "Excluded", "target_type": "Item", "target": self.cap}],
		)
		code = self.add_code_to(name)

		priced = self.price({self.shirt: 1, self.cap: 1}, codes=[code])

		self.assertEqual([row["index"] for row in priced["lines"]], [0])

	def test_a_payment_condition_is_judged_as_a_prepaid_sale(self):
		prepaid = self.create_code(percentage=10, payment_condition="Prepaid")
		on_delivery = self.create_code(percentage=10, payment_condition="Cash On Delivery")

		self.assertTrue(self.price({self.shirt: 1}, codes=[prepaid])["codes"][0]["applied"])
		refused = self.price({self.shirt: 1}, codes=[on_delivery])["codes"][0]
		self.assertFalse(refused["applied"])
		self.assertIn("cash on delivery", refused["message"])

	def test_two_discounts_that_do_not_combine_give_one(self):
		first = self.create_code(percentage=10, combines_with_order=0)
		second = self.create_code(percentage=20, combines_with_order=0)

		priced = self.price({self.shirt: 1}, codes=[first, second])

		self.assertEqual(sorted(row["applied"] for row in priced["codes"]), [False, True])
		self.assertEqual(priced["order_discount"], flt(SHIRT_RATE * 0.2, 2), "the one that saves most")

	def test_a_used_up_discount_and_a_budget_hold_at_the_till(self):
		used_up = self.create_discount(percentage=10, usage_limit=1)
		used_code = self.add_code_to(used_up)
		shop_discounts.set_counters(used_up, times_used=1)
		budgeted = self.create_discount(percentage=50, budget=5)
		budget_code = self.add_code_to(budgeted)

		spent = self.price({self.shirt: 1}, codes=[used_code])
		capped = self.price({self.shirt: 1}, codes=[budget_code])

		self.assertFalse(spent["codes"][0]["applied"])
		self.assertIn("used up", spent["codes"][0]["message"])
		self.assertEqual(self.taken(capped), 5.0, "a budget of 5 gives at most 5")

	def test_a_code_is_checked_before_it_joins_the_cart(self):
		code = self.create_code(percentage=10)
		known = self.till["check_code"](code, self.customer.name, False)
		unknown = self.till["check_code"]("zz-nothing", self.customer.name, False)

		self.assertTrue(known["valid"])
		self.assertFalse(unknown["valid"])
		self.assertIn("ZZ-NOTHING", unknown["message"])

	def test_a_code_kept_for_a_customer_is_refused_to_the_walk_in(self):
		name = self.create_discount(
			percentage=10, eligibility="Specific Customers", customers=[{"customer": self.customer.name}]
		)
		code = self.add_code_to(name)
		frappe.db.set_value("Coupon Code", {"coupon_code": code}, "customer", self.customer.name)

		self.assertTrue(self.till["check_code"](code, self.customer.name, False)["valid"])
		self.assertFalse(self.till["check_code"](code, None, True)["valid"])

	def test_the_provider_is_a_hook_so_that_a_sleeping_shop_gives_the_till_nothing(self):
		import commera.hooks

		self.assertEqual(commera.hooks.pos_next_shop_discounts, ["commera.discounts.till.get_provider"])

	def test_a_sleeping_site_does_not_see_the_till_hook(self):
		from unittest.mock import patch

		from commera.dormant import visible_names

		with patch("commera.dormant.is_active", return_value=False):
			self.assertEqual(visible_names(["pos_next_shop_discounts"]), [])
		with patch("commera.dormant.is_active", return_value=True):
			self.assertEqual(visible_names(["pos_next_shop_discounts"]), ["pos_next_shop_discounts"])

	def test_the_shops_rule_is_told_from_the_erps_own(self):
		shop_rule = self.create_discount(percentage=10)
		erp_rule = frappe.get_doc(
			{
				"doctype": "Pricing Rule",
				"title": f"ZZ erp {frappe.generate_hash(length=6)}",
				"apply_on": "Item Code",
				"items": [{"item_code": self.shirt}],
				"selling": 1,
				"company": frappe.db.get_single_value("Commera Settings", "company"),
				"currency": self.currency,
				"rate_or_discount": "Discount Percentage",
				"discount_percentage": 5,
			}
		).insert(ignore_permissions=True)

		self.assertTrue(self.till["is_shop_rule"](shop_rule))
		self.assertFalse(self.till["is_shop_rule"](erp_rule.name))
		self.assertFalse(self.till["is_shop_rule"]("no such rule"))

	def test_a_till_priced_invoice_is_repriced_with_the_shops_own_functions(self):
		from commera.discounts.pricing import is_repriced

		code = self.create_code(percentage=10, item_codes=(self.shirt,))
		invoice = frappe.new_doc("Sales Invoice")
		invoice.update({"is_pos": 1, "company": frappe.db.get_single_value("Commera Settings", "company")})

		self.assertFalse(is_repriced(invoice), "a till sale is left as the till made it unless it asks")
		self.till["prepare_invoice"](invoice, [code], False)

		self.assertTrue(is_repriced(invoice))
		self.assertEqual(invoice.custom_discount_codes, code.upper())
		self.assertFalse(invoice.flags.commera_anonymous)
		self.till["prepare_invoice"](invoice, [code], True)
		self.assertTrue(invoice.flags.commera_anonymous)

	def test_what_a_priced_invoice_took_is_the_sum_of_its_shares(self):
		invoice = frappe._dict(
			items=[
				frappe._dict(qty=2, custom_code_discount=1.5),
				frappe._dict(qty=1, custom_code_discount=0),
			],
			custom_code_order_discount=4,
		)

		self.assertEqual(self.till["shop_total"](invoice), 7.0)

	@contextlib.contextmanager
	def as_a_buyer_who_holds_no_role(self):
		"""A real session of a user with no role, on every Frappe: upstream Frappe has no personas, so as_role would play Administrator."""
		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": f"zz-buyer-{frappe.generate_hash(length=6)}@example.com",
				"first_name": "ZZ Buyer",
				"user_type": "Website User",
				"send_welcome_email": 0,
			}
		).insert()
		self.addCleanup(frappe.delete_doc, "User", user.name, force=True)
		before = frappe.session.user
		frappe.set_user(user.name)
		try:
			yield user.name
		finally:
			frappe.set_user(before)

	def test_a_buyer_who_cannot_read_the_tax_template_still_gets_the_discount(self):
		company = frappe.db.get_single_value("Commera Settings", "company")
		account = frappe.db.get_value(
			"Account", {"company": company, "account_type": "Tax", "is_group": 0}, "name"
		) or frappe.db.get_value(
			"Account", {"company": company, "root_type": "Liability", "is_group": 0}, "name"
		)
		with as_role("head_accountant"):
			template = frappe.get_doc(
				{
					"doctype": "Sales Taxes and Charges Template",
					"title": f"ZZ Till VAT {frappe.generate_hash(length=6)}",
					"company": company,
					"taxes": [
						{
							"charge_type": "On Net Total",
							"account_head": account,
							"description": "VAT",
							"rate": 10,
						}
					],
				}
			).insert()
		self.addCleanup(frappe.delete_doc, "Sales Taxes and Charges Template", template.name, force=True)
		code = self.create_code(percentage=10)
		cart = {**self.cart({self.shirt: 1}, codes=[code]), "taxes_and_charges": template.name}

		with self.as_a_buyer_who_holds_no_role():
			self.assertFalse(frappe.has_permission("Sales Taxes and Charges Template", "select"))
			priced = self.till["price_cart"](cart)

		self.assertTrue(priced["codes"][0]["applied"])
		self.assertEqual(priced["order_discount"], flt(SHIRT_RATE * 0.1, 2))
