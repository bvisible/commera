# //// Neoffice — added file (no upstream equivalent): upstream's own tests of this reminder play Frappe 16's engine.
"""The reminder of a wholesale quote leaves only while its buyer can still pay it, and Quest sends it on Frappe 15.

The merchant's acts are played by the shop's staff, the buyer's by the buyer, an ordinary quotation by a seller.
"""

import unittest
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, nowdate

from commera import shop
from commera.api.admin import automations
from commera.api.admin import b2b as admin_b2b
from commera.api.admin.payments import save_payment_integration
from commera.automation import quest_nodes
from commera.b2b.quote_reminders import get_reminder_block_reason
from commera.commera_b2b.offline import ACCOUNT
from commera.platform.compat import _make_sales_order
from commera.platform.roles import COMMERA_ADMIN, add_commera_roles
from commera.tests import (
	test_b2b_quotes,
	test_cart_checkout,
	test_quest_automations,
	test_quote_payment_methods,
)
from commera.tests.shop_support import leave_shop, use_shop
from commera.tests.test_admin_orders import acting_as
from commera.tests.test_multi_shop_catalogue import make_profile
from commera.tests.test_order_access import make_staff_user

TRADE_SHOP = "https://trade.example.com"


class QuoteReminderCase(IntegrationTestCase):
	create_shopper = test_cart_checkout.TestCartCheckout.create_shopper
	create_item = test_cart_checkout.TestCartCheckout.create_item
	publish_variant = test_b2b_quotes.TestB2BQuotes.publish_variant
	set_price = test_b2b_quotes.TestB2BQuotes.set_price
	set_settings = test_b2b_quotes.TestB2BQuotes.set_settings
	make_approved_buyer = test_b2b_quotes.TestB2BQuotes.make_approved_buyer
	make_address = test_b2b_quotes.TestB2BQuotes.make_address
	quoted = test_quote_payment_methods.TestQuotePaidWithoutAGateway.quoted
	write_addresses = test_quote_payment_methods.TestQuotePaidWithoutAGateway.write_addresses
	accept = test_quote_payment_methods.TestQuotePaidWithoutAGateway.accept

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		settings = frappe.get_cached_doc("Commera Settings")
		cls.default_price_list = settings.get_default_price_list()
		cls.sale_price_list = settings.get_sale_price_list()
		cls.warehouse = settings.ecommerce_warehouse
		cls.company = settings.company or frappe.db.get_single_value("Global Defaults", "default_company")
		cls.currency = frappe.db.get_value("Price List", cls.default_price_list, "currency")
		test_b2b_quotes.ensure_fiscal_year()

	def setUp(self):
		test_b2b_quotes.TestB2BQuotes.setUp(self)
		self.addCleanup(setattr, frappe.flags, "mute_emails", frappe.flags.mute_emails)
		frappe.flags.mute_emails = True
		add_commera_roles()

	def sent_quote(self):
		"""(the quote the merchant sent, its buyer)"""
		name = self.quoted()
		buyer = frappe.session.user
		frappe.set_user("Administrator")
		return frappe.get_doc("Quotation", name), buyer

	def reason(self, name: str) -> str | None:
		return get_reminder_block_reason(frappe.get_doc("Quotation", name))

	def as_merchant(self):
		frappe.set_user(make_staff_user(COMMERA_ADMIN))

	def ordinary_quotation(self, customer: str, email: str) -> str:
		"""A quotation a seller types in the ERP for the same customer: the shop has nothing to do with it."""
		with acting_as("sales_user"):
			quotation = frappe.get_doc(
				{
					"doctype": "Quotation",
					"quotation_to": "Customer",
					"party_name": customer,
					"company": self.company,
					"order_type": "Sales",
					"valid_till": add_days(nowdate(), 14),
					"items": [{"item_code": self.item, "qty": 1, "rate": 100}],
				}
			).insert()
			quotation.db_set("contact_email", email)
			quotation.submit()
		return quotation.name


