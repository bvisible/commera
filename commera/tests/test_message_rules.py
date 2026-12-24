# //// Neoffice — added file (no upstream equivalent)
"""A refusal said to one app holds for all of them, and one review is asked after one delivery, whoever asks: the shop
asks the others before it writes, and answers them."""

from unittest.mock import patch

import frappe
from frappe.utils import add_to_date

from commera import message_rules
from commera.abandoned_checkout.recovery import (
	AUDIENCE_ANYONE,
	get_suppression_reason,
	unsubscribe_recovery_email,
)
from commera.automation import follow_up_steps, follow_ups, quest_flows, templates
from commera.b2b import quote_reminders
from commera.plugin_events import fire_event
from commera.tests.test_follow_ups import FollowUpCase

ANOTHER_APP = "zz_another_app.answers"


class MessageRulesCase(FollowUpCase):
	def another_app(self, hook, answer):
		"""An app installed beside the shop, that answers this hook."""
		hooks, attr = frappe.get_hooks, frappe.get_attr
		self.enterContext(
			patch.object(
				frappe,
				"get_hooks",
				side_effect=lambda name=None, *args, **kwargs: (
					[ANOTHER_APP] if name == hook else hooks(name, *args, **kwargs)
				),
			)
		)
		self.enterContext(
			patch.object(
				frappe, "get_attr", side_effect=lambda path: answer if path == ANOTHER_APP else attr(path)
			)
		)


class TestARefusalSaidElsewhere(MessageRulesCase):  # role-check: ok a background job sends these emails
	def test_no_email_leaves_after_an_order(self):
		order, other = self.make_order(), self.make_order()
		asked = []

		def refused(customer, address):
			asked.append((customer, address))
			return customer == order.customer

		self.another_app(message_rules.REFUSES, refused)

		self.assertEqual(self.reason(order=order), "unsubscribed")
		self.assertIsNone(self.reason(order=other))
		self.assertEqual(asked[0], (order.customer, order.contact_email))

	def test_no_reminder_of_a_cart_leaves(self):
		cart = frappe._dict(status="Abandoned", email="zz-refused-elsewhere@example.com")
		self.another_app(message_rules.REFUSES, lambda customer, address: address == cart.email)

		self.assertIn("unsubscribed", get_suppression_reason(cart, AUDIENCE_ANYONE))

	def test_no_reminder_of_a_quote_leaves(self):
		quote = frappe._dict(
			commera_is_b2b_quote=1,
			docstatus=1,
			status="Open",
			quotation_to="Customer",
			party_name="ZZ Buyer",
			contact_email="zz-refused-elsewhere@example.com",
		)
		self.enterContext(patch.object(quote_reminders, "get_requesters", return_value="Everyone"))
		for check in ("has_linked_order", "has_received_payment"):
			self.enterContext(patch.object(quote_reminders, check, return_value=False))
		self.enterContext(patch.object(quote_reminders, "effective_quote_status", return_value="Quoted"))
		self.enterContext(patch.object(quote_reminders, "is_quote_buyer", return_value=True))
		self.assertIsNone(quote_reminders.get_reminder_block_reason(quote))

		self.another_app(message_rules.REFUSES, lambda customer, address: customer == "ZZ Buyer")

		self.assertIn("refused", quote_reminders.get_reminder_block_reason(quote))

	def test_an_app_that_cannot_answer_stops_the_email(self):
		def broken(customer, address):
			raise frappe.DoesNotExistError("no table")

		order = self.make_order()
		self.another_app(message_rules.REFUSES, broken)

		with self.assertRaises(frappe.DoesNotExistError):
			self.reason(order=order)


