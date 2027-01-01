# //// Neoffice — added file (no upstream equivalent)
"""The reminder of an abandoned cart waits in a Quest run: a shopper who comes back or orders ends it.

The acts are played by the visitor of the shop (Guest); the flow is the decor.
"""

import time
import unittest
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, now_datetime

from commera import closure
from commera.abandoned_checkout import neo_closed_shop, tracker
from commera.abandoned_checkout.recovery import AUDIENCE_ANYONE
from commera.automation import quest_flows
from commera.automation.engine import quest_is_installed
from commera.platform.roles import COMMERA_ADMIN, add_commera_roles

try:
	from frappe.tests.roles import as_role
except (
	ImportError
):  # upstream Frappe, which the second CI lane runs, has no personas (nor Quest: the class is skipped)
	as_role = None

QUEST_HERE = quest_is_installed()
CHECKOUT = tracker.ABANDONED_CHECKOUT_DOCTYPE
OWNER = "zz-quest-wait-owner@example.com"


@unittest.skipUnless(QUEST_HERE and as_role, "needs Quest Automations and the personas")
class TestQuestReminderWaits(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		# Quest's worker commits as it goes: held here, or the flow, its publisher and the carts stay on the site.
		self.enterContext(patch.object(frappe.db, "commit"))
		from quest_automations.store import TRIGGER_CACHE

		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(frappe.cache.delete_value, TRIGGER_CACHE)
		self.addCleanup(setattr, frappe.flags, "mute_emails", frappe.flags.mute_emails)
		frappe.flags.mute_emails = True
		frappe.local.commera_quest_actions = None
		# The decor: the reminder flow, on for one hour, set by the person who published it. A site that holds one
		# already (a clone of osiris does) keeps its publisher: Quest does not let another person republish it.
		add_commera_roles()
		existing = quest_flows.recovery_row()
		publisher = (
			frappe.db.get_value("Automation Record", existing["id"], "owner")
			if existing
			else self.make_owner()
		)
		frappe.set_user(publisher)
		quest_flows.save_recovery(enabled=True, delay_hours=1, audience=AUDIENCE_ANYONE)
		self.flow = quest_flows.recovery_row()["id"]
		frappe.set_user("Administrator")

	def make_owner(self) -> str:
		if not frappe.db.exists("User", OWNER):
			frappe.get_doc(
				{
					"doctype": "User",
					"email": OWNER,
					"first_name": "ZZ Quest Wait",
					"send_welcome_email": 0,
					"roles": [{"role": role} for role in (COMMERA_ADMIN, "Automations")],
				}
			).insert(ignore_permissions=True)
		return OWNER

	def abandon_a_checkout(self):
		"""A checkout the sweep has just found idle: the reminder run is born and waits for its hour."""
		checkout = frappe.get_doc(
			{
				"doctype": CHECKOUT,
				"status": "In Progress",
				"email": f"zz-wait-{frappe.generate_hash(length=8)}@example.com",
				"recovery_email_status": "Not Sent",
				"last_activity_at": add_to_date(now_datetime(), minutes=-20),
			}
		)
		checkout.insert(ignore_permissions=True, ignore_mandatory=True)
		return self.find_it_idle(checkout.name)

	def find_it_idle(self, name: str):
		from quest_automations import jobs
		from quest_automations.store import Store

		before = {run["id"] for run in Store().runs(self.flow)}
		with patch("frappe.enqueue") as enqueue:
			self.assertTrue(tracker.transition_checkout_to_abandoned(name))
		payloads = [
			call.kwargs["payload"]
			for call in enqueue.call_args_list
			if call.args and call.args[0] == "quest_automations.jobs.receive_document"
		]
		self.assertEqual(len(payloads), 1)
		with patch.object(jobs, "wake"):
			jobs.receive_document(payloads[0])
		runs = [run for run in Store().runs(self.flow) if run["input"]["name"] == name]
		runs = [run["id"] for run in runs if run["id"] not in before]
		self.assertEqual(len(runs), 1)
		return frappe.get_doc(CHECKOUT, name), runs[0]

	def make_order(self) -> str:
		"""The row the checkout links to when an order closes it, written as it is: no numbering or masters needed."""
		key = frappe.generate_hash(length=8)
		customer = frappe.get_doc(
			{"doctype": "Customer", "customer_name": f"ZZ Wait Shopper {key}", "customer_type": "Individual"}
		)
		customer.name = customer.customer_name
		customer.db_insert()
		order = frappe.get_doc(
			{
				"doctype": "Sales Order",
				"customer": customer.name,
				"customer_name": customer.customer_name,
				"company": frappe.db.get_value("Company", {}, "name"),
				"order_type": "Shopping Cart",
				"grand_total": 250,
				"transaction_date": frappe.utils.nowdate(),
			}
		)
		order.name = f"ZZ-WAIT-{key}"
		order.db_insert()
		return order.name

	def put_to_wait(self, run_id: str):
		"""What the engine does once the run reaches its wait step: the run sleeps until its hour is over."""
		from quest_automations.store import load, put

		run = load(run_id, True)
		run.update(status="waiting", due=time.time() + 3600)
		put(run_id, "Run", run, run["workflow_id"])

	def end_the_wait(self, run_id: str):
		"""The hour has come: the worker takes the run to its next step, as the person who published the flow."""
		from quest_automations.core.graph import process
		from quest_automations.store import Store, load, put

		run = load(run_id, True)
		run.update(status="running", due=time.time())
		put(run_id, "Run", run, run["workflow_id"])
		frappe.set_user(run["run_as"])
		process(run, Store())
		frappe.set_user("Administrator")

	def status_of(self, run_id: str) -> str:
		from quest_automations.store import Store

		return Store().run(run_id)["status"]

	def test_a_shopper_who_comes_back_ends_the_wait_of_his_reminder(self):
		checkout, run_id = self.abandon_a_checkout()
		other_checkout, other_run_id = self.abandon_a_checkout()
		self.put_to_wait(run_id)
		self.put_to_wait(other_run_id)

		with as_role("Guest"):
			tracker.reset_abandoned_wait_if_needed(checkout)

		self.assertEqual(checkout.status, "In Progress")
		self.assertEqual(self.status_of(run_id), "canceled")
		self.assertEqual(self.status_of(other_run_id), "waiting")
		self.assertEqual(other_checkout.status, "Abandoned")

	def test_a_run_not_yet_started_is_ended_too(self):
		checkout, run_id = self.abandon_a_checkout()
		self.assertEqual(self.status_of(run_id), "queued")

		with as_role("Guest"):
			tracker.reset_abandoned_wait_if_needed(checkout)

		self.assertEqual(self.status_of(run_id), "canceled")

	def test_an_order_ends_the_wait_and_the_run_says_why(self):
		from quest_automations.store import Store

		checkout, run_id = self.abandon_a_checkout()
		self.put_to_wait(run_id)

		with as_role("Guest"):
			tracker.recover_single_checkout(checkout.name, self.make_order())

		self.assertEqual(frappe.db.get_value(CHECKOUT, checkout.name, "status"), "Recovered")
		self.assertEqual(self.status_of(run_id), "canceled")
		self.assertIn("order", Store().run(run_id)["error"].lower())

	def test_a_checkout_that_expires_ends_the_wait(self):
		checkout, run_id = self.abandon_a_checkout()
		self.put_to_wait(run_id)
		frappe.db.set_value(CHECKOUT, checkout.name, "abandoned_at", add_to_date(now_datetime(), days=-31))

		tracker.cleanup_old_abandoned_checkouts()

		self.assertEqual(frappe.db.get_value(CHECKOUT, checkout.name, "status"), "Expired")
		self.assertEqual(self.status_of(run_id), "canceled")

	def test_a_run_that_already_ended_keeps_its_story(self):
		checkout, run_id = self.abandon_a_checkout()
		from quest_automations.store import load, put

		run = load(run_id, True)
		run.update(status="succeeded", exit_reason="done")
		put(run_id, "Run", run, run["workflow_id"])

		with as_role("Guest"):
			tracker.cancel_pending_waits(checkout.name)

		self.assertEqual(self.status_of(run_id), "succeeded")

	def test_a_shop_closed_meanwhile_ends_the_wait_and_its_opening_starts_another(self):
		from quest_automations.store import Store

		checkout, run_id = self.abandon_a_checkout()
		self.put_to_wait(run_id)
		closed = frappe._dict(by=closure.EVERY_SHOP, message="", ends=None)

		with (
			patch.object(closure, "find", return_value=closed),
			patch("commera.emails.notifications.deliver_customer_email") as deliver,
		):
			self.end_the_wait(run_id)
			neo_closed_shop.start_again()
			self.assertEqual(frappe.db.get_value(CHECKOUT, checkout.name, "status"), "Abandoned")
		deliver.assert_not_called()
		run = Store().run(run_id)
		self.assertEqual((run["status"], run["error"]), ("canceled", neo_closed_shop.WHY))
		said = {row["name"]: row["error_summary"] for row in quest_flows.runs(self.flow, 0, 20)["runs"]}
		self.assertEqual(said[run_id], neo_closed_shop.say_why())

		with patch.object(closure, "find", return_value=None):
			neo_closed_shop.start_again()
		self.assertEqual(frappe.db.get_value(CHECKOUT, checkout.name, "status"), "In Progress")
		_checkout, again = self.find_it_idle(checkout.name)
		self.assertEqual((self.status_of(again), self.status_of(run_id)), ("queued", "canceled"))
