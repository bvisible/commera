# //// Neoffice — added file (no upstream equivalent)
"""What a person at the edge of a shop's sheet meets: someone who is not its admin, a good value sent with a refused one, a
message wider than its field, a group or an hour the sheet must not keep. Each is played by the person who does it."""

import re

import frappe

from commera.api.admin import shops
from commera.tests import test_a_shops_own_rules as base
from commera.tests.test_admin_shops import CLERK, GROUP, MERCHANT, PROFILE, TITLE

NEW_FIELDS = ("custom_login_required", "custom_buying_mode", "custom_new_account_group")


class TestTheSheetAtItsEdges(base.ShopRulesCase):
	def row(self, name: str = TITLE) -> dict:
		return frappe.db.get_value(
			PROFILE,
			name,
			[
				*NEW_FIELDS,
				"maintenance_mode",
				"maintenance_message",
				"maintenance_ends",
				"hide_price_for_guest",
			],
			as_dict=True,
		)

	def test_who_is_not_the_admin_changes_no_rule_of_a_shop(self):
		before = self.row()
		attempts = (
			lambda: shops.save_shop(TITLE, {"login_required": 1}),
			lambda: shops.save_shop(TITLE, {"buying": "catalogue"}),
			lambda: shops.save_shop(TITLE, {"new_account_group": GROUP}),
			lambda: shops.set_shop_state(TITLE, "maintenance", "x", ends="2099-01-01 10:00:00"),
			lambda: shops.set_shop_state(TITLE, message="x"),
			lambda: shops.create_shop("ZZ Edge Intruder", "zz-edge-intruder.example.test"),
		)
		for user in (CLERK, base.CUSTOMER, "Guest"):
			frappe.set_user(user)
			for attempt in attempts:
				with self.subTest(user=user):
					self.assertRaises(frappe.PermissionError, attempt)
		frappe.set_user("Administrator")
		self.assertEqual(self.row(), before)
		self.assertFalse(frappe.db.exists(PROFILE, "ZZ Edge Intruder"))

	def test_a_refused_save_stores_nothing_of_what_came_with_it(self):
		before = self.row()
		for values in (
			{"login_required": 1, "buying": "nothing"},
			{"login_required": 1, "new_account_group": "No Such Group"},
			{"login_required": 1, "title": "T" * 300},
			{"buying": "catalogue", "domain": "x"},
		):
			with self.subTest(values=values):
				frappe.set_user(MERCHANT)
				self.assertRaises(frappe.ValidationError, shops.save_shop, TITLE, values)
				frappe.set_user("Administrator")
				self.assertEqual(self.row(), before)

	def test_a_domain_that_cannot_be_one_is_named_in_the_refusal(self):
		frappe.set_user(MERCHANT)
		for domain in ("a b.example.test", "atelier", "shop..example.test"):
			with self.subTest(domain=domain):
				self.assertRaisesRegex(
					frappe.ValidationError, re.escape(domain), shops.save_shop, TITLE, {"domain": domain}
				)
		self.assertRaisesRegex(
			frappe.ValidationError, "Write the shop's domain", shops.save_shop, TITLE, {"domain": " "}
		)

	def test_a_group_of_groups_is_no_group_for_a_new_account(self):
		frappe.set_user(MERCHANT)
		root = frappe.get_all("Customer Group", filters={"is_group": 1}, pluck="name", limit=1)
		self.assertTrue(root)
		self.assertRaises(frappe.ValidationError, shops.save_shop, TITLE, {"new_account_group": root[0]})
		self.assertIsNone(self.row()["custom_new_account_group"])

	def test_a_message_wider_than_its_field_is_cut_at_the_limit_and_its_tags_are_struck(self):
		frappe.set_user(MERCHANT)
		said = shops.set_shop_state(TITLE, "maintenance", "é<b>" + "m" * 600)["maintenance"]["message"]
		self.assertEqual(len(said), shops.MESSAGE_MAX)
		self.assertTrue(said.startswith("é" + "m"))
		self.assertNotIn("<", said)
		self.assertEqual(self.row()["maintenance_message"], said)

	def test_an_hour_that_cannot_be_read_closes_nothing(self):
		frappe.set_user(MERCHANT)
		for ends in ("pas une date", "2026-13-45 99:99:99", "<b>1</b>"):
			with self.subTest(ends=ends):
				self.assertRaises(
					frappe.ValidationError, shops.set_shop_state, TITLE, "maintenance", "x", ends=ends
				)
		self.assertEqual(self.row()["maintenance_mode"], 0)
		self.assertIsNone(self.row()["maintenance_ends"])
