# //// Neoffice — added file (no upstream equivalent)
"""Who runs the shop sets up the payment methods that hold no secret, and says which customers they are for."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.api.admin import customers as customers_api
from commera.api.admin.integrations import get_link_options
from commera.api.admin.payments import get_payment_integrations, save_payment_integration
from commera.platform.roles import COMMERA_ADMIN, COMMERA_USER
from commera.tests.test_admin_markets import make_user

ACCOUNT_SETTINGS = "On Account Payment Settings"
OFFLINE = ("transfer_before_shipping", "on_account")


def a_group_other_than(group: str | None) -> str:
	return frappe.get_all(
		"Customer Group",
		filters={"is_group": 0, "name": ("!=", group or "")},
		pluck="name",
		order_by="name",
		limit=1,
	)[0]


def make_customer() -> str:
	return frappe.get_doc({"doctype": "Customer", "customer_name": "Zz Grouped Customer"}).insert().name


class TestShopOwnerPayments(IntegrationTestCase):
	def setUp(self):
		# The code under test may commit (a shop setup does): what it made would outlive the rollback, and later
		# tests of the same site would see it.
		no_commit = patch.object(frappe.db, "commit")
		no_commit.start()
		self.addCleanup(no_commit.stop)
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(frappe.clear_document_cache, ACCOUNT_SETTINGS, ACCOUNT_SETTINGS)
		# Registered last so it runs first: everything below is rolled back.
		self.addCleanup(frappe.db.rollback)
		frappe.set_user("Administrator")
		self.owner = make_user(COMMERA_ADMIN)

	def as_a_live_site(self):
		"""`frappe.only_for` can let everyone through under tests: ask it as a live site does."""
		return patch.dict(frappe.local.flags, {"in_test": False})

	def test_the_owner_fills_in_the_methods_without_a_secret_and_only_those(self):
		with self.set_user(self.owner):
			cards = {card["slug"]: card for card in get_payment_integrations()}

		for slug in OFFLINE:
			fields = {field["fieldname"] for group in cards[slug]["groups"] for field in group["fields"]}
			self.assertFalse(cards[slug]["read_only"], slug)
			self.assertIn("only_customer_group", fields)
			self.assertNotIn("logs_url", cards[slug])
		for slug in ("stripe", "twint"):
			self.assertTrue(cards[slug]["read_only"], slug)
			self.assertEqual(cards[slug]["groups"], [])

	def test_only_the_methods_without_a_secret_are_named_in_the_readers_language(self):
		with patch("commera.api.admin.integrations._", lambda text, *args, **kwargs: f"<{text}>"):
			with self.set_user(self.owner):
				labels = {card["slug"]: card["label"] for card in get_payment_integrations()}

		self.assertEqual(labels["on_account"], "<On Account>")
		self.assertFalse(labels["stripe"].startswith("<"), labels["stripe"])

	def test_the_owner_reserves_a_method_to_a_customer_group(self):
		group = a_group_other_than(None)

		with self.set_user(self.owner):
			self.assertIn(group, [option["value"] for option in get_link_options("Customer Group")])
			save_payment_integration("on_account", 0, {"only_customer_group": group})

		self.assertEqual(frappe.db.get_single_value(ACCOUNT_SETTINGS, "only_customer_group"), group)

	def test_the_owner_searches_nothing_else_and_touches_no_gateway(self):
		with self.as_a_live_site(), self.set_user(self.owner):
			for doctype in ("Currency", "User", "Address"):
				self.assertRaises(frappe.PermissionError, get_link_options, doctype)
			self.assertRaises(frappe.PermissionError, save_payment_integration, "twint", 0, {})

	def test_the_owner_puts_a_customer_in_a_group(self):
		customer = make_customer()
		group = a_group_other_than(frappe.db.get_value("Customer", customer, "customer_group"))

		with self.set_user(self.owner):
			self.assertIn(group, customers_api.get_customer(customer)["customer_groups"])
			self.assertEqual(customers_api.save_customer_group(customer, group), group)

		self.assertEqual(frappe.db.get_value("Customer", customer, "customer_group"), group)

	def test_a_portal_account_and_a_shop_user_reach_none_of_it(self):
		customer = make_customer()
		group = a_group_other_than(None)

		for user in (make_user(), make_user(COMMERA_USER)):
			with self.as_a_live_site(), self.set_user(user):
				self.assertRaises(frappe.PermissionError, get_payment_integrations)
				self.assertRaises(frappe.PermissionError, get_link_options, "Customer Group")
				self.assertRaises(
					frappe.PermissionError,
					save_payment_integration,
					"on_account",
					1,
					{"only_customer_group": group},
				)
		with self.as_a_live_site(), self.set_user(make_user()):
			self.assertRaises(frappe.PermissionError, customers_api.save_customer_group, customer, group)
