# //// Neoffice — added file (no upstream equivalent). Loyalty points on the shop (commera_loyalty).
"""The points are the ones ERPNext holds. The shop shows the balance, takes points off the cart as a line of
the totals (the tax is unchanged, as points are a way to pay), holds them while the order waits for its invoice,
and ERPNext books their use on that invoice."""

import frappe
from frappe.utils.data import add_days, flt, today

from commera.api.admin.orders import get_order_charges
from commera.cart_charges import get_charge_summary
from commera.checkout.payments import (  # //// Neoffice — moved by upstream
	get_checkout_payment_methods,
	place_order,
)
from commera.commera_loyalty import points
from commera.core import COD_PAYMENT_MODE, clear_user_party_cache
from commera.tests import test_payment_hooks as hooks
from commera.tests.test_gift_cards import GiftCardCartCase, make_card
from commera.tests.test_offline_payments import make_staff
from commera.tests.test_swiss_payments import ensure_bank_account

PROGRAM = "ZZ Shop Points"
EXPENSE = "ZZ Loyalty Expense"
GATEWAY = "Wire Transfer"  # a mode of payment ERPNext ships with
FACTOR = 0.05  # one point is worth 5 centimes
SETTINGS = "Commera Loyalty Settings"


def ensure_program() -> str:
	company = hooks.COMPANY
	account = frappe.db.get_value("Account", {"company": company, "account_name": EXPENSE})
	if not account:
		parent = frappe.db.get_value("Account", {"company": company, "root_type": "Expense", "is_group": 1})
		values = {"doctype": "Account", "account_name": EXPENSE, "parent_account": parent, "company": company}
		account = frappe.get_doc(values).insert(ignore_permissions=True).name
	if not frappe.db.exists("Loyalty Program", PROGRAM):
		frappe.get_doc(
			{
				"doctype": "Loyalty Program",
				"loyalty_program_name": PROGRAM,
				"loyalty_program_type": "Single Tier Program",
				"from_date": add_days(today(), -30),
				"company": company,
				"conversion_factor": FACTOR,
				"expense_account": account,
				"cost_center": frappe.get_cached_value("Company", company, "cost_center"),
				"collection_rules": [{"tier_name": "Member", "collection_factor": 10, "min_spent": 0}],
			}
		).insert(ignore_permissions=True)
	return PROGRAM


def give_points(customer, amount):
	"""Points earned earlier, as ERPNext writes them."""
	frappe.get_doc(
		{
			"doctype": "Loyalty Point Entry",
			"loyalty_program": PROGRAM,
			"customer": customer,
			"loyalty_points": amount,
			"invoice_type": "Sales Invoice",  # mandatory since ERPNext 16
			"expiry_date": add_days(today(), 365),
			"posting_date": today(),
			"company": hooks.COMPANY,
		}
	).insert(ignore_permissions=True)


def balance_of(customer) -> int:
	return (points.get_balance(customer, hooks.COMPANY) or {}).get("points", 0)


class PointsCase(GiftCardCartCase):
	"""A shopper's cart with 500 points to spend."""

	create_shopper_user = hooks.TestPaymentHookIdempotency.create_shopper_user

	def setUp(self):
		super().setUp()
		ensure_program()
		settings = frappe.get_doc(SETTINGS)
		settings.update({"enabled": 1, "loyalty_program": PROGRAM, "show_to_guests": 0})
		settings.save(ignore_permissions=True)
		frappe.db.set_value("Customer", self.customer, "loyalty_program", PROGRAM)
		give_points(self.customer, 500)

	def total(self) -> float:
		return flt(self.quotation.rounded_total or self.quotation.grand_total)

	def with_points(self, amount):
		frappe.set_user(make_staff())  # setUp restores the user
		quotation = frappe.get_doc("Quotation", self.quotation.name)
		quotation.custom_loyalty_points = amount
		quotation.save()
		return quotation


class TestPointsBalance(PointsCase):
	def test_the_balance_is_shown_by_tens_with_its_value(self):
		give_points(self.customer, 7)
		balance = points.get_balance(self.customer, hooks.COMPANY)
		self.assertEqual((balance["points"], balance["usable"], balance["value"]), (507, 500, 25))

	def test_a_shop_that_does_not_offer_points_offers_none(self):
		frappe.db.set_single_value(SETTINGS, "enabled", 0)
		self.assertIsNone(points.get_balance(self.customer, hooks.COMPANY))

	def test_a_customer_without_a_program_has_no_points(self):
		frappe.db.set_value("Customer", self.customer, "loyalty_program", None)
		self.assertIsNone(points.get_balance(self.customer, hooks.COMPANY))


