# //// Neoffice — added file (no upstream equivalent): the account the shop's plugins act through (plugin_events.py)
"""It holds no role of the server's administrator, the shop's events run without one, and nobody signs in with it."""

from unittest import defaultTestLoader
from unittest.mock import patch

import frappe
from bwh_payments_core import testing
from frappe.auth import LoginManager
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.tests import IntegrationTestCase

from commera import hooks
from commera.api.admin.pages import save_page
from commera.checkout.payment_request import on_payment_request_update
from commera.emails.notifications import seed_customer_emails
from commera.events import catalog_events
from commera.events import delivery as plugin_events
from commera.events.outbox import fire_event
from commera.events.webhooks import EVENTS
from commera.neo_plugin_events import (
	WITHHELD_ROLES,
	refuse_plugin_user_login,
	refuse_plugin_user_request,
)
from commera.platform.roles import COMMERA_ADMIN
from commera.plugins.user import PLUGINS_USER, add_plugin_user
from commera.sdk import STORE_ORDER_TYPE, as_plugin_user, catalog, discounts, orders
from commera.shipping.tests.test_carrier_import import create_test_address
from commera.tests import test_customer_emails, test_order_event_emails, test_payment_hooks
from commera.tests.refund_support import create_refund_payment_entry
from commera.tests.test_admin_orders import make_test_sales_order
from commera.tests.test_order_refunds import credit_part_of
from commera.tests.test_payment_hooks import patch_app_hooks
from commera.tests.test_product_details import ProductDetailPriceTestCase
from commera.tests.test_webhooks import get_logs, make_response, make_webhook, reset_webhooks

READ_THROUGH_THE_SDK = f"{__name__}.read_through_the_sdk"


def read_through_the_sdk(event):
	"""What an installed plugin does with an order: each call asks the rights of the account it runs under."""
	order = orders.get_order(event.reference_name)
	items = catalog.get_items([line["item_code"] for line in order["items"]])
	discounts.list_discounts()
	orders.get_orders([event.reference_name])
	shipment = orders.record_shipment(event.reference_name, awb=f"AWB-{event.id}"[:140], carrier="Courier")
	frappe.flags.commera_sdk_reads.append((frappe.session.user, order["name"], len(items), shipment))


def give_the_account_all_it_had():
	"""The account as every shop made it before: it held the server administrator's role."""
	add_plugin_user()
	had = [role for role in WITHHELD_ROLES if frappe.db.exists("Role", role)]
	frappe.get_doc("User", PLUGINS_USER).add_roles(*had)
	return had


class TestTheRolesOfThePluginAccount(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.clear_cache, user=PLUGINS_USER)
		self.addCleanup(frappe.db.rollback)

	def test_a_migrate_takes_back_the_roles_of_the_server_administrator(self):
		had = give_the_account_all_it_had()
		self.assertIn("System Manager", had)
		self.assertIn("System Manager", frappe.get_roles(PLUGINS_USER))

		add_plugin_user()

		roles = set(frappe.get_roles(PLUGINS_USER))
		self.assertEqual(roles & set(WITHHELD_ROLES), set())
		self.assertLessEqual({"Accounts Manager", "Sales Manager", "Commera Admin"}, roles)
		self.assertTrue(frappe.db.get_value("User", PLUGINS_USER, "enabled"))

	def test_a_new_account_is_made_without_them(self):
		frappe.delete_doc("User", PLUGINS_USER, ignore_permissions=True, force=True)

		add_plugin_user()

		self.assertEqual(set(frappe.get_roles(PLUGINS_USER)) & set(WITHHELD_ROLES), set())


