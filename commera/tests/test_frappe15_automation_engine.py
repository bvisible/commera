# //// Neoffice — added file (no upstream equivalent)
import unittest

import frappe
from frappe.tests import IntegrationTestCase

from commera import frappe15
from commera.automation import quest_flows
from commera.automation.reference_flows import (
	require_automation_engine,
	update_abandoned_checkout_flow_config,
)
from commera.platform.roles import add_commera_roles
from commera.www.commera import get_boot

FRAPPE_15 = int(frappe.__version__.split(".")[0]) < 16


@unittest.skipUnless(FRAPPE_15, "Frappe 16 has the automation engine, which Commera then uses")
class TestWithoutTheAutomationEngine(IntegrationTestCase):
	"""Frappe 15 has no `frappe.automation_engine` and no Automation Flow: abandoned checkout events go nowhere,
	and nothing that reads a flow may fail."""

	def test_the_stub_engine_is_off_and_emits_nothing(self):
		from frappe.automation_engine import emit, is_enabled

		self.assertFalse(is_enabled())
		self.assertIsNone(emit("commera.checkout_abandoned", doc=None, payload={}, correlation_key="x"))
		self.assertFalse(frappe15.has_automation_engine())

	def test_the_abandoned_checkout_events_do_not_fail(self):
		from commera.abandoned_checkout.tracker import emit_abandoned_event, emit_order_placed_event

		checkout = frappe._dict(name="ACO-TEST", email="essais@example.com")

		self.assertIsNone(emit_abandoned_event(checkout))
		self.assertIsNone(emit_order_placed_event(checkout, "SO-TEST"))

	def test_the_roles_are_added_without_an_automation_flow_to_grant(self):
		add_commera_roles()

		self.assertFalse(frappe.db.exists("Custom DocPerm", {"parent": "Automation Flow"}))

	def test_the_flow_settings_say_so_instead_of_failing_on_a_missing_doctype(self):
		with self.assertRaises(frappe.ValidationError):
			require_automation_engine()
		with self.assertRaises(frappe.ValidationError):
			update_abandoned_checkout_flow_config(enabled=True)

	def test_the_dashboard_offers_automations_only_through_quest(self):
		frappe.set_user("Administrator")

		self.assertIs(get_boot()["can_use_automations"], quest_flows.available())

	def test_the_emails_list_has_no_row_for_the_abandoned_checkout_email(self):
		from commera.api.admin.customer_emails import get_customer_emails
		from commera.emails.notifications import seed_customer_emails

		frappe.set_user("Administrator")
		seed_customer_emails()

		# With Quest the reminder is a workflow and its email has a row; without it nothing would send it.
		listed = [row["email"] for row in get_customer_emails()]
		self.assertEqual("abandoned_checkout" in listed, quest_flows.available())


@unittest.skipUnless(FRAPPE_15, "Frappe 16 names the pickle protocol itself")
class TestRedisPickleProtocol(IntegrationTestCase):
	def test_the_variant_jobs_import_and_use_the_protocol_the_cache_holds(self):
		import pickle

		from frappe.utils.redis_wrapper import DEFAULT_PICKLE_PROTOCOL

		from commera.catalog import variant_jobs

		self.assertEqual(DEFAULT_PICKLE_PROTOCOL, pickle.DEFAULT_PROTOCOL)
		self.assertEqual(variant_jobs.DEFAULT_PICKLE_PROTOCOL, DEFAULT_PICKLE_PROTOCOL)