class TestPointsOnTheCart(PointsCase):
	def test_points_take_their_value_off_the_total_and_leave_the_tax(self):
		tax = flt(self.quotation.total_taxes_and_charges)
		total = self.total()
		quotation = self.with_points(200)
		self.assertEqual(flt(quotation.rounded_total or quotation.grand_total, 2), flt(total - 10, 2))
		rows = [row for row in quotation.taxes if row.commera_cart_charge == "loyalty"]
		self.assertEqual([flt(row.tax_amount) for row in rows], [-10])
		self.assertEqual(flt(quotation.total_taxes_and_charges, 2), flt(tax - 10, 2))
		self.assertEqual(flt(quotation.custom_loyalty_amount), 10)

	def test_saving_again_takes_the_points_once(self):
		total = self.total()
		quotation = self.with_points(200)
		quotation.save()
		self.assertEqual(flt(quotation.grand_total, 2), flt(total - 10, 2))
		self.assertEqual(len([row for row in quotation.taxes if row.commera_cart_charge == "loyalty"]), 1)

	def test_points_taken_back_leave_the_cart_at_its_price(self):
		total = self.total()
		quotation = self.with_points(200)
		quotation.custom_loyalty_points = 0
		quotation.save()
		self.assertEqual(flt(quotation.grand_total, 2), total)
		self.assertFalse([row for row in quotation.taxes if row.commera_cart_charge == "loyalty"])

	def test_a_summary_lists_the_points_with_the_discounts_not_with_the_taxes(self):
		before = get_charge_summary(self.quotation)
		summary = get_charge_summary(self.with_points(200))
		self.assertEqual(
			summary["discounts"], [*before["discounts"], {"label": "Loyalty points", "amount": 10}]
		)
		self.assertEqual(summary["taxes"], before["taxes"])
		self.assertEqual(flt(summary["subtotal"], 2), flt(before["subtotal"], 2))
		self.assertEqual(flt(summary["total"], 2), flt(before["total"] - 10, 2))

	def test_points_that_pay_everything_need_no_gateway(self):
		give_points(self.customer, 100000)
		quotation = self.with_points(100000)
		self.assertEqual(flt(quotation.rounded_total or quotation.grand_total, 2), 0)
		frappe.set_user("Guest")
		self.assertEqual(get_checkout_payment_methods(quotation), ["Loyalty Points"])

	def test_the_balance_is_not_exceeded(self):
		quotation = self.with_points(900)
		self.assertEqual(quotation.custom_loyalty_points, 500)
		self.assertEqual(flt(quotation.custom_loyalty_amount), 25)

	def test_points_pay_no_more_than_the_cart(self):
		give_points(self.customer, 100000)
		total = self.total()
		quotation = self.with_points(100000)
		self.assertLessEqual(flt(quotation.custom_loyalty_amount), total)
		self.assertGreater(flt(quotation.grand_total), -0.001)

	def shopper(self) -> str:
		user = self.create_shopper_user(self.contact_email)
		customer = frappe.get_doc("Customer", self.customer)
		customer.append("portal_users", {"user": user})
		customer.save(ignore_permissions=True)
		clear_user_party_cache()
		return user

	def shopping_cart(self, user=None):
		return frappe.get_doc(
			{
				"doctype": "Commera Cart",
				"cart_key": frappe.generate_hash(length=20),
				"user": user,
				"lines": [{"item_code": self.item_code, "qty": 1, "selected": 1}],
			}
		)

	def test_a_gift_card_takes_the_place_of_the_points(self):
		cart = self.shopping_cart()
		cart.custom_loyalty_points = 200
		cart.add_discount_code(make_card(30).code)
		self.assertFalse(cart.custom_loyalty_points)

	def test_points_take_the_place_of_a_gift_card(self):
		cart = self.shopping_cart(self.shopper())
		cart.add_discount_code(make_card(30).code)
		points.set_cart_points(cart, 200)
		self.assertEqual((cart.custom_loyalty_points, cart.custom_gift_card), (200, None))

	def test_a_cart_with_no_customer_takes_no_points(self):
		cart = self.shopping_cart()
		with self.assertRaisesRegex(frappe.ValidationError, "points"):
			points.set_cart_points(cart, 200)

	def test_a_cart_shows_the_points_it_takes(self):
		cart = self.shopping_cart(self.shopper())
		total = cart.get_priced_cart()["total"]
		points.set_cart_points(cart, 200)
		priced = cart.get_priced_cart()
		self.assertEqual(flt(priced["total"], 2), flt(total - 10, 2))
		self.assertEqual(priced["loyalty"]["points"], 500)
		self.assertEqual((priced["loyalty"]["used"], priced["loyalty"]["used_value"]), (200, 10))


