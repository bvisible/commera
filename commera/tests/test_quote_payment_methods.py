# //// Neoffice — added file (no upstream equivalent). An accepted wholesale quote is paid like a cart.
"""A reseller accepting a quote is offered the same methods as on a cart, transfer and invoice included."""

from unittest.mock import patch

import frappe
from bwh_payments_core.connectors.stripe.stub import StubStripeClient
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, flt, nowdate

from commera.api.admin import b2b as admin_b2b
from commera.api.admin.payments import save_payment_integration
from commera.api.storefront import wholesale as b2b_api
from commera.b2b.quotes import get_buyer_quote_payment_context
from commera.checkout.payments import resolve_checkout_payment
from commera.commera_b2b import method_rules
from commera.commera_b2b.offline import ACCOUNT, TRANSFER
from commera.commera_payment_gateways.doctype.gateway_payment_request.test_gateway_payment_request import (
	GATEWAY,
	configure_stripe_gateway,
)
from commera.sdk import cart as cart_sdk
from commera.tests import test_b2b_quotes, test_cart_checkout
from commera.tests.test_admin_orders import ensure_fiscal_year
from commera.tests.test_installment_plans import PLAN_TERMS, clear_plans, made_of, make_plan_terms
from commera.tests.test_offline_payments import OfflineCase
from commera.tests.test_order_access import make_staff_user
from commera.tests.test_payment_method_rules import (
	ACCOUNT_SETTINGS,
	STRIPE_SETTINGS,
	TRANSFER_SETTINGS,
	fee_rows,
	make_fee_account,
)
from commera.tests.test_swiss_payments import ensure_bank_account

Quotes = test_b2b_quotes.TestB2BQuotes


