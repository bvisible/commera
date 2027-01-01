# //// Neoffice — added file (no upstream equivalent)
"""One price from the page to the invoice: what a rule of the ERP reads while a cart is filled, saved, ordered and billed."""

import json
from functools import partial

import frappe
from frappe.utils import add_days, flt, today

from commera.checkout.prices import MARKET_FIELD
from commera.checkout.session import get_quotation_for_cart, save_cart_quotation
from commera.customers.party import get_party
from commera.discounts.preview import get_preview_quotation
from commera.orders.picking import build_delivery_note_for_picks
from commera.platform.compat import _make_sales_order, make_delivery_note, make_sales_invoice
from commera.platform.roles import COMMERA_ADMIN
from commera.platform.store_config import get_store_company
from commera.tests import test_discount_codes as discount_codes
from commera.tests.test_order_access import make_staff_user
from commera.tests.test_shown_prices import AMOUNT, FIXED, ShownPriceCase

try:
	from frappe.tests.roles import as_role
except ImportError:  # upstream Frappe, which the second CI lane runs, has no personas
	from contextlib import nullcontext as as_role

FRAPPE_15 = int(frappe.__version__.split(".")[0]) < 16
# What the buyer pays: the prices hold the tax on one site, not on another
WHOLE_SALE = {"apply_on": "Transaction", "apply_discount_on": "Grand Total"}


def confirm(cart):
	"""The order of a paid cart, read again before it is confirmed."""
	order = draft_order(cart)
	order.submit()
	return order


def duplicate(doc):
	"""What the desk's Duplicate saves. In a test, `copy_doc` leaves the copy of a submitted document submitted."""
	copy = frappe.copy_doc(doc)
	for row in (copy, *copy.get_all_children()):
		row.docstatus = 0
	return copy.insert()


def draft_order(cart):
	"""The order of a paid cart, not confirmed yet."""
	order = _make_sales_order(cart.name, ignore_permissions=True)
	order.delivery_date = add_days(today(), 2)
	order.insert(ignore_permissions=True)
	return frappe.get_doc("Sales Order", order.name)


def weigh_as_the_desk(order, rule):
	"""An employee who cannot see the box changes the date: the desk puts the rule of the day on the line, and they save."""
	line, share = order.items[0], rule.discount_percentage
	off = line.price_list_rate * share / 100
	line.update({"discount_percentage": share, "discount_amount": off, "rate": line.price_list_rate - off})
	line.pricing_rules = json.dumps([rule.name])
	return order.save(ignore_permissions=True)


def follow(cart, change, parcel=None) -> dict[str, list]:
	"""{document: its lines, (article, quantity, rate, given)} for all that is made of a cart. The rules `change` once it is paid;
	each document is read again and saved, as a merchant does. `parcel`: how much of the first line leaves."""
	cart.reload()
	cart.submit()
	change()
	order = confirm(cart)
	made = [cart, order]
	for make in (make_delivery_note, make_sales_invoice):
		doc = make(order.name)
		if parcel:
			doc.items[0].qty = parcel
		doc.insert(ignore_permissions=True)
		doc = frappe.get_doc(doc.doctype, doc.name)
		doc.save(ignore_permissions=True)
		made.append(doc)
	made[-1].submit()
	return {
		doc.doctype: [(row.item_code, row.qty, row.rate, row.is_free_item) for row in doc.reload().items]
		for doc in made
	}


