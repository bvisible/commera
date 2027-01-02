# //// Neoffice — added file (no upstream equivalent)
"""A line of an open cart costs 0.00 when somebody or something gives it. One that lost its price is never ordered for nothing."""

from functools import partial
from unittest.mock import Mock, patch

import frappe
from frappe.utils.data import flt

from commera.api.admin.fulfilment import record_payment
from commera.checkout import lines_at_zero, neo_payments
from commera.checkout.cod import COD_PAYMENT_MODE
from commera.checkout.refusals import CheckoutPriceChangedError
from commera.commera_b2b.offline import ACCOUNT, CHOICE_FIELD, place_offline_order
from commera.customers.party import clear_user_party_cache
from commera.discounts.codes import add_code, get_code_discount
from commera.sdk import cart as cart_sdk
from commera.sdk import checkout
from commera.tests import ignore_erp_rule_options, shop_discounts
from commera.tests import test_loyalty_points as loyalty
from commera.tests import test_payment_hooks as hooks
from commera.tests.test_admin_orders import acting_as
from commera.tests.test_checkout_charges import ShippingRuleTestCase
from commera.tests.test_gift_cards import make_card
from commera.tests.test_sdk_checkout import BILLING_ADDRESS
from commera.tests.test_swiss_payments import ensure_bank_account

try:
	from frappe.tests.roles import as_role
except ImportError:  # upstream Frappe, which the second CI lane runs, has no personas
	from contextlib import nullcontext as as_role

LOST = {
	"rate": 0,
	"amount": 0,
	"net_rate": 0,
	"net_amount": 0,
	"discount_percentage": 100,
	"discount_amount": 100,
}


class LinesAtZeroCase(ShippingRuleTestCase):
	"""A shopper's cart: an article at 100.00, another at 60.00, no delivery to pay."""

	def setUp(self):
		super().setUp()
		self.set_settings(shipping_rule=None, cod_enabled=1, cod_charge=0, custom_checkout_terms=None)
		ignore_erp_rule_options(self)
		frappe.db.set_value("Pricing Rule", {"disable": 0}, "disable", 1)  # the site's own
		self.item, self.other = self.create_item(sale_rate=100), self.create_item(sale_rate=60)
		for item in (self.item, self.other):
			self.list_item(item)
		frappe.set_user(self.shopper)

	def fill(self, *items) -> dict:
		cart_sdk.add_lines([{"item_code": item, "qty": 1} for item in items])
		return self.give_the_address()

	def give_the_address(self) -> dict:
		state = checkout.set_addresses(BILLING_ADDRESS)
		self.cart = state["cart"]
		return state

	def rates(self, doctype="Quotation", name=None) -> dict:
		filters = {"parent": name or self.cart, "parenttype": doctype}
		rows = frappe.get_all(f"{doctype} Item", filters, ["item_code", "rate"])
		return {row.item_code: flt(row.rate) for row in rows}

	def place(self, state, method=COD_PAYMENT_MODE) -> dict:
		"""What the order costs, line by line, and in all."""
		total = state["summary"]["total"]
		session = checkout.start_payment(method if total else "", total, state["version"])
		order = checkout.complete(session["reference_id"])["order"]
		self.order = order["name"]
		return {**self.rates("Sales Order", order["name"]), "total": flt(order["grand_total"])}

	def create_code(self, **values) -> str:
		frappe.set_user("Administrator")
		currency = frappe.get_cached_value("Company", self.company, "default_currency")
		rule = {
			"title": f"ZZ {frappe.generate_hash(length=6)}",
			"value_type": "Percentage",
			"currency": currency,
		}
		discount = shop_discounts.create({**rule, **values})
		code = add_code(discount, f"zz{frappe.generate_hash(length=8)}")
		frappe.set_user(self.shopper)
		return code

	def on_the_article(self, value) -> dict:
		target = {"role": "Applies To", "target_type": "Item", "target": self.item}
		named = {
			"discount_type": "Amount Off Products",
			"applies_to": "Specific Products",
			"targets": [target],
		}
		return {**named, "value": value}

	def make_erp_rule(self, share, **values):
		rule = {"doctype": "Pricing Rule", "title": "ZZ at zero", "selling": 1, "apply_on": "Item Code"}
		rule["currency"] = frappe.get_cached_value("Company", self.company, "default_currency")
		given = {"rate_or_discount": "Discount Percentage", "discount_percentage": share}
		doc = frappe.get_doc({**rule, **given, **values, "items": [{"item_code": self.item}]})
		return doc.insert(ignore_permissions=True)