class TestWhatTheShopAnswers(MessageRulesCase):  # role-check: ok asked by the job of another app
	def test_the_shop_says_who_refused_it(self):
		self.assertIn("commera.message_rules.refuses", frappe.get_hooks(message_rules.REFUSES))
		order, other = self.make_order(), self.make_order()
		self.assertFalse(message_rules.refuses(order.customer, order.contact_email))

		unsubscribe_recovery_email(order.contact_email)

		self.assertTrue(message_rules.refuses(address=order.contact_email.upper()))
		self.assertFalse(message_rules.refuses(other.customer, other.contact_email))

	def test_a_refusal_holds_for_the_other_addresses_of_the_customer(self):
		"""They ordered with one address and refused; the other app knows them by another."""
		order = self.make_order()
		contact = frappe.get_doc(
			{
				"doctype": "Contact",
				"first_name": "Zoé",
				"email_ids": [{"email_id": order.contact_email, "is_primary": 1}],
				"links": [{"link_doctype": "Customer", "link_name": order.customer}],
			}
		).insert(ignore_permissions=True)
		self.assertTrue(contact.name)
		unsubscribe_recovery_email(order.contact_email)

		self.assertTrue(message_rules.refuses(order.customer, "zz-her-other-address@example.com"))

	def test_a_refusal_of_every_email_is_one(self):
		order = self.make_order()
		frappe.get_doc(
			{"doctype": "Email Unsubscribe", "email": order.contact_email, "global_unsubscribe": 1}
		).insert(ignore_permissions=True)

		self.assertTrue(message_rules.refuses(order.customer, order.contact_email))
		self.assertTrue(message_rules.refuses(address=order.contact_email))


class TestOneReviewForOneDelivery(MessageRulesCase):  # role-check: ok a background job sends these emails
	def ask_for_a_review(self, order, automation="zz-automation"):
		asks = {**follow_ups.texts()["review"], "asks_for_review": True}
		return follow_up_steps.send(order, asks, {}, automation=automation, step="step_1", outputs={})

	def test_two_automations_ask_once(self):
		order, other = self.make_order(), self.make_order()

		self.assertEqual(self.ask_for_a_review(order)["status"], "Sent")
		again = self.ask_for_a_review(order, automation="zz-another")

		self.assertEqual(again["status"], "Skipped")
		self.assertIn("already asked", again["detail"])
		self.assertEqual(self.send(order, step="step_2")["status"], "Sent")
		self.assertEqual(self.ask_for_a_review(other)["status"], "Sent")

	def test_nothing_is_asked_once_another_app_did_since_the_delivery(self):
		order = self.make_order()
		fire_event("order_delivered", "Sales Order", order.name)
		delivered = follow_ups.handed_over_on(order.name)
		asked = [add_to_date(delivered, days=-1)]
		self.another_app(message_rules.REVIEW_ASKED, lambda customer, address, since: asked[0] > since)

		asked[0] = add_to_date(delivered, days=1)
		self.assertEqual(self.ask_for_a_review(order)["status"], "Skipped")
		asked[0] = add_to_date(delivered, days=-1)
		self.assertEqual(self.ask_for_a_review(order)["status"], "Sent")

	def test_a_review_asked_as_a_trial_was_not(self):
		order = self.make_order()
		with patch.dict(frappe.flags, {"in_automation_trial": True}):
			self.ask_for_a_review(order)

		self.assertEqual(self.ask_for_a_review(order)["status"], "Sent")

	def test_the_shop_says_whom_it_asked(self):
		self.assertIn(
			"commera.automation.follow_ups.asked_for_a_review", frappe.get_hooks(message_rules.REVIEW_ASKED)
		)
		order, other = self.make_order(), self.make_order()
		before = add_to_date(None, days=-90)
		self.assertFalse(follow_ups.asked_for_a_review(customer=order.customer, since=before))
		self.ask_for_a_review(order)

		self.assertTrue(follow_ups.asked_for_a_review(customer=order.customer, since=before))
		self.assertTrue(follow_ups.asked_for_a_review(address=order.contact_email, since=before))
		self.assertFalse(
			follow_ups.asked_for_a_review(customer=order.customer, since=add_to_date(None, minutes=5))
		)
		self.assertFalse(
			follow_ups.asked_for_a_review(customer=other.customer, address=other.contact_email, since=before)
		)
		self.assertFalse(follow_ups.asked_for_a_review(since=before))

	def test_every_starter_that_asks_for_a_review_says_so(self):
		heading = follow_ups.texts()["review"]["heading"]
		found = 0
		for build in quest_flows.BUILDERS.values():
			_trigger, steps = build("zz-merchant@example.com")
			for step in steps:
				config = frappe.parse_json(step.get("configJson") or "{}")
				if config.get("heading") == heading:
					found += 1
					self.assertTrue(config["asks_for_review"])
		for build in (templates.build_follow_up_7_14_21, templates.build_post_delivery_review_request):
			for action in build("zz-merchant@example.com")["actions"]:
				params = frappe.parse_json(action["params"])
				if params.get("heading") == heading:
					found += 1
					self.assertTrue(params["asks_for_review"])
		self.assertEqual(found, 4)