class TestWhoIsReminded(QuoteReminderCase):
	def test_a_sent_quote_is_reminded_until_its_buyer_orders_it(self):
		save_payment_integration("on_account", 1, {})
		quote, buyer = self.sent_quote()
		self.assertIsNone(self.reason(quote.name))

		frappe.set_user(buyer)
		self.accept(quote.name, ACCOUNT)
		self.assertIn("already has an order", self.reason(quote.name))

	def test_a_quote_ordered_from_the_desk_is_not_reminded(self):
		quote, _buyer = self.sent_quote()
		with acting_as("sales_user"):
			order = _make_sales_order(quote.name)
			order.delivery_date = add_days(nowdate(), 5)
			order.insert()

		self.assertIn("already has an order", self.reason(quote.name))

	def test_a_paid_quote_is_not_reminded_before_its_order_is_placed(self):
		quote, _buyer = self.sent_quote()
		frappe.get_doc(
			{
				"doctype": "Gateway Payment Request",
				"name": f"ZZ-PAID-{frappe.generate_hash(length=8)}",
				"ref_doctype": "Quotation",
				"ref_docname": quote.name,
				"status": "Paid",
			}
		).db_insert()

		self.assertIn("already has an order or payment", self.reason(quote.name))

	def test_an_expired_a_revised_and_a_declined_quote_are_not_reminded(self):
		acts = {
			"expired": lambda name: frappe.db.set_value(
				"Quotation", name, "valid_till", add_days(nowdate(), -1)
			),
			"revised": admin_b2b.revise_quote,
			"declined": lambda name: admin_b2b.decline_quote(name, reason="Out of stock"),
		}
		for state, act in acts.items():
			with self.subTest(state):
				quote, _buyer = self.sent_quote()
				self.as_merchant()
				act(quote.name)
				self.assertIn("no longer open", self.reason(quote.name))

	def test_a_buyer_who_lost_the_way_to_the_quote_is_not_reminded(self):
		acts = {
			"access withdrawn": lambda quote, buyer: admin_b2b.save_customer_b2b(
				quote.party_name, "Rejected"
			),
			"login closed": lambda quote, buyer: frappe.db.set_value("User", buyer, "enabled", 0),
			"another contact": lambda quote, buyer: quote.db_set("contact_email", "zz-other@example.com"),
		}
		for state, act in acts.items():
			with self.subTest(state):
				quote, buyer = self.sent_quote()
				self.as_merchant()
				act(quote, buyer)
				self.assertIn("cannot open this quote", self.reason(quote.name))

	def test_no_quote_is_reminded_once_quotes_are_off(self):
		quote, _buyer = self.sent_quote()
		self.set_settings(custom_quote_requests="Nobody")

		self.assertIn("turned off", self.reason(quote.name))

	def test_a_buyer_of_a_group_the_shop_admits_is_reminded(self):
		"""Upstream knows approved accounts alone."""
		quote, _buyer = self.sent_quote()
		group = frappe.db.get_value("Customer", quote.party_name, "customer_group")
		frappe.db.set_value("Customer", quote.party_name, "commera_b2b_status", "")
		self.assertIn("cannot open this quote", self.reason(quote.name))

		with patch.object(shop, "get_reseller_groups", return_value={group}):
			self.assertIsNone(self.reason(quote.name))

	def test_a_quote_asked_in_a_second_shop_is_that_shops(self):
		"""Its group is admitted there alone: read without its shop, it was never reminded."""
		if not frappe.get_meta("Quotation").has_field(shop.STAMP_FIELD):
			self.skipTest("one shop only on a site without the theme")
		profile = make_profile("ZZ Trade Shop", "trade.example.com")
		use_shop(self, profile, primary_domain="trade.example.com")

		quote, _buyer = self.sent_quote()

		leave_shop(self)
		self.assertEqual(quote.get(shop.STAMP_FIELD), profile)
		self.assertEqual(shop.get_origin(quote.get(shop.STAMP_FIELD)), TRADE_SHOP)

	def test_an_ordinary_quotation_is_none_of_the_shops_business(self):
		quote, buyer = self.sent_quote()
		ordinary = self.ordinary_quotation(quote.party_name, buyer)

		self.assertIn("not a quote of the shop", self.reason(ordinary))