class TestNobodySignsInWithThePluginAccount(IntegrationTestCase):
	def setUp(self):
		add_plugin_user()

	def test_no_way_in_makes_a_session(self):
		"""A password, a sign-in link, OAuth and `bench browse` all end in LoginManager.post_login."""
		self.enterContext(testing.without_commits())
		self.addCleanup(frappe.db.rollback)
		# the refusal is written in the Activity Log, with the address of the request
		self.addCleanup(setattr, frappe.local, "request_ip", getattr(frappe.local, "request_ip", None))
		frappe.local.request_ip = "127.0.0.1"
		for name in (PLUGINS_USER, PLUGINS_USER.upper()):
			with self.subTest(name=name):
				tried = {"user": PLUGINS_USER, "operation": "Login", "status": "Failed"}
				before = frappe.db.count("Activity Log", tried)
				manager = LoginManager.__new__(LoginManager)
				with patch.object(LoginManager, "make_session") as make_session:
					with self.assertRaises(frappe.AuthenticationError):
						manager.login_as(name)
				make_session.assert_not_called()
				self.assertEqual(frappe.db.count("Activity Log", tried), before + 1)

	def test_an_api_key_opens_no_request(self):
		self.assertIn("commera.neo_plugin_events.refuse_plugin_user_request", hooks.auth_hooks)
		self.addCleanup(frappe.set_user, frappe.session.user)
		frappe.set_user(PLUGINS_USER)
		with self.assertRaises(frappe.AuthenticationError):
			refuse_plugin_user_request()

	def test_everybody_else_still_signs_in(self):
		for user in ("Administrator", "Guest", "nobody@example.com"):
			with self.subTest(user=user):
				refuse_plugin_user_login(frappe._dict(user=user))
		refuse_plugin_user_request()


class PluginAccountWatch:
	"""The shop's own handlers, played by the real queue under the account a migrate leaves."""

	def watch_the_account(self):
		self.addCleanup(frappe.clear_cache, user=PLUGINS_USER)
		give_the_account_all_it_had()
		add_plugin_user()
		reset_webhooks(self)
		self.webhook = make_webhook(list(EVENTS)).name
		self.refused = []
		check = frappe.permissions.has_permission

		def note_a_refusal(doctype, ptype="read", *args, **kwargs):
			allowed = check(doctype, ptype, *args, **kwargs)
			# The bell of an order asks each of the shop's people's own right: no right of the account is missing there.
			if not allowed and (kwargs.get("user") or frappe.session.user) == PLUGINS_USER:
				self.refused.append((doctype, ptype))
			return allowed

		self.enterContext(patch.object(frappe.permissions, "has_permission", side_effect=note_a_refusal))
		self.enterContext(patch("commera.events.webhooks.http_post", return_value=make_response()))
		test_order_event_emails.run_enqueued_jobs_now(self)
		frappe.db.after_commit.reset()
		catalog_events.reset_changed_products()

	def act_as_the_merchant(self):
		merchant = create_user("account-merchant@example.com", COMMERA_ADMIN).name
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user(merchant)

	def assert_heard(self, *events: str):
		"""Each event reached every one of its handlers at its first attempt, and no right was missing."""
		heard = {log.event: log.status for log in get_logs(self.webhook)}
		self.assertEqual({event: heard.get(event) for event in events}, dict.fromkeys(events, "Done"))
		self.assertEqual(self.refused, [])
		deliveries = frappe.get_all(
			"Commera Event Delivery",
			filters={"creation": (">=", frappe.db.get_value("Commera Webhook", self.webhook, "creation"))},
			fields=["handler", "status", "attempts"],
		)
		self.assertEqual({(row.status, row.attempts) for row in deliveries}, {("Done", 1)}, deliveries)


