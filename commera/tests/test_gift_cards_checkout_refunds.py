# //// Neoffice — added file: upstream's own, at the same address, tests its gift card, which is not in service here
# //// (gift_cards/settings.py). What its other tests stand on is kept under the same names, so they come as they are.
"""A paid order made the way a shopper makes one. A test that issues or sells one of upstream's gift cards is skipped."""

import sys
from unittest import SkipTest
from unittest.mock import patch

import frappe
from bwh_payments_core.connectors.stripe.stub import StubStripeClient
from frappe.tests import IntegrationTestCase
from frappe.utils.data import flt

from commera.checkout.quotation import get_cart_quotation
from commera.commera_payment_gateways import neoffice_stripe
from commera.discounts.codes import add_code
from commera.platform.compat import get_company_account
from commera.platform.roles import COMMERA_ADMIN
from commera.platform.store_config import get_store_company, get_store_currency
from commera.sdk import cart as cart_sdk
from commera.sdk import checkout as checkout_sdk
from commera.tests import ignore_erp_rule_options, shop_discounts, test_cart_checkout, test_plugin_events
from commera.tests.test_admin_orders import ensure_fiscal_year
from commera.tests.test_market_payment_methods import make_gateway
from commera.tests.test_order_access import make_staff_user
from commera.tests.test_sdk_checkout import BILLING_ADDRESS

TEST_GATEWAY = "ZZ GC Split Gateway"
NOT_HERE = "upstream's gift card is not in service: the shop's is ERPNext's (commera_loyalty)"


class GiftCardCheckoutBase(IntegrationTestCase):
	create_shopper = test_cart_checkout.TestCartCheckout.create_shopper
	create_item = test_cart_checkout.TestCartCheckout.create_item
	list_item = test_plugin_events.TestPluginEvents.list_item

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_fiscal_year()
		settings = frappe.get_cached_doc("Commera Settings")
		cls.company = get_store_company()
		cls.currency = get_store_currency(cls.company)
		cls.default_price_list = settings.get_default_price_list()
		cls.sale_price_list = settings.get_sale_price_list()
		cls.warehouse = settings.ecommerce_warehouse
		cls.ensure_test_gateway_mode()

	@classmethod
	def tearDownClass(cls):
		super().tearDownClass()
		frappe.db.rollback()
		frappe.delete_doc("Mode of Payment", TEST_GATEWAY, ignore_missing=True, force=True)
		frappe.db.commit()  # nosemgrep: frappe-manual-commit

	@classmethod
	def ensure_test_gateway_mode(cls):
		if not frappe.db.exists("Mode of Payment", TEST_GATEWAY):
			frappe.get_doc(
				{"doctype": "Mode of Payment", "mode_of_payment": TEST_GATEWAY, "enabled": 1, "type": "Bank"}
			).insert(ignore_permissions=True)
		cash_account = get_company_account(cls.company, "default_cash_account")
		mode = frappe.get_doc("Mode of Payment", TEST_GATEWAY)
		if not any(row.company == cls.company for row in mode.accounts):
			mode.append("accounts", {"company": cls.company, "default_account": cash_account})
			mode.save(ignore_permissions=True)
		frappe.db.commit()  # nosemgrep: frappe-manual-commit

	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")
		frappe.set_user("Administrator")
		StubStripeClient.reset()
		self.enable_gift_cards()
		self.admin_user = make_staff_user(COMMERA_ADMIN)
		self.shopper = self.create_shopper()
		self.item = self.create_item(sale_rate=100.0)
		self.list_item(self.item)
		frappe.db.set_single_value("Commera Settings", "shipping_rule", None)
		ignore_erp_rule_options(self)
		frappe.db.set_single_value("Commera Settings", "cod_enabled", 1)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def enable_gift_cards(self, **overrides):
		"""Nothing to switch on. A test that makes a product of upstream's gift cards stops there."""
		module = sys.modules[type(self).__module__]
		if hasattr(module, "create_gift_card_product"):
			self.enterContext(
				patch.object(module, "create_gift_card_product", side_effect=SkipTest(NOT_HERE))
			)

	def issue_card(self, *_args, **_kwargs):
		self.skipTest(NOT_HERE)

	def make_order_discount(self, amount: float) -> str:
		previous_user = frappe.session.user
		frappe.set_user("Administrator")
		try:
			discount = shop_discounts.create(
				{
					"title": f"ZZ GC Disc {frappe.generate_hash(length=6)}",
					"discount_type": "Amount Off Order",
					"applies_to": "All Products",
					"value_type": "Fixed Amount",
					"value": amount,
					"currency": self.currency,
				}
			)
			return add_code(discount, f"zzdisc{frappe.generate_hash(length=6)}")
		finally:
			frappe.set_user(previous_user)

	def enable_stripe_gateway(self):
		previous_user = frappe.session.user
		frappe.set_user("Administrator")
		try:
			make_gateway(TEST_GATEWAY, "Stripe Gateway Settings")
			self.addCleanup(frappe.clear_document_cache, "Stripe Gateway Settings", "Stripe Gateway Settings")
			frappe.db.set_single_value("Stripe Gateway Settings", "success_url", "https://example.com/paid")
			frappe.clear_document_cache("Stripe Gateway Settings", "Stripe Gateway Settings")
			# The checkout offers Stripe once its keys are typed (accounts.is_ready): the stub asks for none.
			self.enterContext(patch.object(neoffice_stripe, "has_keys", return_value=True))
		finally:
			frappe.set_user(previous_user)

	def place_split_order(
		self,
		*,
		shopper: str | None = None,
		item_code: str | None = None,
		qty: int = 1,
		gift_card_codes: list[str] = (),
	):
		self.enable_stripe_gateway()
		shopper = shopper or self.create_shopper()
		frappe.set_user(shopper)
		cart_sdk.add_lines([{"item_code": item_code or self.item, "qty": qty}])
		if gift_card_codes:
			self.skipTest(NOT_HERE)
		checkout_sdk.set_addresses(BILLING_ADDRESS)
		quotation = get_cart_quotation()
		state = checkout_sdk.get()
		due = flt(state["summary"]["amount_due"], 2)

		if due == 0:
			session = checkout_sdk.start_payment("", expected_total=0.0, expected_version=state["version"])
			order_name = checkout_sdk.complete(session["reference_id"])["order"]["name"]
			frappe.set_user("Administrator")
			return frappe.get_doc("Sales Order", order_name), None

		stub_stripe = StubStripeClient()
		with (
			patch(
				"bwh_payments_core.connectors.stripe.gateway.StripeGateway.get_client",
				return_value=stub_stripe,
			),
			patch.object(frappe.db, "commit"),
		):
			checkout_sdk.start_payment(TEST_GATEWAY, expected_total=due, expected_version=state["version"])

		frappe.set_user("Administrator")
		pr_name = frappe.db.get_value(
			"Gateway Payment Request",
			{"ref_doctype": "Quotation", "ref_docname": quotation.name, "status": "Pending"},
			"name",
		)
		pr = frappe.get_doc("Gateway Payment Request", pr_name)
		StubStripeClient.pay(pr.order_ref)
		with patch(
			"bwh_payments_core.connectors.stripe.gateway.StripeGateway.get_client",
			return_value=stub_stripe,
		):
			pr.status = "Paid"
			pr.save(ignore_permissions=True)
		pr.reload()
		return frappe.get_doc("Sales Order", pr.ref_docname), pr