class TestQuotePaidWithoutAGateway(IntegrationTestCase):
	create_shopper = test_cart_checkout.TestCartCheckout.create_shopper
	create_item = test_cart_checkout.TestCartCheckout.create_item
	publish_variant = Quotes.publish_variant
	set_price = Quotes.set_price
	set_settings = Quotes.set_settings
	make_approved_buyer = Quotes.make_approved_buyer
	make_address = Quotes.make_address
	set_method = OfflineCase.set_method

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		settings = frappe.get_cached_doc("Commera Settings")
		cls.default_price_list = settings.get_default_price_list()
		cls.sale_price_list = settings.get_sale_price_list()
		cls.warehouse = settings.ecommerce_warehouse
		cls.company = settings.company or frappe.db.get_single_value("Global Defaults", "default_company")
		cls.currency = frappe.db.get_value("Price List", cls.default_price_list, "currency")
		ensure_fiscal_year()

	def setUp(self):
		clear_plans()
		Quotes.setUp(self)
		self.addCleanup(setattr, frappe.flags, "mute_emails", frappe.flags.mute_emails)
		frappe.flags.mute_emails = True
		ensure_bank_account()
		for settings_doctype in (TRANSFER_SETTINGS, ACCOUNT_SETTINGS):
			self.set_method(settings_doctype, neo_fee_percent=0, neo_terms="", neo_minimum_age=0)
		for slug in ("transfer_before_shipping", "on_account"):
			save_payment_integration(slug, 1, {})

	def quoted(self) -> str:
		"""A quote the merchant sent, read by the approved reseller who may accept it."""
		buyer, customer = self.make_approved_buyer()
		frappe.set_user("Administrator")
		billing = self.make_address(customer, "HQ Billing", "1 Finance St", billing=True)
		shipping = self.make_address(customer, "Dock", "99 Depot Rd", shipping=True)
		frappe.set_user(buyer)
		cart_sdk.add_lines([{"item_code": self.item, "qty": 2}])
		created = b2b_api.request_quote(billing_address=billing, shipping_address=shipping)
		frappe.set_user("Administrator")
		frappe.set_user(make_staff_user("Commera Admin"))
		admin_b2b.send_quote(
			created["name"],
			items=[{"name": created["items"][0]["name"], "qty": 2, "rate": 60}],
			shipping_charge=0,
			valid_till=add_days(nowdate(), 10),
		)
		frappe.set_user(buyer)
		return created["name"]

	def pay(self, method: str):
		return self.accept(self.quoted(), method)

	def accept(self, name: str, method: str, **choice):
		offered = get_buyer_quote_payment_context(frappe.get_doc("Quotation", name))["payment_methods"]
		self.assertIn(method, [mode["id"] for mode in offered])

		started = b2b_api.start_quote_payment(name, method, **choice)
		self.assertIn("payment_mode=", started["order_url"])
		# The request's own commit is not the point: the confirmation page asks again.
		with patch.object(frappe.db, "commit"):
			result = resolve_checkout_payment(name, method)
		self.assertEqual(result["status"], "Paid")

		order = frappe.db.get_value("Quotation", name, "commera_b2b_sales_order")
		self.assertTrue(order)
		return frappe.get_doc("Sales Order", order)

	def expect_surcharges(self):
		"""A company that books the fee; a site without the theme has no surcharge to test."""
		if not method_rules.fee_engine():
			self.skipTest("surcharges need the theme's fee calculation")
		previous = frappe.db.get_value("Company", self.company, "default_payment_fee_account")
		self.addCleanup(frappe.db.set_value, "Company", self.company, "default_payment_fee_account", previous)
		frappe.db.set_value(
			"Company", self.company, "default_payment_fee_account", make_fee_account(self.company)
		)

	def test_a_quote_is_accepted_and_paid_by_transfer(self):
		order = self.pay(TRANSFER)

		self.assertEqual((order.custom_ecommerce_payment_mode, order.status), (TRANSFER, "On Hold"))

	def test_a_quote_is_accepted_and_paid_on_account(self):
		order = self.pay(ACCOUNT)

		self.assertEqual(order.custom_ecommerce_payment_mode, ACCOUNT)
		self.assertNotEqual(order.status, "On Hold")

	def test_a_method_the_buyer_did_not_choose_orders_nothing(self):
		name = self.quoted()
		b2b_api.start_quote_payment(name, TRANSFER)

		with self.assertRaises(frappe.ValidationError), patch.object(frappe.db, "commit"):
			resolve_checkout_payment(name, ACCOUNT)

		self.assertFalse(frappe.db.get_value("Quotation", name, "commera_b2b_sales_order"))

	def test_the_terms_of_a_method_are_asked_on_a_quote_too(self):
		terms = frappe.get_doc(
			{
				"doctype": "Terms and Conditions",
				"title": f"Quote terms {frappe.generate_hash(length=6)}",
				"selling": 1,
			}
		).insert(ignore_permissions=True)
		self.set_method(TRANSFER_SETTINGS, neo_terms=terms.name)
		name = self.quoted()

		with self.assertRaises(frappe.ValidationError):
			b2b_api.start_quote_payment(name, TRANSFER)
		started = b2b_api.start_quote_payment(name, TRANSFER, accepted_method_terms=True)

		self.assertIn("payment_mode=", started["order_url"])

	def plan_of_the_merchant(self, **plan) -> str:
		self.set_method(ACCOUNT_SETTINGS, neo_installment_plans=[made_of(plan)])
		return frappe.get_single(ACCOUNT_SETTINGS).get("neo_installment_plans")[0].name

	def test_a_quote_is_accepted_in_parts_on_the_plan_the_buyer_chose(self):
		make_plan_terms()
		plan_id = self.plan_of_the_merchant()
		name = self.quoted()

		context = get_buyer_quote_payment_context(frappe.get_doc("Quotation", name))
		offered = {mode["id"]: mode for mode in context["payment_methods"]}
		self.assertEqual([plan["id"] for plan in offered[ACCOUNT]["installment_plans"]], [plan_id])
		self.assertEqual(offered[TRANSFER]["installment_plans"], [])
		order = self.accept(name, ACCOUNT, installment_plan=plan_id)

		self.assertEqual(order.payment_terms_template, PLAN_TERMS)
		self.assertEqual([flt(row.invoice_portion) for row in order.payment_schedule], [34, 33, 33])
		total = flt(order.rounded_total or order.grand_total)
		self.assertAlmostEqual(
			sum(flt(row.payment_amount) for row in order.payment_schedule), total, delta=0.05
		)

	def test_a_quote_the_plan_does_not_fit_is_not_paid_in_parts(self):
		make_plan_terms()
		plan_id = self.plan_of_the_merchant(minimum_amount=100000)
		name = self.quoted()

		context = get_buyer_quote_payment_context(frappe.get_doc("Quotation", name))
		offered = {mode["id"]: mode for mode in context["payment_methods"]}
		self.assertEqual(offered[ACCOUNT]["installment_plans"], [])
		with self.assertRaises(frappe.ValidationError):
			b2b_api.start_quote_payment(name, ACCOUNT, installment_plan=plan_id)

	def test_a_quote_in_parts_carries_the_surcharge_of_its_plan(self):
		self.expect_surcharges()
		make_plan_terms()
		self.set_method(ACCOUNT_SETTINGS, neo_fee_percent=1)
		plan_id = self.plan_of_the_merchant(fee_percent=4)
		name = self.quoted()
		before = flt(frappe.db.get_value("Quotation", name, "grand_total"))

		order = self.accept(name, ACCOUNT, installment_plan=plan_id)

		self.assertAlmostEqual(order.grand_total, before * 1.04, delta=0.05)
		self.assertTrue(fee_rows(order))
		self.assertEqual(order.payment_terms_template, PLAN_TERMS)
		total = flt(order.rounded_total or order.grand_total)
		self.assertAlmostEqual(
			sum(flt(row.payment_amount) for row in order.payment_schedule), total, delta=0.05
		)

	def test_a_quote_paid_on_account_carries_the_surcharge(self):
		self.expect_surcharges()
		self.set_method(ACCOUNT_SETTINGS, neo_fee_percent=2)
		name = self.quoted()
		before = flt(frappe.db.get_value("Quotation", name, "grand_total"))

		order = self.accept(name, ACCOUNT)

		self.assertAlmostEqual(order.grand_total, before * 1.02, delta=0.05)
		self.assertTrue(fee_rows(order))

	def test_a_gateway_is_charged_the_surcharge_and_the_order_carries_it(self):
		self.expect_surcharges()
		StubStripeClient.reset()
		configure_stripe_gateway()
		self.make_gateway_mode()
		self.set_method(STRIPE_SETTINGS, neo_fee_percent=2)
		name = self.quoted()
		before = flt(frappe.db.get_value("Quotation", name, "grand_total"))

		started = b2b_api.start_quote_payment(name, GATEWAY)
		frappe.set_user("Administrator")
		request = frappe.get_doc("Gateway Payment Request", started["reference_id"])
		# The gateway is asked for the rounded total: the whole unit in rupees, 0.05 in francs.
		self.assertAlmostEqual(request.amount, before * 1.02, delta=0.5)
		self.assertGreater(request.amount, before)

		request.status = "Paid"
		request.save(ignore_permissions=True)  # role-check: ok what the gateway's webhook does

		orders = frappe.get_all("Sales Order", filters={"commera_b2b_quote": name}, pluck="name")
		self.assertEqual(len(orders), 1)
		order = frappe.get_doc("Sales Order", orders[0])
		self.assertAlmostEqual(order.rounded_total or order.grand_total, request.amount, places=2)
		self.assertTrue(fee_rows(order))

	def make_gateway_mode(self):
		if frappe.db.exists("Mode of Payment", GATEWAY):
			return
		account = frappe.get_cached_value("Company", self.company, "default_cash_account")
		frappe.get_doc(
			{
				"doctype": "Mode of Payment",
				"mode_of_payment": GATEWAY,
				"enabled": 1,
				"type": "Bank",
				"accounts": [{"company": self.company, "default_account": account}],
			}
		).insert(ignore_permissions=True)
