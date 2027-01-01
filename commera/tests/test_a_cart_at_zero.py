# //// Neoffice — added file (no upstream equivalent)
"""What costs 0.00 in a cart, and what does not. A line stops there: what is left of its discount is lost."""

from unittest.mock import patch

import frappe
from erpnext.accounts.doctype.pricing_rule import utils as engine
from frappe.utils import flt

from commera.checkout import taxes as cart_taxes
from commera.checkout.charges import get_charge_amount
from commera.checkout.cod import COD_PAYMENT_MODE
from commera.discounts.codes import add_code
from commera.sdk import cart as cart_sdk
from commera.sdk import checkout
from commera.tests import ignore_erp_rule_options, shop_discounts
from commera.tests.test_checkout_charges import SHIPPING_AMOUNT, ShippingRuleTestCase
from commera.tests.test_gift_cards import make_card
from commera.tests.test_sdk_checkout import BILLING_ADDRESS

try:
	from frappe.tests.roles import as_role
except ImportError:  # upstream Frappe, which the second CI lane runs, has no personas
	from contextlib import nullcontext as as_role

TOO_MUCH = {"rate_or_discount": "Discount Amount", "discount_amount": 150}
ALL_OF_IT = {"rate_or_discount": "Discount Percentage", "discount_percentage": 100}
IN_SWITZERLAND = {**BILLING_ADDRESS, "country": "Switzerland", "city": "Fribourg", "pincode": "1700"}
CHOOSE = "choose_transaction_pricing_rules"


def sell_at_everybodys_price(doc, rules):
	"""What neoffice_theme does with the discount of a customer, the day everybody has an amount off the whole sale."""
	for row in doc.items:
		row.update({"pricing_rules": "", "discount_percentage": 0, "discount_amount": 0})
		row.rate = row.price_list_rate
	doc.calculate_taxes_and_totals()
	return rules


