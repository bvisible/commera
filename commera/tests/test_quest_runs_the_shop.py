# //// Neoffice — added file (no upstream equivalent)
"""Quest runs the shop's automations wherever it is installed, on Frappe 16 too: Frappe's own engine then gets nothing.
Played without Quest too, as in the CI: only the answer « Quest is here » is given."""

from unittest.mock import patch

import frappe
from frappe.email.doctype.email_account.email_account import EmailAccount
from frappe.tests import IntegrationTestCase

from commera.abandoned_checkout import tracker
from commera.api.admin import abandoned_checkouts
from commera.automation import engine, events, quest_flows, quest_nodes, reference_flows
from commera.frappe15 import has_automation_engine
from commera.platform.roles import COMMERA_ADMIN, add_commera_roles
from commera.tests import test_quest_automations
from commera.www.commera import get_boot


class QuestIsHere(IntegrationTestCase):
	make_user = test_quest_automations.TestQuestAutomations.make_user
	make_order = test_quest_automations.TestQuestAutomations.make_order
	event_context = test_quest_automations.TestQuestAutomations.event_context

	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.set_user, "Administrator")
		self.enterContext(patch.object(engine, "quest_is_installed", return_value=True))


class TestWhichEngine(IntegrationTestCase):
	def test_quest_runs_the_shop_wherever_it_is_installed(self):
		with patch.object(engine, "quest_is_installed", return_value=True):
			self.assertTrue(engine.quest_runs_the_shop())

	def test_without_quest_the_engine_of_frappe_16_runs_it(self):
		with patch.object(engine, "quest_is_installed", return_value=False):
			self.assertEqual(engine.quest_runs_the_shop(), not has_automation_engine())


class TestFrappesEngineGetsNothing(QuestIsHere):
	def test_an_order_is_not_told_to_it(self):
		with patch("frappe.automation_engine.is_enabled", return_value=True) as asked:
			events.emit_commerce_event("order_placed", "Sales Order", "ZZ-NO-ORDER")

		asked.assert_not_called()

	def test_a_cart_left_or_ordered_is_not_told_to_it(self):
		checkout = frappe._dict(name="ZZ-ACO", email="zz-left@example.com")
		with (
			patch("frappe.automation_engine.is_enabled", return_value=True),
			patch("frappe.automation_engine.emit") as emit,
		):
			tracker.emit_abandoned_event(checkout)
			tracker.emit_order_placed_event(checkout, "ZZ-NO-ORDER")

		emit.assert_not_called()

	def test_it_holds_no_reminder_of_ours(self):
		self.assertIsNone(reference_flows.ensure_abandoned_checkout_flow())
		self.assertIsNone(reference_flows.find_abandoned_checkout_flow_name())

	def test_who_may_not_open_quest_switches_nothing_on_in_it(self):
		add_commera_roles()
		frappe.set_user(self.make_user("zz-quest-rule-owner@example.com", [COMMERA_ADMIN, "Website Manager"]))
		with (
			patch.object(quest_flows, "available", return_value=False),
			self.assertRaisesRegex(frappe.ValidationError, "Automations app"),
		):
			abandoned_checkouts.save_recovery_settings(enabled=True)


class TestQuestTakesOver(QuestIsHere):
	def test_a_shopper_who_comes_back_ends_the_wait_of_quest(self):
		"""Frappe 16 has a queue of its own: stopping there left the reminder of Quest to leave after all."""
		with patch.object(quest_flows, "cancel_waiting_runs") as cancel:
			tracker.cancel_pending_waits("ZZ-ACO")

		cancel.assert_called_once_with("ZZ-ACO", False)

	def test_the_dashboard_opens_the_editor_of_quest_to_who_may(self):
		for may in (True, False):
			with self.subTest(may=may), patch.object(quest_flows, "available", return_value=may):
				boot = get_boot()
				self.assertEqual((boot["can_use_automations"], boot["quest_automations"]), (may, may))

	def test_a_step_that_needs_a_right_is_saved_by_who_has_it(self):
		"""Frappe 16's own steps are not asked who wrote them: the question reached a method that is not there."""
		add_commera_roles()
		group = {"customer_group": frappe.db.get_value("Customer Group", {"is_group": 0})}
		merchant = self.make_user("zz-quest-rule-owner@example.com", [COMMERA_ADMIN])
		stranger = self.make_user("zz-quest-rule-stranger@example.com", [])

		frappe.set_user(merchant)
		quest_nodes.validate(quest_nodes.CUSTOMER_GROUP, group)
		frappe.set_user(stranger)
		with self.assertRaises(ValueError):
			quest_nodes.validate(quest_nodes.CUSTOMER_GROUP, group)

	def test_what_a_shopper_wrote_is_never_run(self):
		"""Quest has filled the shopper's words in: rendered again by Frappe 16, a name such as this one would run."""
		add_commera_roles()
		self.order = self.make_order()
		frappe.set_user(self.make_user("zz-quest-rule-owner@example.com", [COMMERA_ADMIN]))
		wrote = "Zoé {{ 6 * 7 }}"
		with (
			patch("frappe.sendmail") as sendmail,
			patch.object(EmailAccount, "find_outgoing", return_value=True),
		):
			output = quest_nodes.execute(
				quest_nodes.STORE_EMAIL,
				{"subject": wrote, "heading": wrote, "message": wrote, "button_label": wrote},
				self.event_context(),
				"run",
				"step",
			)

		self.assertEqual(output["status"], "Sent")
		sent = sendmail.call_args.kwargs
		self.assertEqual(sent["subject"], wrote)
		self.assertEqual((sent["args"]["heading"], sent["args"]["button_label"]), (wrote, wrote))
		self.assertIn("{{ 6 * 7 }}", sent["args"]["message_html"])