@unittest.skipUnless(
	test_quest_automations.QUEST_HERE,
	"needs Quest Automations",
)
class TestQuestRemindsAQuote(QuoteReminderCase):
	make_user = test_quest_automations.TestQuestAutomations.make_user

	def setUp(self):
		super().setUp()
		# Quest's worker commits as it goes: held here, or the flow and the quotes stay on the site.
		self.enterContext(patch.object(frappe.db, "commit"))
		from quest_automations.store import TRIGGER_CACHE

		self.addCleanup(frappe.cache.delete_value, TRIGGER_CACHE)
		frappe.local.commera_quest_actions = None
		self.owner = self.make_user("zz-quest-owner@example.com", [COMMERA_ADMIN, "Automations"])

	def remind(self, quotation: str, **config) -> tuple[dict, list]:
		"""(what the step answers, the e-mails it sent), played by the automation's publisher."""
		frappe.set_user(self.owner)
		context = {"trigger": {"doctype": "Quotation", "name": quotation}}
		with patch("frappe.sendmail") as sendmail:
			output = quest_nodes.execute(
				quest_nodes.QUOTE_REMINDER, {"subject": "Your quote", **config}, context, "run", "step"
			)
		frappe.set_user("Administrator")
		return output, [call.kwargs for call in sendmail.call_args_list]

	def test_the_button_opens_the_quote_itself(self):
		quote, buyer = self.sent_quote()

		output, sent = self.remind(quote.name)

		self.assertEqual((output["status"], output["recipient"]), ("Sent", buyer))
		self.assertEqual(sent[0]["recipients"], [buyer])
		url = urlsplit(sent[0]["args"]["button_url"])
		self.assertTrue(url.netloc)
		self.assertTrue(url.path.endswith("/account/quotes/detail"), url.path)
		self.assertEqual(parse_qs(url.query), {"id": [quote.name]})
		self.assertTrue(sent[0]["args"]["button_label"])

	def test_a_quote_asked_in_a_second_shop_is_reminded_in_that_shops_name(self):
		if not frappe.get_meta("Quotation").has_field(shop.STAMP_FIELD):
			self.skipTest("one shop only on a site without the theme")
		quote, _buyer = self.sent_quote()
		quote.db_set(shop.STAMP_FIELD, "ZZ Trade Shop")

		with patch.object(shop, "get_origin", side_effect=lambda stamp=None: TRADE_SHOP if stamp else ""):
			sent = self.remind(quote.name)[1]

		self.assertTrue(sent[0]["args"]["button_url"].startswith(f"{TRADE_SHOP}/"))
		self.assertEqual(sent[0]["args"]["brand"]["url"], TRADE_SHOP)

	def test_a_declined_quote_is_skipped_with_its_reason(self):
		quote, _buyer = self.sent_quote()
		self.as_merchant()
		admin_b2b.decline_quote(quote.name, reason="Out of stock")

		output, sent = self.remind(quote.name)

		self.assertEqual((output["status"], sent), ("Skipped", []))
		self.assertIn("no longer open", output["detail"])

	def test_the_step_writes_to_the_buyer_whatever_the_automation_says(self):
		quote, buyer = self.sent_quote()

		sent = self.remind(
			quote.name, recipient_email="zz-else@example.com", button_url="https://example.com"
		)[1]

		self.assertEqual(sent[0]["recipients"], [buyer])
		self.assertIn("/account/quotes/detail", sent[0]["args"]["button_url"])

	def test_the_starter_template_waits_for_wholesale_quotes_alone(self):
		from quest_automations import jobs
		from quest_automations.store import Store

		frappe.set_user(self.owner)
		created = automations.create_automation_from_template("b2b_quote_followup")
		self.assertTrue(automations.set_automation_enabled(created["name"], 1)["enabled"])

		with patch("frappe.enqueue") as enqueue:
			quote, buyer = self.sent_quote()
			ordinary = self.ordinary_quotation(quote.party_name, buyer)
		payloads = [
			call.kwargs["payload"]
			for call in enqueue.call_args_list
			if call.args and call.args[0] == "quest_automations.jobs.receive_document"
		]
		submitted = [payload["name"] for payload in payloads if payload["event"] == "on_submit"]
		self.assertEqual(submitted, [quote.name, ordinary])
		with patch.object(jobs, "wake"):
			for payload in payloads:
				jobs.receive_document(payload)

		runs = Store().runs(created["name"])
		self.assertEqual([run["input"]["name"] for run in runs], [quote.name])
		steps = Store().workflow(created["name"])["published"]["steps"]
		self.assertEqual([step.get("operation") for step in steps], [None, quest_nodes.QUOTE_REMINDER])