class TestACartAtZero(ShippingRuleTestCase):
	def setUp(self):
		super().setUp()
		self.set_settings(shipping_rule=None, cod_enabled=1, cod_charge=0, custom_checkout_terms=None)
		ignore_erp_rule_options(self)
		frappe.db.set_value("Pricing Rule", {"disable": 0}, "disable", 1)  # the site's own
		self.other = self.create_item(sale_rate=60)
		self.item = self.create_item(sale_rate=100)
		for item in (self.item, self.other):
			self.list_item(item)

	def make_rule(self, **values):
		if not values:
			return super().make_rule()  # the delivery of the class
		rule = {"doctype": "Pricing Rule", "title": "ZZ at zero", "selling": 1, "apply_on": "Item Code"}
		rule["company"] = self.company  # not the first company of the site, where it has two
		rule["currency"] = frappe.get_cached_value("Company", self.company, "default_currency")
		return frappe.get_doc({**rule, **values}).insert(ignore_permissions=True)

	def fill(self, *items) -> dict:
		"""The shopper's cart, with one more of each of these."""
		frappe.set_user(self.shopper)
		cart_sdk.add_lines([{"item_code": item, "qty": 1} for item in items])
		state = checkout.set_addresses(BILLING_ADDRESS)
		self.cart = state["cart"]
		return state

	def place(self, state) -> "frappe.model.document.Document":
		total = state["summary"]["total"]
		session = checkout.start_payment(COD_PAYMENT_MODE if total else "", total, state["version"])
		name = checkout.complete(session["reference_id"])["order"]["name"]
		frappe.set_user("Administrator")
		return frappe.get_doc("Sales Order", name)

	def bill(self, order):
		"""Its invoice, made with a free order and by the merchant for the others."""
		from commera.platform.compat import make_sales_invoice

		its_own = {
			"sales_order": order.name,
			"creation": (">=", order.creation),
		}  # a copied site counts again
		made = frappe.get_all("Sales Invoice Item", its_own, pluck="parent", limit=1)
		if made:
			return frappe.get_doc("Sales Invoice", made[0])
		if order.docstatus == 0:
			with as_role("sales_user"):
				frappe.get_doc("Sales Order", order.name).submit()
		with as_role("accountant"):
			invoice = make_sales_invoice(order.name).insert()
			return frappe.get_doc("Sales Invoice", invoice.name).save()

	def rates(self, doc) -> dict:
		return {row.item_code: row.rate for row in doc.items}

	def test_an_address_given_twice_leaves_the_price(self):
		"""ERPNext kept the 0 of a line not weighed yet for a price typed: the order was placed for nothing."""
		self.fill(self.item)
		state = checkout.set_addresses(BILLING_ADDRESS)
		self.assertEqual(state["summary"]["total"], 100)
		self.assertEqual(self.place(state).grand_total, 100)

	def test_an_article_given_with_another_has_its_price_once_that_one_is_taken_out(self):
		on_the_first = {"apply_rule_on_other": "Item Code", "other_item_code": self.item}
		self.make_rule(**ALL_OF_IT, **on_the_first, items=[{"item_code": self.other}])
		self.assertEqual(self.fill(self.item, self.other)["summary"]["total"], 60)
		self.save_again({self.item: 0, self.other: 60})
		# Taken out by the shopper: saved on the desk of ERPNext 15, a line keeps a rule that has ended.
		frappe.set_user(self.shopper)
		lines = cart_sdk.get_priced_cart()["lines"]
		cart_sdk.remove_lines([line["line_id"] for line in lines if line["item_code"] == self.other])
		for _time in range(2):
			self.assertEqual(checkout.set_addresses(BILLING_ADDRESS)["summary"]["total"], 100)
		self.save_again({self.item: 100})

	def test_an_article_given_away_by_a_rule_is_ordered_for_nothing(self):
		self.make_rule(**TOO_MUCH, items=[{"item_code": self.item}])
		state = self.fill(self.item)
		self.assertEqual(state["summary"]["total"], 0)
		order = self.place(state)
		invoice = self.bill(order)
		for doc in (order, invoice):
			self.assertEqual((self.rates(doc), doc.grand_total), ({self.item: 0}, 0), doc.doctype)
		self.assertEqual((order.docstatus, invoice.status, invoice.outstanding_amount), (1, "Paid", 0))

	def test_what_is_left_of_a_discount_is_not_taken_off_another_article_nor_the_delivery(self):
		self.make_rule(**TOO_MUCH, items=[{"item_code": self.item}])
		for shipping_rule, delivery in ((None, 0), (self.rule.name, SHIPPING_AMOUNT)):
			with self.subTest(delivery=delivery):
				self.set_settings(shipping_rule=shipping_rule)
				state = self.fill(self.item, self.other)
				self.assertEqual(state["summary"]["total"], 60 + delivery)
				order = self.place(state)
				for doc in (order, self.bill(order)):
					paid = {self.item: 0, self.other: 60}
					self.assertEqual((self.rates(doc), doc.grand_total), (paid, 60 + delivery), doc.doctype)

	def needs_the_choice_of_erpnext(self):
		if CHOOSE not in engine.apply_pricing_rule_on_transaction.__code__.co_consts:
			self.skipTest("this ERPNext lets no app choose between the rules on the whole sale")

	def test_a_discount_on_the_whole_sale_stops_at_the_goods_and_never_pays_the_delivery(self):
		"""ERPNext refused the cart: the shopper could not order."""
		self.needs_the_choice_of_erpnext()
		for on in ("Grand Total", "Net Total"):
			self.make_rule(**TOO_MUCH, apply_on="Transaction", apply_discount_on=on)
			for shipping_rule, delivery in ((None, 0), (self.rule.name, SHIPPING_AMOUNT)):
				with self.subTest(on=on, delivery=delivery):
					self.set_settings(shipping_rule=shipping_rule)
					state = self.fill(self.item)
					self.assertEqual(state["summary"]["total"], delivery)
					order = self.place(state)
					for doc in (order, self.bill(order)):
						self.assertEqual((doc.total, doc.grand_total), (100, delivery), doc.doctype)
			frappe.db.set_value("Pricing Rule", {"title": "ZZ at zero"}, "disable", 1)

	def test_it_stops_at_the_price_another_app_gives_the_goods(self):
		"""Weighed before that app, the rule stopped at 90 of 100: the customer paid 10 more than everybody."""
		self.needs_the_choice_of_erpnext()
		self.make_rule(**{**ALL_OF_IT, "discount_percentage": 10}, items=[{"item_code": self.item}])
		self.set_settings(shipping_rule=self.rule.name)
		ours, theirs = (
			"commera.orders.cart_totals.stop_at_the_goods",
			f"{__name__}.sell_at_everybodys_price",
		)
		self.fill(self.item)
		for amount, left in ((150, 0), (95, 5)):
			the_sale = {**TOO_MUCH, "discount_amount": amount, "title": "ZZ the sale"}
			self.make_rule(**the_sale, apply_on="Transaction", apply_discount_on="Grand Total")
			for order in ([ours, theirs], [theirs, ours]):
				with self.subTest(amount=amount, first=order[0]), self.asked_in(order):
					frappe.set_user(self.shopper)
					for _time in range(2):
						state = checkout.set_addresses(BILLING_ADDRESS)
						self.assertEqual(state["summary"]["total"], left + SHIPPING_AMOUNT)
			frappe.db.set_value("Pricing Rule", {"title": "ZZ the sale"}, "disable", 1)

	def asked_in(self, order):
		"""ERPNext asks the apps in the order they were installed in, which differs from one site to another."""
		hooks = frappe.get_hooks

		def get_hooks(hook=None, *rest, **named):
			return order if hook == CHOOSE else hooks(hook, *rest, **named)

		return patch.object(frappe, "get_hooks", get_hooks)

	def test_it_follows_the_goods_and_leaves_the_delivery_to_the_gift_card(self):
		self.needs_the_choice_of_erpnext()
		self.make_rule(**TOO_MUCH, apply_on="Transaction", apply_discount_on="Grand Total")
		self.set_settings(shipping_rule=self.rule.name)
		self.fill(self.item, self.other)
		frappe.set_user(self.shopper)
		lines = cart_sdk.get_priced_cart()["lines"]
		cart_sdk.remove_lines([line["line_id"] for line in lines if line["item_code"] == self.item])
		self.assertEqual(checkout.set_addresses(BILLING_ADDRESS)["summary"]["total"], SHIPPING_AMOUNT)
		frappe.set_user("Administrator")
		card = make_card(200)
		with as_role("sales_user"):
			for _time in range(3):
				cart = frappe.get_doc("Quotation", self.cart)
				cart.custom_gift_card = card.name
				cart.save()
				paid = (cart.grand_total, cart.custom_gift_card_amount, cart.custom_gift_card_discount)
				self.assertEqual(paid, (0, SHIPPING_AMOUNT, SHIPPING_AMOUNT))

	def test_a_code_beside_it_takes_nothing_off_the_delivery(self):
		"""With the VAT inside the prices, the code counted 7.49 of goods left: 92.51 without VAT taken off 100 with it."""
		self.needs_the_choice_of_erpnext()
		self.set_settings(shipping_rule=self.rule.name)
		self.fill(self.item)
		frappe.set_user("Administrator")
		cost_center = frappe.get_cached_value("Company", self.company, "cost_center")
		vat = {
			"charge_type": "On Net Total",
			"rate": 8.1,
			"included_in_print_rate": 1,
			"description": "ZZ VAT",
		}
		cart = frappe.get_doc("Quotation", self.cart)
		cart.append("taxes", {**vat, "account_head": self.charge_account, "cost_center": cost_center})
		for amount in (150, 90):
			the_sale = {**TOO_MUCH, "discount_amount": amount}
			self.make_rule(**the_sale, apply_on="Transaction", apply_discount_on="Net Total")
			for off in ({"value": 10}, {"value": 5, "value_type": "Fixed Amount"}):
				with self.subTest(amount=amount, **off), as_role("sales_user"):
					cart.custom_discount_codes = self.make_code(**off)
					cart = cart.save()
					self.assertEqual((cart.grand_total, cart.items[0].net_amount), (SHIPPING_AMOUNT, 0))
			frappe.db.set_value("Pricing Rule", {"title": "ZZ at zero"}, "disable", 1)

	def test_a_code_and_the_rule_count_the_same_goods_at_two_rates_of_vat(self):
		"""What the shopper reads, their order and its invoice, with 8.1 % on one article and 2.6 % on the other."""
		self.needs_the_choice_of_erpnext()
		self.enterContext(patch.object(cart_taxes, "count_store_tax_rules", return_value=0))
		self.rule.append("countries", {"country": "Switzerland"})
		self.rule.save(ignore_permissions=True)
		self.set_settings(shipping_rule=self.rule.name, default_tax_template=None, prices_include_tax=None)
		vat = self.make_two_rates()
		sold = {"item_code": ("in", (self.item, self.other))}
		frappe.db.set_value("Bin", sold, "actual_qty", 100)
		# The money of the CI's site has no coin named, so ERPNext rounds to the unit there.
		money = frappe.get_cached_value("Company", self.company, "default_currency")
		frappe.db.set_value("Currency", money, "smallest_currency_fraction_value", 0.05)
		frappe.db.value_cache.clear()  # Frappe 15 keeps what it read of it
		codes = {10: self.make_code(value=10), 5: self.make_code(value=5, value_type="Fixed Amount")}
		for included, theirs, amount, on in (
			(1, 0, 150, "Net Total"),
			(1, 10, 150, "Net Total"),
			(0, 0, 150, "Net Total"),
			(1, 0, 90, "Grand Total"),
			(1, 10, 90, "Grand Total"),
			(0, 0, 90, "Grand Total"),
			(1, 0, 90, "Net Total"),
			(1, 10, 90, "Net Total"),
			(0, 0, 90, "Net Total"),
		):
			for value, code in codes.items():
				with self.subTest(included=included, theirs=theirs, amount=amount, on=on, code=value):
					self.fill_from_switzerland({**vat, "included_in_print_rate": included})
					if theirs:
						customer = frappe.db.get_value("Quotation", self.cart, "party_name")
						of_theirs = {**ALL_OF_IT, "discount_percentage": theirs, "applicable_for": "Customer"}
						self.make_rule(**of_theirs, customer=customer, items=[{"item_code": self.item}])
					the_sale = {**TOO_MUCH, "discount_amount": amount, "apply_on": "Transaction"}
					self.make_rule(**the_sale, apply_discount_on=on)
					frappe.set_user(self.shopper)
					cart_sdk.add_discount_code(code)
					state = checkout.set_addresses(IN_SWITZERLAND)
					cart = frappe.get_doc("Quotation", self.cart)
					off = min(cart.total * value / 100 if value == 10 else value, cart.total)
					tax = 0 if included else 9.66  # 8.10 on 100 and 1.56 on 60
					if amount == 90 and on == "Net Total" and included:
						before_tax = (cart.total - 60) / 1.081 + 60 / 1.026
						left = cart.total * (1 - 90 / before_tax) - off  # the code says a sum with its tax
					elif amount == 90 and on == "Net Total":
						left = (cart.total - 90 - off) * (1 + tax / 160)
					elif amount == 90:
						left = cart.total + tax - 90 - off
					else:  # 150 of 160 without VAT, and of 150.99 or less with it inside
						left = 0 if included or off > 10 else 5 * (1 + tax / 160)
					# ERPNext rounds the net total, then its tax: worked back to a price with it, that is one cent.
					cent = 0.011 if amount == 90 and on == "Net Total" and included else 0.001
					self.assertAlmostEqual(cart.grand_total, flt(left + SHIPPING_AMOUNT, 2), delta=cent)
					self.assertEqual(state["summary"]["total"], get_charge_amount(cart))
					self.assertAlmostEqual(state["summary"]["total"], cart.grand_total, delta=0.03)
					order = self.place(state)
					self.assertEqual(order.grand_total, cart.grand_total)
					self.assertEqual(self.bill(order).grand_total, cart.grand_total)
				frappe.set_user("Administrator")
				frappe.db.set_value("Pricing Rule", {"title": "ZZ at zero"}, "disable", 1)
				# A case that fails leaves its cart open: the next one would sell what is in it too.
				frappe.db.set_value("Quotation", {"name": self.cart, "docstatus": 0}, "docstatus", 2)

	def make_two_rates(self) -> dict:
		"""An account of our own: the rates of the site leave it alone."""
		parent = {"company": self.company, "is_group": 1, "root_type": "Liability"}
		account = {
			"doctype": "Account",
			"account_name": f"ZZ VAT {frappe.generate_hash(length=6)}",
			"company": self.company,
			"parent_account": frappe.db.get_value("Account", parent, order_by="lft desc"),
			"account_type": "Tax",
		}
		name = frappe.get_doc(account).insert(ignore_permissions=True).name
		reduced = {"doctype": "Item Tax Template", "title": f"ZZ {name}", "company": self.company}
		reduced["taxes"] = [{"tax_type": name, "tax_rate": 2.6}]
		self.reduced = frappe.get_doc(reduced).insert(ignore_permissions=True).name
		item = frappe.get_doc("Item", self.other)
		item.append("taxes", {"item_tax_template": self.reduced})
		item.save(ignore_permissions=True)
		cost_center = frappe.get_cached_value("Company", self.company, "cost_center")
		vat = {"charge_type": "On Net Total", "rate": 8.1, "description": "ZZ VAT"}
		return {**vat, "account_head": name, "cost_center": cost_center}

	def fill_from_switzerland(self, vat):
		frappe.set_user(self.shopper)
		cart_sdk.add_lines([{"item_code": item, "qty": 1} for item in (self.item, self.other)])
		self.cart = checkout.set_addresses(IN_SWITZERLAND)["cart"]
		frappe.set_user("Administrator")
		with as_role("sales_user"):
			cart = frappe.get_doc("Quotation", self.cart)
			cart.append("taxes", vat)
			cart.items[1].item_tax_template = self.reduced
			cart.save()

	def test_a_code_on_the_article_leaves_the_delivery_too(self):
		"""The rule was held at 100, then the code brought the goods down to 90: the last 10 came off the delivery."""
		self.needs_the_choice_of_erpnext()
		on_the_article = {"discount_type": "Amount Off Products", "applies_to": "Specific Products"}
		on_the_article["targets"] = [{"role": "Applies To", "target_type": "Item", "target": self.item}]
		for amount, value, delivery in (
			(150, 10, SHIPPING_AMOUNT),
			(95, 10, SHIPPING_AMOUNT),
			(40, 100, SHIPPING_AMOUNT),
			(150, 10, 0),
		):
			with self.subTest(amount=amount, value=value, delivery=delivery):
				self.set_settings(shipping_rule=self.rule.name if delivery else None)
				the_sale = {**TOO_MUCH, "discount_amount": amount, "apply_on": "Transaction"}
				self.make_rule(**the_sale, apply_discount_on="Grand Total")
				self.fill(self.item)
				frappe.set_user(self.shopper)
				cart_sdk.add_discount_code(self.make_code(value=value, **on_the_article))
				for _time in range(2):
					state = checkout.set_addresses(BILLING_ADDRESS)
					self.assertEqual(state["summary"]["total"], delivery)
				order = self.place(state)
				for doc in (order, self.bill(order)):
					self.assertEqual((doc.total, doc.grand_total), (100 - value, delivery), doc.doctype)
			frappe.db.set_value("Pricing Rule", {"title": "ZZ at zero"}, "disable", 1)

	def make_code(self, **values) -> str:
		currency = frappe.get_cached_value("Company", self.company, "default_currency")
		code = f"zz{frappe.generate_hash(length=8)}"
		order = {
			"discount_type": "Amount Off Order",
			"applies_to": "All Products",
			"value_type": "Percentage",
		}
		return add_code(
			shop_discounts.create({"title": code, "currency": currency, "targets": [], **order, **values}),
			code,
		)

	def test_two_rules_that_give_more_than_all_of_it_give_it_all(self):
		for priority in ("1", "2"):
			share = {
				"rate_or_discount": "Discount Percentage",
				"discount_percentage": 60,
				"priority": priority,
			}
			self.make_rule(**share, apply_multiple_pricing_rules=1, items=[{"item_code": self.item}])
		self.fill(self.item, self.other)
		self.save_again({self.item: 0, self.other: 60})

	def test_a_discount_a_colleague_types_stops_there_too(self):
		self.fill(self.item, self.other)
		frappe.set_user("Administrator")
		with as_role("sales_user"):
			cart = frappe.get_doc("Quotation", self.cart)
			given = next(row for row in cart.items if row.item_code == self.item)
			given.update({"discount_amount": 150, "rate": -50})
			cart.save()
		self.assertEqual((self.rates(cart), cart.grand_total), ({self.item: 0, self.other: 60}, 60))
		self.save_again({self.item: 0, self.other: 60})

	def test_a_reduction_a_colleague_types_as_a_line_stays(self):
		reduction = self.create_item(sale_rate=1)
		frappe.db.delete("Item Price", {"item_code": reduction})
		self.fill(self.item)
		frappe.set_user("Administrator")
		with as_role("sales_user"):
			cart = frappe.get_doc("Quotation", self.cart)
			cart.append("items", {"item_code": reduction, "qty": 1, "rate": -20})
			cart.save()
		self.assertEqual(cart.grand_total, 80)
		self.save_again({self.item: 100, reduction: -20})

	def save_again(self, rates):
		frappe.set_user("Administrator")
		with as_role("sales_user"):
			for _time in range(3):
				cart = frappe.get_doc("Quotation", self.cart).save()
				self.assertEqual(self.rates(cart), rates)
