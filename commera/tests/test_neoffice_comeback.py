# //// Neoffice — added file (no upstream equivalent)
"""The shop's messages on the ERP's page « Bring back »: what customers receive, and nothing the merchant receives."""

import unittest
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera import neoffice_comeback
from commera.automation import quest_flows
from commera.automation.engine import quest_is_installed
from commera.commera_payment_gateways.payment_modes import get_shop_company

MERCHANT = "zz-merchant@example.com"


def workflow(template: str, status: str = "active", **changes) -> dict:
	trigger, steps = quest_flows.BUILDERS[template](MERCHANT)
	draft = {**quest_flows.definition(template, trigger, steps), **changes}
	return {"id": template, "status": status, "draft": draft, "revision": 1, "run_as": "Administrator"}


def cart_workflow(status: str = "active") -> dict:
	return {
		"id": "cart",
		"status": status,
		"draft": quest_flows.recovery_definition(6, "Anyone"),
		"revision": 1,
	}


@unittest.skipUnless(quest_is_installed(), "needs the Automations app")
class TestTheShopOnBringBack(IntegrationTestCase):
	def rows(self, *workflows, space="sales", company=None, manages=True):
		with (
			patch.object(quest_flows, "workflows_without_their_runs", return_value=list(workflows)),
			patch.object(quest_flows, "available", return_value=manages),
			patch.object(quest_flows, "may_manage", return_value=manages),
		):
			found = neoffice_comeback.rows(space, company or get_shop_company())
		return {row["key"]: row for row in found}

	def test_the_page_asks_the_shop(self):
		self.assertIn("commera.neoffice_comeback.rows", frappe.get_hooks("neoffice_comeback_rows"))

	def test_what_customers_receive_is_shown_and_what_the_merchant_receives_is_not(self):
		found = self.rows(*[workflow(template) for template in quest_flows.BUILDERS], cart_workflow())

		self.assertEqual(
			set(found),
			{
				"shop_cart_reminder",
				"shop_post_delivery_review",
				"shop_win_back_60d",
				"shop_b2b_quote_followup",
				"shop_follow_up_7_14_21",
				"shop_follow_up_30_60_90",
				"shop_restock_reminder",
			},
		)
		self.assertTrue(all(row["section"] == "shop" and row["on"] for row in found.values()))

	def test_a_message_says_the_days_it_leaves_on(self):
		found = self.rows(workflow("follow_up_7_14_21"), workflow("post_delivery_review", status="paused"))

		said = found["shop_follow_up_7_14_21"]["said"]
		self.assertTrue(all(day in said for day in ("7", "14", "21")), said)
		self.assertIn("5", found["shop_post_delivery_review"]["said"])
		self.assertFalse(found["shop_post_delivery_review"]["on"])

	def test_steps_that_branch_say_no_day(self):
		_trigger, steps = quest_flows.BUILDERS["post_delivery_review"](MERCHANT)
		branches = [{"kind": "branch", "label": "x", "branches": [{"steps": steps}], "elseSteps": steps}]
		row = self.rows(workflow("post_delivery_review", steps=branches))["shop_post_delivery_review"]

		self.assertIn("2", row["said"])
		self.assertNotIn("5", row["said"])

	def test_the_cart_reminder_is_there_before_its_automation_is(self):
		row = self.rows()["shop_cart_reminder"]

		self.assertFalse(row["on"])
		self.assertIn("10", row["said"])
		with patch("commera.api.admin.abandoned_checkouts.save_recovery_settings") as saved:
			row["switch"](True)
		saved.assert_called_once_with(enabled=True, take_over=False)
		self.assertIn("6", self.rows(cart_workflow())["shop_cart_reminder"]["said"])

	def test_whoever_may_not_switch_reads_them_all_the_same(self):
		found = self.rows(workflow("post_delivery_review"), cart_workflow(), manages=False)

		self.assertEqual(len(found), 2)
		self.assertFalse([row for row in found.values() if row["switch"]])
		self.assertIsNone(found["shop_post_delivery_review"]["open"])

	def test_nothing_in_another_space_nor_for_another_company(self):
		self.assertEqual(self.rows(workflow("post_delivery_review"), space="salon"), {})
		self.assertEqual(self.rows(workflow("post_delivery_review"), company="zz another company"), {})


@unittest.skipUnless(quest_is_installed(), "needs the Automations app")
class TestTheSwitchIsQuests(IntegrationTestCase):
	def test_a_switch_publishes_and_pauses_the_workflow(
		self,
	):  # role-check: ok Quest asks for the account's own right
		frappe.set_user("Administrator")
		name = quest_flows.create_from_template("post_delivery_review")["name"]
		self.addCleanup(lambda: quest_flows.set_enabled(name, False))

		def row():
			found = neoffice_comeback.rows("sales", get_shop_company())
			return next(row for row in found if row["key"] == f"shop_{name}")

		self.assertFalse(row()["on"])
		row()["switch"](True)
		self.assertTrue(row()["on"])
		row()["switch"](False)
		self.assertFalse(row()["on"])

	def test_somebody_elses_message_asks_before_it_is_switched_on(
		self,
	):  # role-check: ok only the site's administrator may publish another account's workflow
		from quest_automations.store import load, put

		frappe.set_user("Administrator")
		message = quest_flows.create_from_template("post_delivery_review")["name"]
		cart = quest_flows.save_recovery(enabled=False)["flow_name"]
		for name, key in ((message, f"shop_{message}"), (cart, "shop_cart_reminder")):

			def row(key=key):
				found = neoffice_comeback.rows("sales", get_shop_company())
				return next(row for row in found if row["key"] == key)

			with self.subTest(key):
				put(name, "Workflow", {**load(name, True), "run_as": "Guest"})
				self.assertIn("Guest", row()["ask"])
				with self.assertRaisesRegex(frappe.ValidationError, "Guest"):
					row()["switch"](True)
				self.assertFalse(row()["on"])
				row()["switch"](True, True)
				self.assertTrue(row()["on"])
				self.assertIsNone(row()["ask"], "it is theirs from now on")
				row()["switch"](False)