class TestPointsOnTheOrder(PointsCase):
	def setUp(self):
		super().setUp()
		ensure_bank_account()
		mode = frappe.get_doc("Mode of Payment", GATEWAY)
		if not any(row.company == hooks.COMPANY for row in mode.accounts):
			account = {"company": hooks.COMPANY, "default_account": hooks.DEFAULT_CASH_ACCOUNT}
			mode.append("accounts", account)
			mode.save(ignore_permissions=True)

	def place(self, used=200, mode=COD_PAYMENT_MODE, gateway_amount=None):
		quotation = self.with_points(used)
		frappe.set_user("Guest")
		order = place_order(quotation, mode, gateway_amount, "ZZ-REF" if gateway_amount else None)
		frappe.set_user("Administrator")
		return frappe.get_doc("Sales Order", order.name)

	def test_the_order_holds_the_points(self):
		total = self.total()
		order = self.place()
		self.assertEqual((order.custom_loyalty_points, flt(order.custom_loyalty_amount)), (200, 10))
		self.assertEqual(flt(order.rounded_total or order.grand_total, 2), flt(total - 10, 2))
		self.assertEqual(balance_of(self.customer), 300)

	def test_the_invoice_books_the_points_once_and_is_paid(self):
		total = self.total()
		order = self.place(200, GATEWAY, total - 10)
		name = frappe.db.get_value(
			"Sales Invoice Item", {"sales_order": order.name, "docstatus": 1}, "parent"
		)
		invoice = frappe.get_doc("Sales Invoice", name)
		self.assertEqual(flt(invoice.rounded_total or invoice.grand_total, 2), total)
		self.assertEqual((invoice.loyalty_points, flt(invoice.loyalty_amount)), (200, 10))
		self.assertEqual(flt(invoice.outstanding_amount), 0)
		booked = frappe.get_all(
			"GL Entry",
			filters={"voucher_no": invoice.name, "account": invoice.loyalty_redemption_account},
			pluck="debit",
		)
		self.assertEqual([flt(value) for value in booked], [10])
		earned = frappe.db.get_value(
			"Loyalty Point Entry", {"invoice": invoice.name, "loyalty_points": [">", 0]}, "loyalty_points"
		)
		self.assertEqual(balance_of(self.customer), 300 + earned)

	def test_the_order_screen_keeps_the_tax_apart_from_the_points(self):
		tax = flt(self.quotation.total_taxes_and_charges)
		charges = get_order_charges(self.place())
		self.assertEqual(flt(charges["tax"], 2), flt(tax - charges["shipping"], 2))
		self.assertEqual(flt(charges["loyalty"], 2), -10)

	def test_a_partial_invoice_keeps_the_rest_of_the_points_held(self):
		from erpnext.selling.doctype.sales_order.sales_order import make_sales_invoice

		give_points(self.customer, 100000)
		# The class rolls back once: the factor is put back for the tests that follow.
		self.addCleanup(frappe.clear_document_cache, "Loyalty Program", PROGRAM)
		self.addCleanup(frappe.db.set_value, "Loyalty Program", PROGRAM, "conversion_factor", FACTOR)
		frappe.db.set_value("Loyalty Program", PROGRAM, "conversion_factor", 1)
		frappe.clear_document_cache("Loyalty Program", PROGRAM)
		frappe.set_user(make_staff())
		quotation = frappe.get_doc("Quotation", self.quotation.name)
		quotation.items[0].qty = 2
		quotation.save()
		self.quotation = quotation
		# More than one of the two items, less than both: an order points pay in full is invoiced at once.
		order = self.place(int(self.total() * 3 / 4))
		held = order.custom_loyalty_points
		self.assertEqual(balance_of(self.customer), 100500 - held)
		frappe.set_user(make_staff())
		invoice = make_sales_invoice(order.name)
		invoice.items[0].qty = 1
		invoice.insert()
		invoice.submit()
		frappe.set_user("Administrator")
		self.assertLess(invoice.loyalty_points, held)
		earned = frappe.db.get_value(
			"Loyalty Point Entry", {"invoice": invoice.name, "loyalty_points": [">", 0]}, "loyalty_points"
		)
		self.assertEqual(balance_of(self.customer), 100500 - held + (earned or 0))

	def test_a_cancelled_order_gives_the_points_back(self):
		order = self.place()
		frappe.set_user(make_staff())
		frappe.get_doc("Sales Order", order.name).cancel()
		frappe.set_user("Administrator")
		self.assertEqual(balance_of(self.customer), 500)

	def test_a_duplicate_of_the_order_takes_no_points(self):
		order = self.place()
		frappe.set_user(make_staff())
		copy = frappe.copy_doc(order)
		copy.insert()
		frappe.set_user("Administrator")
		self.assertFalse(copy.custom_loyalty_points)
		self.assertEqual(flt(copy.grand_total, 2), self.total())

	def test_an_order_paid_later_refuses_points_already_gone(self):
		quotation = self.with_points(200)
		give_points(self.customer, -400)
		frappe.set_user("Guest")
		with self.assertRaisesRegex(frappe.ValidationError, "points"):
			place_order(quotation, COD_PAYMENT_MODE, None, None)


class TestEarnEstimate(PointsCase):
	def test_the_points_a_purchase_earns_follow_the_program(self):
		self.assertEqual(points.get_earn_estimate(1000), {"points": 100, "value": 5})

	def test_a_visitor_sees_them_only_when_the_shop_says_so(self):
		frappe.set_user("Guest")
		self.assertIsNone(points.get_earn_estimate(1000))
		frappe.set_user("Administrator")
		frappe.db.set_single_value(SETTINGS, "show_to_guests", 1)
		frappe.set_user("Guest")
		self.assertEqual(points.get_earn_estimate(1000), {"points": 100, "value": 5})