class TestTheAddressGivenAgain(LinesAtZeroCase):
	"""« Continue » pressed three times at the checkout: ERPNext took the line for one given for free."""

	def assert_kept(self, rate, total):
		for turn in range(3):
			state = self.give_the_address()
			self.assertEqual(
				(self.rates(), state["summary"]["total"]), ({self.item: rate}, total), f"turn {turn}"
			)
		self.assertEqual(self.place(state), {self.item: rate, "total": total})

	def test_an_article_keeps_its_price(self):
		self.fill(self.item)
		self.assert_kept(100, 100)

	def test_the_order_is_paid_and_billed_at_the_price_of_the_cart(self):
		self.fill(self.item, self.other)
		for _time in range(2):
			state = self.give_the_address()
		prices = {self.item: 100, self.other: 60}
		self.assertEqual(self.place(state), {**prices, "total": 160})
		with patch.object(hooks, "COMPANY", self.company):
			ensure_bank_account()
		with acting_as("client_admin"):
			payment = record_payment(self.order, 160, "Bank transfer")["payment_entry"]
		frappe.set_user("Administrator")
		payment = frappe.get_doc("Payment Entry", payment)
		self.assertEqual([row.reference_doctype for row in payment.references], ["Sales Invoice"])
		invoice = frappe.get_doc("Sales Invoice", payment.references[0].reference_name)
		self.assertEqual(self.rates("Sales Invoice", invoice.name), prices)
		self.assertEqual(
			(payment.received_amount, invoice.grand_total, invoice.outstanding_amount), (160, 160, 0)
		)

	def test_a_rule_of_the_erp_keeps_its_share(self):
		self.make_erp_rule(10)
		self.fill(self.item)
		self.assert_kept(90, 90)

	def test_a_code_on_the_article_keeps_its_share(self):
		self.fill(self.item)
		cart_sdk.add_discount_code(self.create_code(**self.on_the_article(10)))
		self.assert_kept(90, 90)

	def test_a_code_on_the_order_keeps_its_share(self):
		self.fill(self.item)
		whole = {"discount_type": "Amount Off Order", "applies_to": "All Products", "value": 10}
		cart_sdk.add_discount_code(self.create_code(**whole))
		self.assert_kept(100, 90)

	def test_a_code_that_gives_the_whole_order_leaves_it_free(self):
		whole = {"discount_type": "Amount Off Order", "applies_to": "All Products", "value": 100}
		self.fill(self.item)
		cart_sdk.add_discount_code(self.create_code(**whole))
		self.assert_kept(100, 0)

	def test_a_gift_card_pays_its_part(self):
		card = make_card(30)
		self.fill(self.item)
		cart_sdk.add_discount_code(card.code)
		self.assert_kept(100, 70)

	def test_the_points_pay_theirs(self):
		customer = self.fill(self.item) and frappe.db.get_value("Quotation", self.cart, "party_name")
		name = f"ZZ {frappe.generate_hash(length=6)}"
		frappe.set_user("Administrator")
		with patch.object(loyalty, "PROGRAM", name), patch.object(hooks, "COMPANY", self.company):
			loyalty.ensure_program()
			frappe.db.set_single_value(loyalty.SETTINGS, {"enabled": 1, "loyalty_program": name})
			frappe.db.set_value("Customer", customer, "loyalty_program", name)
			loyalty.give_points(customer, 500)
		clear_user_party_cache()
		frappe.set_user(self.shopper)
		cart_sdk.set_loyalty_points(200)
		self.assert_kept(100, 90)

	def test_what_a_rule_gives_stays_given(self):
		self.make_erp_rule(100)
		self.fill(self.item)
		self.assert_kept(0, 0)

	def test_what_a_code_gives_stays_given(self):
		self.fill(self.item)
		cart_sdk.add_discount_code(self.create_code(**self.on_the_article(100)))
		self.assert_kept(0, 0)