class TestACodeWithARule(discount_codes.DiscountCodeTestCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_value("Pricing Rule", {"disable": 0}, "disable", 1)  # the site's own

	def make_rule(self, **values):
		rule = {"doctype": "Pricing Rule", "title": "ZZ with a code", "selling": 1, "currency": self.currency}
		rule.update({"rate_or_discount": "Discount Percentage", **values})
		return frappe.get_doc(rule).insert(ignore_permissions=True)

	def fill(self, code, qty):
		cart = self.create_quotation({self.shirt: qty})
		cart.update({MARKET_FIELD: "primary", "custom_discount_codes": code})
		return cart.save(ignore_permissions=True)

	def test_a_code_is_taken_once_with_what_a_rule_gives(self):
		"""Each document takes the code off and puts it back, over the price or the margin the rule left."""
		code = self.create_code(amount=5, item_codes=(self.shirt,))
		named = {"apply_on": "Item Code", "items": [{"item_code": self.shirt}]}
		margin = {"margin_type": "Amount", "margin_rate_or_amount": 10}
		for says, values, paid in (("a margin", margin, 95), ("a share", {"discount_percentage": 10}, 76)):
			with self.subTest(says):
				rule = self.make_rule(**named, **values)
				lines = follow(self.fill(code, 1), partial(rule.db_set, "disable", 1))
				self.assertEqual(
					{doctype: rows[0][2] for doctype, rows in lines.items()}, dict.fromkeys(lines, paid)
				)

	def test_a_code_does_not_keep_what_a_rule_took_off_the_whole_sale(self):
		"""Added to the same amount, it passed for a discount typed by hand, which ERPNext leaves there."""
		code = self.create_code(amount=5)
		self.make_rule(**WHOLE_SALE, discount_percentage=10, min_amt=100)
		cart = self.fill(code, 2)
		self.assertEqual(cart.grand_total, 157)
		cart = frappe.get_doc("Quotation", cart.name)
		cart.items[0].qty = 1
		cart.save(ignore_permissions=True)
		self.assertEqual(cart.grand_total, 85)

	def test_a_code_is_taken_once_off_a_price_typed_for_an_article_no_list_knows(self):
		"""Counted from the price of the list, which there is not, the second save billed the article 0.00."""
		code = self.create_code(amount=5, item_codes=(self.shirt,))
		cart = self.fill(code, 1)
		frappe.db.delete("Item Price", {"item_code": self.shirt})
		typed = {"item_code": self.shirt, "qty": 1, "rate": 70, "warehouse": self.warehouse}
		with as_role("sales_user"):
			cart = frappe.get_doc("Quotation", cart.name)
			cart.set("items", [typed])
			for time in range(3):
				cart.save()
				paid = (cart.items[0].rate, cart.items[0].custom_code_discount, cart.grand_total)
				self.assertEqual(paid, (65, 5, 65), f"save {time + 1}")
				cart = frappe.get_doc("Quotation", cart.name)

	def test_an_order_the_desk_weighs_again_has_its_code_once(self):
		code = self.create_code(amount=5, item_codes=(self.shirt,))
		cart = self.fill(code, 1)
		cart.submit()
		named = {"apply_on": "Item Code", "items": [{"item_code": self.shirt}]}
		order = weigh_as_the_desk(draft_order(cart), self.make_rule(**named, discount_percentage=25))
		self.assertEqual(order.items[0].rate, 85)
		order = frappe.get_doc("Sales Order", order.name).save(ignore_permissions=True)
		self.assertEqual((order.items[0].rate, order.grand_total), (85, 85))


class TestOnePriceToTheInvoice(ShownPriceCase):
	def setUp(self):
		super().setUp()
		self.buyer = self.create_shopper()
		frappe.set_user(self.buyer)
		self.customer = get_party().name
		frappe.set_user("Administrator")
		self.other = self.size_item_codes[0]
		self.named = self.set_group_and_brand()
		# With a brand, as most articles have: ERPNext then takes the group of the line as it is written.
		brand = {"doctype": "Brand", "brand": f"ZZ Other {self.suffix}"}
		brand = frappe.get_doc(brand).insert(ignore_permissions=True).name
		group = self.named["group"]["item_groups"][0]
		frappe.db.set_value("Item", self.other, {"item_group": group, "brand": brand})
		frappe.clear_document_cache("Item", self.other)

	def fill(self, **quantities) -> frappe.model.document.Document:
		"""A cart not saved yet: `a` of the article, then `b` of another one of the same group."""
		codes = {"a": self.second_size, "b": self.other}
		lines = [{"item_code": codes[name], "qty": qty} for name, qty in quantities.items()]
		return get_preview_quotation(lines, user=self.buyer, fields={"party_name": self.customer})

	def read_saves(self, cart, times=3) -> list[list[float]]:
		frappe.set_user(self.buyer)
		read = [[row.rate for row in save_cart_quotation(cart).items] for _time in range(times)]
		frappe.set_user("Administrator")
		return read

	def assert_charged(self, *rates, **quantities):
		"""The cart charges these rates when it is filled, and each time it is saved."""
		cart = self.fill(**quantities)
		self.assertEqual([row.rate for row in cart.items], list(rates))
		self.assertEqual(self.read_saves(cart), [list(rates)] * 3)
		return cart

	def test_a_price_from_an_amount_holds_when_it_is_weighed_again(self):
		for on_sale in (False, True):
			self.sell_at(49.9, on_sale)
			for named in ("code", "group"):
				with (
					self.subTest(named, on_sale=on_sale),
					self.rule_on(**self.named[named], **FIXED, rate=30, min_amt=40, mixed_conditions=1),
				):
					self.assert_shown(30, 100 if on_sale else 49.9)
					self.assert_charged(30, a=1)

	def test_the_price_of_the_first_line_does_not_take_the_amount_of_the_second_away(self):
		self.sell_at(60, on_sale=True)
		self.set_list_price(self.other, 60, self.sale_price_list)
		self.make_rule(**self.named["group"], **FIXED, rate=30, min_amt=100, mixed_conditions=1)
		self.assert_charged(30, 30, a=1, b=1)

	def test_a_quantity_over_several_lines_is_counted_once(self):
		self.sell_at(60, on_sale=True)
		self.set_list_price(self.other, 60, self.sale_price_list)
		with self.rule_on(**self.named["group"], min_qty=8, mixed_conditions=1):
			self.assert_charged(60, 60, a=5, b=1)
			self.assert_charged(54, 54, a=5, b=3)
		with self.rule_on(**self.named["group"], min_qty=4, mixed_conditions=1):
			self.assert_charged(54, 54, a=1, b=5)

	def test_a_price_in_another_currency_is_not_a_price_of_zero(self):
		self.sell_at(60, on_sale=False)
		currency = (
			"EUR"
			if frappe.db.get_value("Price List", self.default_price_list, "currency") != "EUR"
			else "USD"
		)
		for says, values in {
			"another currency": {"rate": 30, "currency": currency},
			"no price": {"rate": 0},
		}.items():
			for named in ("code", "group"):
				with self.subTest(says, named=named), self.rule_on(**self.named[named], **FIXED, **values):
					self.assert_shown(60, None)
					self.assert_charged(60, a=1)

	def test_a_share_and_an_amount_that_add_up_to_half_a_cent(self):
		together = {"apply_multiple_pricing_rules": 1}
		self.make_rule([self.second_size], **together, priority="1")
		self.make_rule([self.second_size], **AMOUNT, discount_amount=5, **together, priority="2")
		for price in (99.95, 49.95, 60):
			with self.subTest(price):
				self.set_list_price(self.second_size, price)
				self.assert_shown(self.fill(a=1).items[0].rate, price)

	def test_a_condition_reads_the_goods_at_the_prices_of_the_lists(self):
		self.sell_at(105, on_sale=False)
		for field in ("total", "net_total", "grand_total", "rounded_total", "base_grand_total"):
			with self.subTest(field), self.rule_on([self.second_size], condition=f"{field} >= 100"):
				self.assert_shown(94.5, 105)
				self.assert_charged(94.5, a=1)
		self.make_rule([self.second_size], condition="total_qty > 1")
		self.assert_shown(105, None)
		self.assert_charged(94.5, a=2)

	def assert_followed(self, cart, change, parcel=None):
		"""Everything made of the cart holds its lines at its rates, whatever became of the rules."""
		cart.reload()
		paid = [(row.item_code, row.qty, row.rate, row.is_free_item) for row in cart.items]
		whole = follow(cart, change, parcel)
		sent = [(paid[0][0], parcel, *paid[0][2:]), *paid[1:]] if parcel else paid
		self.assertEqual(
			whole, {"Quotation": paid, "Sales Order": paid, "Delivery Note": sent, "Sales Invoice": sent}
		)
		return paid

	def test_a_rule_that_ends_or_starts_once_the_cart_is_paid(self):
		self.sell_at(120, on_sale=True)
		self.set_list_price(self.other, 20, self.sale_price_list)
		price = {**self.named["group"], **FIXED, "rate": 60, "min_amt": 100, "mixed_conditions": 1}
		for says in ("nothing changes", "it ends", "another starts"):
			with self.subTest(says), self.rule_on(**price) as rule:
				changes = {
					"nothing changes": lambda: None,
					"it ends": partial(rule.db_set, "disable", 1),
					"another starts": partial(
						self.make_rule, [self.second_size], **FIXED, rate=1, priority="9"
					),
				}
				paid = self.assert_followed(self.assert_charged(60, 60, a=1, b=1), changes[says])
				self.assertEqual([line[2] for line in paid], [60, 60])

	def test_a_smaller_parcel_costs_the_price_of_the_whole_order(self):
		self.sell_at(60, on_sale=True)
		self.make_rule([self.second_size], min_qty=8)
		paid = self.assert_followed(self.assert_charged(54, a=8), lambda: None, parcel=3)
		self.assertEqual(paid[0][1:3], (8, 54))

	def test_the_parcel_of_an_employee_costs_the_price_of_the_whole_order(self):
		self.sell_at(60, on_sale=True)
		self.make_rule([self.second_size], min_qty=8)
		cart = self.assert_charged(54, a=8).reload()
		cart.submit()
		order = confirm(cart)
		frappe.set_user(make_staff_user(COMMERA_ADMIN))  # who cannot tick the box: it is a manager's
		parcel = build_delivery_note_for_picks(order, {order.items[0].name: 3}, 0.375)
		parcel.insert()
		parcel = frappe.get_doc("Delivery Note", parcel.name)
		parcel.save()
		self.assertEqual((parcel.items[0].qty, parcel.items[0].rate, parcel.ignore_pricing_rule), (3, 54, 1))
		parcel.ignore_pricing_rule = 0  # as Frappe leaves it before the apps are asked
		parcel.run_method("before_validate")
		self.assertEqual(parcel.ignore_pricing_rule, 1)
		frappe.set_user("Administrator")

	def test_the_margin_of_a_rule_is_the_one_paid(self):
		self.sell_at(100, on_sale=True)
		margin = {"discount_percentage": 0, "margin_type": "Amount", "margin_rate_or_amount": 10}
		rule = self.make_rule([self.second_size], **margin)
		cart = self.assert_charged(110, a=1)

		def change():
			rule.db_set("margin_rate_or_amount", 20)
			frappe.clear_document_cache("Pricing Rule", rule.name)

		self.assert_followed(cart, change)

	def test_a_discount_on_the_whole_sale_is_the_one_paid(self):
		self.sell_at(100, on_sale=True)
		for due, change in ((90, "it ends"), (100, "it starts")):
			with self.subTest(change), self.rule_on(**WHOLE_SALE, disable=int(due == 100)) as rule:
				cart = self.fill(a=1)
				self.read_saves(cart)
				self.assertEqual(cart.reload().grand_total, due)
				follow(cart, partial(rule.db_set, "disable", int(due == 90)))
				made = [cart.reload(), *self.get_made_of(cart)]
				self.assertEqual([doc.grand_total for doc in made], [due] * 4)

	def test_a_discount_on_the_whole_sale_leaves_with_its_rule(self):
		self.sell_at(100, on_sale=True)
		with self.rule_on(**WHOLE_SALE) as rule:
			cart = self.fill(a=1)
			self.read_saves(cart)
			self.assertEqual(cart.reload().grand_total, 90)
			cart.submit()
			rule.db_set("disable", 1)
			for due, share in ((100, None), (75, 25)):
				later = self.make_rule([self.second_size], discount_percentage=share) if share else None
				for user in ("Administrator", make_staff_user("Sales User")):
					with self.subTest(due, user=user):
						frappe.set_user(user)
						copy = duplicate(cart)
						self.assertEqual(frappe.get_doc("Quotation", copy.name).save().grand_total, due)
						frappe.set_user("Administrator")
				if later:
					self.drop_rule(later)

	def assert_typed(self, cart, due, **typed):
		"""What a colleague types on an open cart stays at each save of theirs."""
		cart = frappe.get_doc("Quotation", cart.name)
		(cart.items[0] if "rate" in typed else cart).update(typed)
		for _time in range(3):
			self.assertEqual(cart.save().grand_total, due)
			cart = frappe.get_doc("Quotation", cart.name)

	def test_what_a_colleague_takes_off_the_whole_sale_stays(self):
		"""ERPNext brings back to its share what is typed over a rule that only checks, and leaves what is typed under."""
		self.sell_at(100, on_sale=True)
		check = {"validate_applied_rule": 1}
		for says, values, share, due in (
			("a rule ended", {}, 15, 85),
			("over a check", check, 15, 90),
			("under a check", check, 5, 95),
		):
			with self.subTest(says), self.rule_on(**WHOLE_SALE, **values) as rule:
				cart = self.fill(a=1)
				self.read_saves(cart)
				self.assertEqual(cart.reload().grand_total, 100 if values else 90)
				rule.db_set("disable", int(not values))
				self.assert_typed(cart, due, additional_discount_percentage=share)

	def test_what_a_colleague_takes_off_a_line_stays_beside_a_rule_that_sets_no_price(self):
		self.sell_at(100, on_sale=True)
		self.set_list_price(self.other, 5, self.sale_price_list)
		gift = {"price_or_product_discount": "Product", "free_item": self.other, "free_qty": 1}
		typed = {"discount_percentage": 20, "discount_amount": 20, "rate": 80}
		for says, values in (("an article given", gift), ("a check", {"validate_applied_rule": 1})):
			with self.subTest(says), self.rule_on([self.second_size], **values):
				cart = self.fill(a=1)
				self.read_saves(cart)
				self.assertTrue(cart.reload().items[0].pricing_rules)
				self.assert_typed(cart, 80, **typed)

	def open_cart(self):
		"""The cart of a buyer, saved by them and opened by a colleague."""
		cart = self.fill(a=1)
		self.read_saves(cart)
		return cart.reload()

	def assert_saved_at(self, cart, *rates):
		"""A colleague saves it, then saves it again: each time at these rates."""
		for time in range(3):
			cart.save()
			self.assertEqual([flt(row.rate, 2) for row in cart.items], list(rates), f"save {time + 1}")
			cart = frappe.get_doc("Quotation", cart.name)

	def test_a_price_typed_for_an_article_no_list_knows_stays(self):
		self.sell_at(100, on_sale=True)
		frappe.db.delete("Item Price", {"item_code": self.other})
		with self.rule_on(**self.named["group"]) as rule:
			cart = self.open_cart()
			cart.append("items", {"item_code": self.other, "qty": 1, "rate": 70})
			self.assert_saved_at(cart, 90, 70)
			rule.db_set("disable", 1)
			# ERPNext 15 keeps the rules a draft names, ERPNext 16 weighs it again.
			self.assert_saved_at(cart.reload(), 90 if FRAPPE_15 else 100, 70)

	def test_an_article_only_the_first_list_knows_has_its_price(self):
		"""The desk reads the list of the cart alone, and puts the article at 0."""
		self.sell_at(100, on_sale=True)
		frappe.db.delete("Item Price", {"item_code": self.other})
		self.set_list_price(self.other, 50)
		with self.rule_on(**self.named["group"]) as rule:
			cart = self.open_cart()
			at_zero = {"price_list_rate": 0, "rate": 0, "pricing_rules": json.dumps([rule.name])}
			cart.append("items", {"item_code": self.other, "qty": 1, **at_zero})
			self.assert_saved_at(cart, 90, 45)

	def test_a_cart_a_colleague_puts_on_another_list_follows_it(self):
		self.sell_at(120, on_sale=False)
		self.set_list_price(self.second_size, 100, self.sale_price_list)
		currency = frappe.get_cached_value("Price List", self.default_price_list, "currency")
		other = {"doctype": "Price List", "price_list_name": f"ZZ Other {self.suffix}", "selling": 1}
		other = frappe.get_doc({**other, "currency": currency}).insert().name
		self.set_list_price(self.second_size, 80, other)
		for price_list, price in ((other, 80), (self.default_price_list, 120)):
			for says, values, rate in (("a share", {}, price * 0.9), ("a price", {**FIXED, "rate": 60}, 60)):
				with self.subTest(says, price=price), self.rule_on([self.second_size], **values) as rule:
					cart = self.open_cart()
					cart.selling_price_list = price_list
					# What the screen writes: the price of a rule takes the place of the list's.
					listed = {
						"price_list_rate": rate if values else price,
						"discount_amount": 0 if values else price - rate,
					}
					cart.items[0].update({**listed, "rate": rate})
					self.assert_saved_at(cart, rate)
					rule.db_set(
						{"rate_or_discount": "Discount Percentage", "discount_percentage": 20, "rate": 0}
					)
					frappe.clear_document_cache("Pricing Rule", rule.name)
					self.assert_saved_at(cart.reload(), price * 0.8)

	def test_a_cart_a_colleague_puts_on_a_list_that_sells_by_six_is_saved(self):
		"""The list has no price for one piece: the line keeps its own, and the rule is counted from it."""
		self.sell_at(100, on_sale=True)
		currency = frappe.get_cached_value("Price List", self.default_price_list, "currency")
		by_six = {"doctype": "Price List", "price_list_name": f"ZZ Six {self.suffix}", "selling": 1}
		by_six = frappe.get_doc({**by_six, "currency": currency}).insert().name
		self.set_list_price(self.second_size, 80, by_six)
		frappe.db.set_value("Item Price", {"price_list": by_six}, "packing_unit", 6)
		self.set_list_price(self.other, 50, by_six)
		with self.rule_on(**self.named["group"]):
			cart = self.fill(a=1, b=1)
			self.read_saves(cart)
			cart.reload().selling_price_list = by_six
			self.assert_saved_at(cart, 90, 45)
			cart.reload().items[0].qty = 6
			self.assert_saved_at(cart, 72, 45)

	def test_a_cart_a_colleague_puts_in_another_currency_is_converted(self):
		self.sell_at(100, on_sale=True)
		self.make_rule([self.second_size])
		cart = self.open_cart()
		known = {cart.currency, frappe.get_cached_value("Company", cart.company, "default_currency")}
		currency = next(name for name in ("EUR", "USD", "GBP") if name not in known)
		cart.update({"currency": currency, "conversion_rate": flt(cart.plc_conversion_rate) / 2})
		cart.items[0].update({"price_list_rate": 200, "discount_amount": 20, "rate": 180})
		self.assert_saved_at(cart, 180)

	def test_a_discount_larger_than_what_is_left_does_not_refuse_the_cart(self):
		self.sell_at(100, on_sale=True)
		self.make_rule(**WHOLE_SALE, **AMOUNT, discount_amount=150, min_amt=500)
		cart = self.fill(a=5)
		self.read_saves(cart)
		self.assertEqual(cart.reload().grand_total, 350)
		frappe.set_user(self.buyer)
		cart = get_quotation_for_cart(self.take(1), cart, with_session_cart=False)
		self.assertEqual(cart.grand_total, 100)
		frappe.set_user("Administrator")

	def take(self, qty) -> dict:
		return {"items": [{"variant": {"item_code": self.second_size}, "qty": qty}]}

	def test_a_rule_changed_since_is_weighed_from_the_list(self):
		self.sell_at(120, on_sale=True)
		margin = {"discount_percentage": 0, "margin_type": "Amount", "margin_rate_or_amount": 10}
		share = {"rate_or_discount": "Discount Percentage", "discount_percentage": 10, "rate": 0}
		share.update({"margin_type": "", "margin_rate_or_amount": 0})
		for says, values, first in (("a price", {**FIXED, "rate": 60}, 60), ("a margin", margin, 130)):
			with self.subTest(says), self.rule_on([self.second_size], **values) as rule:
				cart = self.assert_charged(first, a=1)
				rule.db_set(share)
				frappe.clear_document_cache("Pricing Rule", rule.name)
				self.assertEqual(self.read_saves(cart.reload()), [[108]] * 3)

	def test_a_rule_that_no_longer_sets_a_price_takes_its_own_away(self):
		self.sell_at(100, on_sale=True)
		self.set_list_price(self.other, 5, self.sale_price_list)
		gift = {"price_or_product_discount": "Product", "free_item": self.other, "free_qty": 1}
		on_the_line = {"apply_on": "Item Code", "items": [{"item_code": self.second_size}]}
		for sold in (on_the_line, WHOLE_SALE):
			for says, becomes in (("an article given", gift), ("a check", {"validate_applied_rule": 1})):
				for by, save in (
					("the buyer", self.save_as_the_buyer),
					("a colleague", lambda cart: cart.save()),
				):
					with self.subTest(says, on=sold["apply_on"], by=by), self.rule_on(**sold) as rule:
						cart = self.fill(a=1)
						self.read_saves(cart)
						self.assertEqual(cart.reload().grand_total, 90)
						rule.db_set(becomes)
						frappe.clear_document_cache("Pricing Rule", rule.name)
						for _time in range(3):
							cart = save(frappe.get_doc("Quotation", cart.name))
							self.assertEqual(cart.grand_total, 100)

	def save_as_the_buyer(self, cart):
		frappe.set_user(self.buyer)
		cart = get_quotation_for_cart(self.take(1), cart, with_session_cart=False)
		frappe.set_user("Administrator")
		return cart

	def test_a_share_and_an_article_given_on_the_whole_sale_both_stay(self):
		self.sell_at(100, on_sale=True)
		self.set_list_price(self.other, 5, self.sale_price_list)
		gift = {"price_or_product_discount": "Product", "free_item": self.other, "free_qty": 1}
		self.make_rule(**WHOLE_SALE)
		self.make_rule(**WHOLE_SALE, **gift)
		cart = self.fill(a=1)
		self.read_saves(cart)
		for _time in range(3):
			cart = frappe.get_doc("Quotation", cart.name).save()
			self.assertEqual((cart.grand_total, [row.is_free_item for row in cart.items]), (90, [0, 1]))

	def get_made_of(self, cart) -> list:
		order = frappe.db.get_value("Sales Order Item", {"prevdoc_docname": cart.name}, "parent")
		note = frappe.db.get_value("Delivery Note Item", {"against_sales_order": order}, "parent")
		invoice = frappe.db.get_value("Sales Invoice Item", {"sales_order": order}, "parent")
		names = {"Sales Order": order, "Delivery Note": note, "Sales Invoice": invoice}
		return [frappe.get_doc(doctype, name) for doctype, name in names.items()]

	def test_what_a_rule_gives_leaves_with_the_order(self):
		self.sell_at(100, on_sale=True)
		self.set_list_price(self.other, 5, self.sale_price_list)
		gift = {"price_or_product_discount": "Product", "free_item": self.other, "free_qty": 1}
		for given, change in ((1, "it ends"), (0, "it starts")):
			with (
				self.subTest(change),
				self.rule_on([self.second_size], **gift, disable=1 - given) as rule,
			):
				cart = self.fill(a=1)
				self.read_saves(cart)
				paid = self.assert_followed(cart, partial(rule.db_set, "disable", given))
				self.assertEqual([line[3] for line in paid], [0, 1][: 1 + given])
				# The returns find what came free by the rules the order names
				named = [row.pricing_rule for row in self.get_made_of(cart)[0].pricing_rules]
				self.assertEqual(named, [rule.name] * given)

	def type_an_order(self, item_code):
		"""An order a colleague types at the desk."""
		order = frappe.new_doc("Sales Order", customer=self.customer, company=get_store_company())
		order.update({"delivery_date": add_days(today(), 2), "selling_price_list": self.default_price_list})
		warehouse = frappe.get_cached_doc("Commera Settings").ecommerce_warehouse
		order.append("items", {"item_code": item_code, "qty": 1, "warehouse": warehouse})
		order.insert(ignore_permissions=True)
		return order

	def test_an_order_a_colleague_types_is_weighed_by_the_erp(self):
		self.sell_at(100, on_sale=False)
		self.make_rule([self.second_size])
		order = self.type_an_order(self.second_size)
		self.assertEqual((order.items[0].rate, order.ignore_pricing_rule), (90, 0))

	def test_an_order_of_the_shop_and_one_of_the_desk_together_keep_each_their_price(self):
		self.sell_at(100, on_sale=False)
		self.set_list_price(self.other, 50, self.default_price_list)
		self.make_rule([self.other])
		typed = self.type_an_order(self.other)
		typed.submit()
		cart = self.assert_charged(100, a=1).reload()
		cart.submit()
		order = confirm(cart)
		self.make_rule([self.second_size])  # it starts once the cart is paid
		for make in (make_delivery_note, make_sales_invoice):
			for first, second in ((order, typed), (typed, order)):
				with self.subTest(make.__name__, last=second.name):
					doc = make(second.name, make(first.name))
					doc.insert(ignore_permissions=True)
					doc = frappe.get_doc(doc.doctype, doc.name)
					doc.save(ignore_permissions=True)
					rates = {row.item_code: row.rate for row in doc.items}
					self.assertEqual(rates, {self.second_size: 100, self.other: 45})

	def pay_then_change_the_rules(self, **values):
		"""A cart paid under the rule given, which has made way for a quarter off since."""
		rule = self.make_rule([self.second_size], **values)
		cart = self.fill(a=1)
		self.read_saves(cart)
		cart.reload().submit()
		rule.db_set("disable", 1)
		return cart, self.make_rule([self.second_size], discount_percentage=25)

	def test_the_copy_of_a_paid_cart_is_a_cart_again(self):
		"""ERPNext 15 keeps the rules a draft names, ERPNext 16 weighs it again. Never the new one over the price the old one set."""
		self.sell_at(120, on_sale=True)
		margin = {"discount_percentage": 0, "margin_type": "Amount", "margin_rate_or_amount": 10}
		employee = make_staff_user("Sales User")
		for says, values, paid in (
			("a price", {**FIXED, "rate": 60}, 60),
			("a margin", margin, 130),
			("a share", {}, 108),
		):
			cart, later = self.pay_then_change_the_rules(**values)
			self.assertEqual(cart.items[0].rate, paid)
			for user in ("Administrator", employee):
				with self.subTest(says, user=user):
					frappe.set_user(user)
					copy = duplicate(cart)
					copy = frappe.get_doc("Quotation", copy.name).save()
					self.assertEqual(copy.items[0].rate, paid if FRAPPE_15 else 90)
					self.assertEqual(copy.ignore_pricing_rule, 0)
					frappe.set_user(self.buyer)
					again = get_quotation_for_cart(
						self.take(1), frappe.get_doc("Quotation", copy.name), with_session_cart=False
					)
					self.assertEqual(again.items[0].rate, 90)
					frappe.set_user("Administrator")
			self.drop_rule(later)

	def test_the_copy_an_employee_validates_is_billed_at_its_price(self):
		self.sell_at(120, on_sale=True)
		cart, _later = self.pay_then_change_the_rules(**FIXED, rate=60)
		frappe.set_user(make_staff_user("Sales User"))
		copy = duplicate(cart)
		frappe.set_user("Administrator")
		rate = 60 if FRAPPE_15 else 90
		self.assertEqual(copy.items[0].rate, rate)
		lines = follow(copy, lambda: None)
		self.assertEqual({doctype: rows[0][2] for doctype, rows in lines.items()}, dict.fromkeys(lines, rate))

	def test_the_copy_of_an_order_of_the_shop_costs_what_the_order_did(self):
		self.sell_at(120, on_sale=True)
		cart, _later = self.pay_then_change_the_rules(**FIXED, rate=60)
		order = confirm(cart)
		for user in ("Administrator", make_staff_user("Sales User")):
			with self.subTest(user=user):
				frappe.set_user(user)
				copy = duplicate(order)
				copy = frappe.get_doc("Sales Order", copy.name).save()
				self.assertEqual((copy.items[0].rate, copy.ignore_pricing_rule), (60, 1))
				frappe.set_user("Administrator")

	def test_the_screen_does_not_weigh_an_order_of_the_shop_again(self):
		self.sell_at(120, on_sale=True)
		cart, later = self.pay_then_change_the_rules()
		order = weigh_as_the_desk(draft_order(cart), later)
		self.assertEqual((order.items[0].rate, order.grand_total), (108, 108))

	def test_an_employee_may_still_change_the_order_of_a_cart(self):
		self.sell_at(120, on_sale=True)
		self.make_rule([self.second_size])
		cart = self.assert_charged(108, a=1).reload()
		cart.submit()
		order = draft_order(cart)
		frappe.set_user(make_staff_user(COMMERA_ADMIN))
		order = frappe.get_doc(json.loads(order.as_json()))  # the browser
		order.items[0].update({"qty": 3, "rate": 100})
		order.save()
		self.assertEqual((order.items[0].qty, order.items[0].rate, order.grand_total), (3, 100, 300))
		frappe.set_user("Administrator")