class TestGiftCardEmailsAndInvoicePrint(GiftCardCheckoutBase):
	def place_mixed_order(
		self, lines: list[dict], *, shopper: str | None = None, discount_code: str | None = None
	):
		self.enable_stripe_gateway()
		shopper = shopper or self.create_shopper()
		frappe.set_user(shopper)
		cart_sdk.add_lines(lines)
		if discount_code:
			cart_sdk.add_discount_code(discount_code)
		checkout_sdk.set_addresses(BILLING_ADDRESS)
		quotation = get_cart_quotation()
		state = checkout_sdk.get()
		due = flt(state["summary"]["amount_due"], 2)

		stub_stripe = StubStripeClient()
		with (
			patch(
				"bwh_payments_core.connectors.stripe.gateway.StripeGateway.get_client",
				return_value=stub_stripe,
			),
			patch.object(frappe.db, "commit"),
		):
			checkout_sdk.start_payment(TEST_GATEWAY, expected_total=due, expected_version=state["version"])

		frappe.set_user("Administrator")
		pr_name = frappe.db.get_value(
			"Gateway Payment Request",
			{"ref_doctype": "Quotation", "ref_docname": quotation.name, "status": "Pending"},
			"name",
		)
		pr = frappe.get_doc("Gateway Payment Request", pr_name)
		StubStripeClient.pay(pr.order_ref)
		with patch(
			"bwh_payments_core.connectors.stripe.gateway.StripeGateway.get_client",
			return_value=stub_stripe,
		):
			pr.status = "Paid"
			pr.save(ignore_permissions=True)
		pr.reload()
		return frappe.get_doc("Sales Order", pr.ref_docname), pr