class TestALineThatLostItsPrice(LinesAtZeroCase):
	def lose_the_price(self, state, paid=100) -> dict:
		"""The cart ERPNext saved until 25.12.2026: nothing says why the line is at 0.00."""
		frappe.db.set_value("Quotation Item", {"parent": self.cart, "item_code": self.item}, LOST)
		cart = frappe.get_doc("Quotation", self.cart)
		left = state["summary"]["total"] - paid
		totals = ("total", "net_total", "grand_total", "base_grand_total")
		cart.db_set({**dict.fromkeys(totals, left), "rounded_total": left if cart.rounded_total else 0})
		frappe.clear_document_cache("Quotation", self.cart)
		state = checkout.get()
		self.assertEqual(state["summary"]["total"], left)
		return state

	def refuse(self, state, says, error=CheckoutPriceChangedError):
		# Its new price is committed before the message; a test must not commit its fixtures.
		with patch.object(frappe.db, "commit"), self.assertRaisesRegex(error, says):
			self.place(state)
		self.assertFalse(frappe.db.exists("Sales Order Item", {"prevdoc_docname": self.cart}))

	def test_it_is_weighed_again_and_shown_before_it_is_ordered(self):
		for items, total in (((self.item,), 100), ((self.item, self.other), 160)):
			with self.subTest(items=len(items)):
				self.refuse(self.lose_the_price(self.fill(*items)), rf"has changed to .*{total}\.00")
				state = checkout.get()
				self.assertEqual(self.rates()[self.item], 100)
				self.assertEqual(self.place(state)["total"], total)
				frappe.set_user(self.shopper)

	def test_a_rule_or_a_code_that_gives_a_part_of_it_does_not_explain_it(self):
		"""Named on the line, a rule passed for the one that gave all of it. One of them only checks what a colleague types."""
		code = self.create_code(**self.on_the_article(10))
		checks = {"validate_applied_rule": 1, "rule_description": "ZZ only checks"}
		for says, paid, give in (
			("a rule", 90, partial(self.make_erp_rule, 10)),
			("a rule that only checks", 100, partial(self.make_erp_rule, 10, **checks)),
			("a code", 90, None),
		):
			with self.subTest(says):
				rule = give and give()
				state = self.fill(self.item)
				if not rule:
					cart_sdk.add_discount_code(code)
					state = self.give_the_address()
				self.assertEqual(state["summary"]["total"], paid)
				self.refuse(self.lose_the_price(state, paid), rf"has changed to .*{paid}\.00")
				self.assertEqual(self.place(checkout.get())["total"], paid)
				if rule:
					rule.db_set("disable", 1)
				frappe.set_user(self.shopper)

	def test_a_payment_opened_without_its_price_is_closed(self):
		state = self.fill(self.item, self.other)
		opened = frappe._dict(name="ZZ", status="Pending", release_if_unpaid=Mock(return_value=True))
		state = self.lose_the_price(state)
		with patch.object(lines_at_zero, "get_pending_cart_payment_requests", return_value=[opened]):
			self.refuse(state, r"has changed to .*160\.00")
		opened.release_if_unpaid.assert_called_once_with()

	def test_an_order_of_the_partner_api_is_left_to_its_caller_to_undo(self):
		self.lose_the_price(self.fill(self.item))
		cart = frappe.get_doc("Quotation", self.cart)
		cart.flags.partner_order = True
		with patch.object(frappe.db, "commit") as commit, self.assertRaises(CheckoutPriceChangedError):
			lines_at_zero.refuse_lost_prices(cart)
		commit.assert_not_called()

	def test_the_order_of_the_partner_api_says_so_to_the_checkout(self):
		self.fill(self.item)
		frappe.db.set_value("Quotation", self.cart, CHOICE_FIELD, ACCOUNT)
		for order in (None, {"draft": True, "dry_run": True}):
			with (
				self.subTest(order),
				patch("commera.checkout.review.validate_cart_market", side_effect=StopIteration) as asked,
				self.assertRaises(StopIteration),
			):
				place_offline_order(self.cart, ACCOUNT, partner_order=order)
			self.assertEqual(asked.call_args.args[0].flags.partner_order, bool(order))

	def test_one_that_stays_at_nothing_is_refused_by_its_name(self):
		state = self.lose_the_price(self.fill(self.item, self.other))
		opened = frappe._dict(name="ZZ", status="Pending", release_if_unpaid=Mock(return_value=True))
		with (
			patch.object(lines_at_zero, "put_back_on_the_scale"),
			patch.object(lines_at_zero, "get_pending_cart_payment_requests", return_value=[opened]),
		):
			self.refuse(state, "is not available in this market", frappe.ValidationError)
		opened.release_if_unpaid.assert_called_once_with()

	def test_one_another_app_takes_off_when_the_cart_is_weighed_is_gone(self):
		"""The option of a reservation that is over: the theme takes it off at every save."""
		state = self.lose_the_price(self.fill(self.item, self.other))

		def take_off(cart):
			cart.items = [row for row in cart.items if row.item_code != self.item]

		with patch("commera.orders.given_lines.mark_gifts", take_off):
			self.refuse(state, r"has changed to .*60\.00")
		self.assertEqual(self.rates(), {self.other: 60})

	def test_the_confirmation_of_a_method_paid_later_refuses_it_too(self):
		state = self.fill(self.item, self.other)
		session = checkout.start_payment(COD_PAYMENT_MODE, 160, state["version"])
		self.lose_the_price(state)
		with patch.object(frappe.db, "commit"), self.assertRaises(CheckoutPriceChangedError):
			checkout.complete(session["reference_id"])
		self.assertEqual(self.rates(), {self.item: 100, self.other: 60})

	def test_a_quote_of_the_seller_is_left_as_it_is(self):
		self.lose_the_price(self.fill(self.item))
		quote = frappe.get_doc("Quotation", self.cart)
		quote.order_type = "Sales"
		neo_payments.validate_lines(quote)