class TestAnOrderRunsUnderThePluginAccount(PluginAccountWatch, test_payment_hooks.TestPaymentHookIdempotency):
	get_queued_emails = test_customer_emails.TestCustomerEmails.get_queued_emails

	def setUp(self):
		super().setUp()
		seed_customer_emails()
		self.watch_the_account()

	def subjects(self, sales_order: str) -> list[str]:
		return [email["subject"] for email in self.get_queued_emails(sales_order)]

	def pay(self) -> str:
		on_payment_request_update(self.payment_request)
		[sales_order] = self.submitted_sales_orders()
		return sales_order

	def test_an_order_its_payment_and_its_refund(self):  # role-check: ok the provider's callback pays
		sales_order = self.pay()
		self.assert_heard("order_placed", "order_paid")
		self.assertEqual(self.subjects(sales_order), [f"Order {sales_order} confirmed"])

		credit_part_of(frappe.get_doc("Sales Order", sales_order), 80)
		self.act_as_the_merchant()
		with testing.without_commits():
			refund = create_refund_payment_entry(sales_order, 50)
		frappe.db.after_commit.run()

		self.assertTrue(refund)
		self.assert_heard("order_placed", "order_paid", "order_refunded")


# Extended only for its checkout: its own tests already run in test_payment_hooks.
for test_name in defaultTestLoader.getTestCaseNames(test_payment_hooks.TestPaymentHookIdempotency):
	setattr(TestAnOrderRunsUnderThePluginAccount, test_name, None)


class TestAPluginRunsUnderThePluginAccount(PluginAccountWatch, IntegrationTestCase):
	"""Unlike the shop's own two handlers, a plugin asks the account's rights: the ones it keeps are enough."""

	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		order = make_test_sales_order(order_type=STORE_ORDER_TYPE)
		order.db_set(
			{
				"shipping_address_name": create_test_address("India", "Customer", order.customer),
				"company_address": create_test_address("India"),
			}
		)
		self.sales_order = order.name
		self.watch_the_account()
		frappe.flags.commera_sdk_reads = []
		self.addCleanup(frappe.flags.pop, "commera_sdk_reads", None)
		patch_app_hooks(self, {"commera_events": {"order_paid": [READ_THROUGH_THE_SDK]}})

	def test_it_reads_the_order_and_books_its_parcel(self):
		fire_event("order_paid", "Sales Order", self.sales_order)

		[(user, order, items, shipment)] = frappe.flags.commera_sdk_reads
		self.assertEqual((user, order, items), (PLUGINS_USER, self.sales_order, 1))
		self.assertEqual(frappe.db.get_value("Shipment", shipment, "docstatus"), 1)
		self.assertEqual(self.refused, [])

	def test_it_is_refused_once_the_account_holds_no_role(self):
		frappe.db.delete("Has Role", {"parent": PLUGINS_USER})
		frappe.clear_cache(user=PLUGINS_USER)

		fire_event("order_paid", "Sales Order", self.sales_order)

		self.assertEqual(frappe.flags.commera_sdk_reads, [])
		self.assertIn(("Sales Order", "read"), self.refused)


class TestTheCatalogueRunsUnderThePluginAccount(PluginAccountWatch, ProductDetailPriceTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		super().setUp()
		route = self.make_priced_variant("ACCOUNT", default_rate=10)
		self.item_code = frappe.db.get_value("Style Attribute Variant", {"route": route}, "item_style")
		self.watch_the_account()

	def test_a_product_its_stock_its_collection_a_page_and_the_menu_change(self):
		self.act_as_the_merchant()
		item = frappe.get_doc("Item", self.item_code)
		item.description = "A new description"
		item.save()
		save_page(title=f"Account {self.suffix}", content="<p>Hello</p>", published=1)
		frappe.get_doc("Item Group", self.item_group).save()
		frappe.get_doc("Commera Settings").save()
		frappe.db.after_commit.run()
		catalog_events.fire_inventory_changed(self.item_code)

		self.assert_heard(
			"product_updated", "inventory_changed", "collection_updated", "page_updated", "menu_updated"
		)

	def test_the_account_reads_what_the_shop_sells(self):
		with as_plugin_user("commera"):
			self.assertEqual(list(catalog.get_items([self.item_code])), [self.item_code])
		self.assertEqual(self.refused, [])
