# //// Neoffice — added file (no upstream equivalent)
"""The card of Wallee is typed on the checkout of this shop. The former one reads the same account and draws the first of its
methods alone in its page: the account changes when this shop opens, and is given back when the former one sells again."""

from unittest.mock import patch

import frappe

from commera.commera_payment_gateways.connectors import PROFILE_DOCTYPE, clear_available_payment_modes
from commera.tests.full_queue import play_whole_rollbacks
from commera.tests.test_swiss_payments import SwissGatewayCase
from commera.tests.test_webshop_catalog_migration import MigrationCase
from commera.webshop_catalog import migration, takeover

ACCOUNT = "Wallee Settings"


class TestWalleeOnceTheShopOpens(MigrationCase):  # role-check: ok we run the takeover, a job
	def setUp(self):
		super().setUp()
		if "payments" not in frappe.get_installed_apps():
			self.skipTest("the payments app is not installed")
		self.publish(self.plain, web_item_name="Oak Table")
		frappe.db.set_global(takeover.PROGRESS, None)  # the site may have been taken over for real
		SwissGatewayCase.configure_providers(self)
		self.addCleanup(clear_available_payment_modes)
		# A new site has none until somebody turns Wallee on.
		if not frappe.db.exists(PROFILE_DOCTYPE, "Wallee"):
			frappe.get_doc(
				{"doctype": PROFILE_DOCTYPE, "name": "Wallee", "gateway_settings": "Wallee Gateway Settings"}
			).insert(ignore_permissions=True)
		frappe.db.set_value(PROFILE_DOCTYPE, "Wallee", "enabled", 1)
		self.account = frappe.get_doc("Wallee Gateway Settings").find_provider()
		if not frappe.db.exists(ACCOUNT, self.account):
			frappe.get_doc({"doctype": ACCOUNT, "provider": self.account}).insert(ignore_permissions=True)

	def read(self) -> str:
		return frappe.db.get_value(ACCOUNT, self.account, "payment_mode")

	def start_from(self, mode: str):
		frappe.db.set_value(ACCOUNT, self.account, "payment_mode", mode)

	def test_the_account_changes_at_the_opening_and_comes_back_with_the_former_shop(self):
		self.start_from("Redirect")
		publish, meanwhile = migration.RUNNERS["publication"], []

		def look(*asked):
			meanwhile.append(self.read())
			return publish(*asked)

		with patch.dict(migration.RUNNERS, publication=look):
			migration.run()
		self.assertEqual(meanwhile, ["Redirect"], "the former shop still sells")
		self.assertEqual(self.read(), "iFrame")

		migration.rollback()
		self.assertEqual(self.read(), "Redirect")

	def test_a_takeover_that_stops_leaves_the_former_shop_its_account(self):
		play_whole_rollbacks(self)
		self.start_from("Redirect")

		def stop(*_asked):
			raise ValueError("ZZ stopped")

		with patch.dict(migration.RUNNERS, publication=stop):
			self.assertRaises(ValueError, migration.run)

		self.assertEqual(self.read(), "Redirect")

	def test_the_steps_undone_one_by_one_give_it_back_too(self):
		self.start_from("Redirect")
		migration.run()
		migration.run()  # Played again: nothing more to change, nor to forget
		self.assertEqual(self.read(), "iFrame")

		migration.rollback(steps=["products", "settings"])

		self.assertEqual(self.read(), "Redirect")

	def test_what_somebody_chose_stays(self):
		self.start_from("Lightbox")
		migration.run()
		self.assertEqual(self.read(), "Lightbox")
		migration.rollback()
		self.assertEqual(self.read(), "Lightbox")

		self.start_from("Redirect")
		migration.run()
		self.start_from("Lightbox")
		migration.rollback()
		self.assertEqual(self.read(), "Lightbox")
