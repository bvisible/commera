# //// Neoffice — added file (no upstream equivalent): the number of a deleted order, given to the next one
"""An order given the number of a deleted one is confirmed to its own buyer and told to the shop's webhooks, and nothing of
the deleted one reaches them. The shop no longer gives it again by itself (orders/kept_number.py): the counter is put back."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.emails.notifications import seed_customer_emails
from commera.events.delivery import run_due_deliveries
from commera.events.outbox import fire_event, get_event_key
from commera.tests import test_customer_emails
from commera.tests.test_a_deleted_order_keeps_its_number import put_the_counter_back
from commera.tests.test_admin_customers import make_customer, make_item, make_webshop_order
from commera.tests.test_admin_orders import acting_as
from commera.tests.test_order_event_emails import run_enqueued_jobs_now
from commera.tests.test_webhooks import get_logs, make_response, make_webhook, reset_webhooks

FIRST_BUYER = "zz-number-first@example.com"
NEXT_BUYER = "zz-number-next@example.com"


class TestAnOrderNumberUsedAgain(IntegrationTestCase):
	clear_settings_cache = test_customer_emails.TestCustomerEmails.clear_settings_cache

	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(self.clear_settings_cache)
		self.addCleanup(setattr, frappe.flags, "mute_emails", frappe.flags.mute_emails)
		frappe.flags.mute_emails = True
		# A trial site holds the events of the orders it deleted before.
		frappe.db.delete("Commera Event", {"reference_doctype": "Sales Order"})
		seed_customer_emails()
		self.clear_settings_cache()
		reset_webhooks(self)
		self.hook = make_webhook(["order_placed", "order_cancelled"])
		self.post = self.enterContext(
			patch("commera.events.webhooks.http_post", return_value=make_response())
		)
		run_enqueued_jobs_now(self)

	def make_order(self, buyer):
		order = make_webshop_order(make_customer(), make_item())
		order.db_set("contact_email", buyer)
		return order

	def delete_then_order_again(self, order):
		"""The merchant deletes the draft; the next buyer's order takes its number."""
		with acting_as("client_admin"):
			frappe.delete_doc("Sales Order", order.name)
		put_the_counter_back(order)
		again = self.make_order(NEXT_BUYER)
		self.assertEqual(again.name, order.name)
		return again

	def emails_to(self, buyer):
		return frappe.get_all("Email Queue Recipient", {"recipient": buyer}, pluck="parent")

	def test_the_next_order_is_confirmed_to_its_buyer_and_told_to_the_webhooks_once(self):
		first = self.make_order(FIRST_BUYER)
		fire_event("order_placed", "Sales Order", first.name)
		self.assertEqual(len(self.emails_to(FIRST_BUYER)), 1)

		again = self.delete_then_order_again(first)
		fire_event("order_placed", "Sales Order", again.name)
		fire_event("order_placed", "Sales Order", again.name)

		self.assertEqual(len(self.emails_to(NEXT_BUYER)), 1)
		self.assertEqual(len(self.emails_to(FIRST_BUYER)), 1)
		logs = get_logs(self.hook.name)
		self.assertEqual([(log.reference_name, log.status) for log in logs], [(first.name, "Done")] * 2)
		# a receiver drops an id it has already seen
		self.assertEqual(len({log.event_id for log in logs}), 2)

	def test_a_number_used_once_keeps_its_plain_key(self):
		order = self.make_order(FIRST_BUYER)
		self.assertEqual(
			get_event_key("order_placed", "Sales Order", order.name, None), f"{order.name}-order_placed"
		)
		fire_event("order_placed", "Sales Order", order.name)
		self.assertEqual(
			get_event_key("order_placed", "Sales Order", order.name, None), f"{order.name}-order_placed"
		)
		self.assertEqual(
			get_event_key("order_refunded", "Sales Order", order.name, "PAY-1"),
			f"{order.name}-order_refunded-PAY-1",
		)

	def test_the_next_buyer_never_hears_that_the_deleted_order_is_cancelled(self):
		first = self.make_order(FIRST_BUYER)
		with patch.object(frappe, "enqueue"):  # the queue is long: nothing is delivered yet
			fire_event("order_cancelled", "Sales Order", first.name)
		again = self.delete_then_order_again(first)

		run_due_deliveries()

		self.assertEqual(self.emails_to(NEXT_BUYER), [])
		# the webhook was told by what the event itself holds: the shop's other software learns of the cancellation
		self.assertEqual([log.event for log in get_logs(self.hook.name)], ["order_cancelled"])
		fire_event("order_placed", "Sales Order", again.name)
		self.assertEqual(len(self.emails_to(NEXT_BUYER)), 1)
