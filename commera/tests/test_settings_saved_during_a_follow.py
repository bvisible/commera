# //// Neoffice — added file (no upstream equivalent)
"""A merchant saves the settings while a product goes online: they are saved, and what they were opened with never undoes what
the shop noted meanwhile of its pages."""

import frappe
from frappe.core.doctype.user_permission.test_user_permission import create_user

from commera.platform.roles import COMMERA_ADMIN
from commera.tests.test_website_item_follow import FollowCase
from commera.webshop_catalog import migration

SETTINGS = "Commera Settings"
MERCHANT = "settings-during-a-follow@example.com"


class TestTheSettingsAreSavedWhileAProductFollows(FollowCase):
	def setUp(self):
		super().setUp()
		create_user(MERCHANT, COMMERA_ADMIN)
		self.addCleanup(frappe.set_user, frappe.session.user)

	def open_settings(self):
		"""As a screen holds them: read now, sent back later."""
		return frappe.get_doc(SETTINGS)

	def save(self, settings):
		user = frappe.session.user
		frappe.set_user(MERCHANT)
		try:
			settings.custom_promise_note = "ZZ written meanwhile"
			settings.save()
		finally:
			frappe.set_user(user)
		self.assertEqual(frappe.db.get_single_value(SETTINGS, "custom_promise_note"), "ZZ written meanwhile")

	def test_settings_opened_before_a_product_goes_online_are_saved(self):
		self.publish(self.plain)
		settings = self.open_settings()

		self.sync(self.plain)

		self.save(settings)
		self.assertEqual([page.is_published for page in self.get_pages(self.plain)], [1])

	def test_a_product_taken_off_leaves_the_sale_after_older_settings_were_saved(self):
		self.publish(self.plain)
		settings = self.open_settings()
		self.sync(self.plain)
		self.save(settings)

		self.take_off(self.plain)
		report = self.sync(self.plain)

		self.assertEqual(report, {"withdrawn": 1})
		self.assertEqual([page.is_published for page in self.get_pages(self.plain)], [0])

	def test_a_takeover_is_undone_whole_after_older_settings_were_saved(self):
		self.publish(self.plain, self.template, *self.variants)
		settings = self.open_settings()
		migration.run_steps(["products", "publication"], codes=[self.plain, self.template])
		made = [page.name for product in (self.plain, self.template) for page in self.get_pages(product)]
		self.assertTrue(made)
		self.save(settings)

		migration.rollback(["products", "publication"])

		self.assertFalse(frappe.get_all(migration.PAGE, filters={"name": ["in", made]}))