class TestAnArticleGivenAway(LinesAtZeroCase):
	def test_a_code_that_is_over_is_named_and_not_a_price_lost(self):
		code = self.create_code(**self.on_the_article(100))
		self.fill(self.item, self.other)
		cart_sdk.add_discount_code(code)
		state = self.give_the_address()
		self.assertEqual(self.rates(), {self.item: 0, self.other: 60})
		frappe.db.set_value("Pricing Rule", get_code_discount(code), "disable", 1)
		frappe.clear_document_cache("Pricing Rule", get_code_discount(code))
		with patch.object(frappe.db, "commit"), self.assertRaises(frappe.ValidationError) as refused:
			self.place(state)
		self.assertNotIn("has changed to", str(refused.exception))
		self.assertEqual(self.place(checkout.get())["total"], 160)

	def test_a_free_option_of_a_reservation_is_given(self):
		"""The theme prices it itself, whatever the list says."""
		row = frappe._dict(rate=0, custom_code_discount=0, pricing_rules=None, booking_extra_of="ZZ")
		self.assertTrue(lines_at_zero.is_given(frappe._dict(), row))
		self.assertFalse(
			lines_at_zero.is_given(frappe._dict(), row.update({"booking_extra_of": None}) or row)
		)

	def test_what_a_colleague_gives_stays_given(self):
		for given in ({"discount_percentage": 100}, {"discount_amount": 100}):
			with self.subTest(given):
				self.fill(self.item, self.other)
				frappe.set_user("Administrator")
				with as_role("sales_user"):
					cart = frappe.get_doc("Quotation", self.cart)
					next(row for row in cart.items if row.item_code == self.item).update({**given, "rate": 0})
					cart.save()
				frappe.set_user(self.shopper)
				paid = {self.item: 0, self.other: 60, "total": 60}
				self.assertEqual(self.place(checkout.get()), paid)
				frappe.set_user(self.shopper)

	def test_a_colleague_who_saves_a_line_already_at_nothing_does_not_give_it(self):
		self.fill(self.item, self.other)
		frappe.db.set_value("Quotation Item", {"parent": self.cart, "item_code": self.item}, LOST)
		frappe.set_user("Administrator")
		with as_role("sales_user"):
			cart = frappe.get_doc("Quotation", self.cart).save()
		self.assertEqual([row.item_code for row in lines_at_zero.get_sold_at_zero(cart)], [self.item])

	def test_a_copy_of_a_cart_gives_nothing_and_a_price_put_back_ends_the_gift(self):
		self.fill(self.item, self.other)
		frappe.set_user("Administrator")
		with as_role("sales_user"):
			cart = frappe.get_doc("Quotation", self.cart)
			line = next(row for row in cart.items if row.item_code == self.item)
			line.update({"discount_percentage": 100, "rate": 0})
			cart.save()
			self.assertEqual(lines_at_zero.get_sold_at_zero(cart), [])
			copy = frappe.copy_doc(cart).insert()
			self.assertEqual([row.item_code for row in lines_at_zero.get_sold_at_zero(copy)], [self.item])
			cart = frappe.get_doc("Quotation", self.cart)
			line = next(row for row in cart.items if row.item_code == self.item)
			line.update({"discount_percentage": 0, "discount_amount": 0, "rate": 100})
			cart.save()
		self.assertFalse(frappe.db.exists("Comment", {"reference_name": self.cart, "subject": line.name}))

	def test_an_article_its_list_sells_for_nothing_is_ordered(self):
		frappe.set_user("Administrator")
		prices = {"item_code": self.item, "price_list": self.sale_price_list}
		frappe.db.set_value("Item Price", prices, "price_list_rate", 0)
		frappe.set_user(self.shopper)
		state = self.fill(self.item, self.other)
		self.assertEqual(self.place(state), {self.item: 0, self.other: 60, "total": 60})

	def test_an_article_another_app_sells_for_nothing_is_ordered(self):
		def sell_for_nothing(quotation):
			for row in quotation.items:
				if row.item_code == self.item:
					row.price_list_rate = row.rate = 0

		with (
			patch("commera.checkout.prices.price_choice_lines", sell_for_nothing),
			patch.object(lines_at_zero, "price_choice_lines", sell_for_nothing),
		):
			state = self.fill(self.item, self.other)
			self.assertEqual(self.place(state), {self.item: 0, self.other: 60, "total": 60})
