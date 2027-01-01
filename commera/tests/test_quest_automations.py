# //// Neoffice — added file (no upstream equivalent)
"""Where Quest is installed, the shop's automations are its workflows, on Frappe 15 and 16 (automation/engine.py).

The acts are played by the shop's owner (Commera Admin, with the role that opens Quest), never by Administrator.
"""

import unittest
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.translate import print_language

from commera.api.admin import abandoned_checkouts, automations
from commera.automation import quest_flows, quest_nodes
from commera.automation.engine import quest_is_installed
from commera.automation.templates import TEMPLATE_CATALOG
from commera.events.outbox import fire_event
from commera.localization.untranslated import get_app_translations
from commera.platform.roles import COMMERA_ADMIN, add_commera_roles
from commera.tests import shop_discounts
from commera.www.commera import get_boot

QUEST_HERE = quest_is_installed()
SHOPPER = "zz-quest-shopper@example.com"


class TestStoreEventName(IntegrationTestCase):
	def test_a_store_event_keeps_its_name_where_a_workflow_can_read_it(self):
		fire_event("menu_updated", "Commera Settings", "Commera Settings", repeatable=True)

		latest = frappe.get_all(
			"Commera Event",
			filters={"event": "menu_updated"},
			fields=["commerce_event"],
			order_by="creation desc",
			limit=1,
		)
		self.assertEqual(latest[0].commerce_event, "menu_updated")


class TestTheWordsOfTheTemplates(IntegrationTestCase):
	def test_a_starter_template_has_its_words_in_the_three_languages_of_the_shop(self):
		"""An automation made from one is named by them; the check of the catalogs reads no word kept in a list."""
		for lang in ("fr", "de", "it"):
			words = get_app_translations(lang)
			missing = [
				template[field]
				for template in TEMPLATE_CATALOG
				for field in ("title", "description")
				if not words.get(template[field])
			]
			with self.subTest(lang=lang):
				self.assertEqual(missing, [])


@unittest.skipUnless(QUEST_HERE, "needs Quest Automations")
class TestQuestAutomations(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		# Quest's worker commits as it goes: held here, or the flow, its publisher and the carts stay on the site.
		self.enterContext(patch.object(frappe.db, "commit"))
		from quest_automations.store import TRIGGER_CACHE, Store

		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(frappe.cache.delete_value, TRIGGER_CACHE)
		self.addCleanup(setattr, frappe.flags, "mute_emails", frappe.flags.mute_emails)
		frappe.flags.mute_emails = True
		frappe.local.commera_quest_actions = None
		add_commera_roles()
		self.owner = self.make_user("zz-quest-owner@example.com", [COMMERA_ADMIN, "Automations"])
		self.seller_only = self.make_user("zz-quest-seller@example.com", [COMMERA_ADMIN])
		self.order = self.make_order()
		# A site that holds a reminder already keeps it to its publisher: this shop starts without one.
		if held := quest_flows.recovery_row():
			Store().delete(held["id"], held["revision"])

	def make_user(self, email: str, roles: list[str]) -> str:
		if not frappe.db.exists("User", email):
			frappe.get_doc(
				{
					"doctype": "User",
					"email": email,
					"first_name": "ZZ Quest",
					"send_welcome_email": 0,
					"roles": [{"role": role} for role in roles],
				}
			).insert(ignore_permissions=True)
		return email

	def make_order(self):
		"""The rows the steps read, written as they are: no site's numbering, fiscal year or masters are needed."""
		key = frappe.generate_hash(length=8)
		customer = frappe.get_doc(
			{"doctype": "Customer", "customer_name": f"ZZ Quest Shopper {key}", "customer_type": "Individual"}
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
				"contact_email": SHOPPER,
				"grand_total": 250,
				"transaction_date": frappe.utils.nowdate(),
			}
		)
		order.name = f"ZZ-QUEST-{key}"
		order.db_insert()
		return order

	def event_context(self) -> dict:
		return {
			"trigger": {
				"doctype": "Commera Event",
				"reference_doctype": "Sales Order",
				"reference_name": self.order.name,
			}
		}

	def test_every_starter_template_is_a_workflow_quest_accepts(self):
		from quest_automations.core.definition import validate

		frappe.set_user(self.owner)
		for template_id, builder in quest_flows.BUILDERS.items():
			with self.subTest(template=template_id):
				trigger, steps = builder(self.owner)
				validate(quest_flows.definition(template_id, trigger, steps))
		validate(quest_flows.recovery_definition(1, "Anyone"))

	def test_an_order_event_starts_the_published_template(self):
		from quest_automations import jobs
		from quest_automations.store import Store

		frappe.set_user(self.owner)
		created = automations.create_automation_from_template("post_delivery_review")
		self.assertFalse(automations.set_automation_enabled(created["name"], 0)["enabled"])
		self.assertTrue(automations.set_automation_enabled(created["name"], 1)["enabled"])

		with patch("frappe.enqueue") as enqueue:
			fire_event("order_delivered", "Sales Order", self.order.name)
		payloads = [
			call.kwargs["payload"]
			for call in enqueue.call_args_list
			if call.args and call.args[0] == "quest_automations.jobs.receive_document"
		]
		self.assertEqual(len(payloads), 1)
		with patch.object(jobs, "wake"):
			jobs.receive_document(payloads[0])

		runs = Store().runs(created["name"])
		self.assertEqual(len(runs), 1)
		self.assertEqual(runs[0]["input"]["reference_name"], self.order.name)

		listed = automations.get_automations()["automations"]
		row = next(row for row in listed if row["name"] == created["name"])
		self.assertEqual((row["run_count"], row["custom_event"]), (1, "commera.order_delivered"))
		self.assertEqual(row["last_run_status"], "Waiting")

		with self.assertRaises(frappe.LinkExistsError):
			automations.delete_automation(created["name"])
		self.assertTrue(Store().workflow(created["name"]))

	def test_the_abandoned_checkout_email_is_switched_in_quest(self):
		from commera.api.admin import customer_emails

		frappe.set_user(self.owner)
		self.assertFalse(customer_emails.set_email_enabled("abandoned_checkout", False)["enabled"])
		self.assertTrue(customer_emails.set_email_enabled("abandoned_checkout", True)["enabled"])
		self.assertTrue(quest_flows.recovery_config()["enabled"])
		self.assertFalse(customer_emails.set_email_enabled("abandoned_checkout", False)["enabled"])
		self.assertFalse(quest_flows.recovery_config()["enabled"])

		abandoned_checkouts.save_recovery_settings(enabled=True)
		listed = {row["email"]: row for row in customer_emails.get_customer_emails()}
		self.assertTrue(listed["abandoned_checkout"]["enabled"])
		quest_flows.save_recovery(enabled=False)
		listed = {row["email"]: row for row in customer_emails.get_customer_emails()}
		self.assertFalse(listed["abandoned_checkout"]["enabled"])

		frappe.set_user(self.seller_only)
		with self.assertRaises(frappe.ValidationError):
			customer_emails.set_email_enabled("abandoned_checkout", True)

	def test_the_dashboard_gets_the_words_it_translates(self):
		known = {"Success", "Running", "Waiting", "Failed", "Skipped", "Cancelled"}
		self.assertLessEqual(set(quest_flows.RUN_STATUS.values()), known)
		changed = quest_flows.describe([{"doctype": "Customer", "event": "on_update"}])
		self.assertEqual(changed["trigger_type"], "Doc Updated")

	def test_the_store_email_step_writes_to_the_shopper_of_the_order(self):
		frappe.set_user(self.owner)
		with patch("frappe.sendmail") as sendmail:
			output = quest_nodes.execute(
				quest_nodes.STORE_EMAIL,
				{"subject": "Order {{ doc.name }}", "message": "Hello", "_label": "Send store email"},
				self.event_context(),
				"run",
				"step",
			)

		self.assertEqual(output["status"], "Sent")
		self.assertEqual(sendmail.call_args.kwargs["recipients"], [SHOPPER])
		# Quest fills its own fields; nothing is rendered a second time.
		self.assertEqual(sendmail.call_args.kwargs["subject"], "Order {{ doc.name }}")

	def test_a_small_order_sends_no_high_value_alert(self):
		frappe.set_user(self.owner)
		with patch("frappe.sendmail") as sendmail:
			output = quest_nodes.execute(
				quest_nodes.STORE_EMAIL,
				{"subject": "Big order", "minimum_total": 100000},
				self.event_context(),
				"run",
				"step",
			)

		self.assertEqual(output["status"], "Skipped")
		sendmail.assert_not_called()

	def test_the_code_step_makes_a_coupon_of_the_shop_discount(self):
		discount = shop_discounts.create(
			{
				"title": f"ZZ Quest {frappe.generate_hash(length=6)}",
				"method": "Code",
				"discount_type": "Amount Off Order",
				"value_type": "Percentage",
				"value": 10,
				"starts_on": frappe.utils.today(),
				"enabled": 1,
			}
		)
		frappe.set_user(self.owner)

		output = quest_nodes.execute(
			quest_nodes.DISCOUNT_CODE,
			{"discount": discount, "prefix": "ZZQ-"},
			self.event_context(),
			"run",
			"step",
		)

		self.assertTrue(output["code"].startswith("ZZQ-"))
		self.assertEqual(
			frappe.db.get_value("Coupon Code", {"coupon_code": output["code"]}, "pricing_rule"), discount
		)

	def test_the_checkout_settings_publish_and_pause_the_reminder(self):
		from quest_automations.store import Store

		frappe.set_user(self.owner)
		saved = abandoned_checkouts.save_recovery_settings(enabled=True, delay_hours=1, audience="Anyone")

		self.assertEqual((saved["enabled"], saved["delay_hours"], saved["audience"]), (True, 1, "Anyone"))
		workflow = Store().workflow(saved["flow_name"])
		self.assertEqual(workflow["published"]["steps"][0]["durationMinutes"], 60)

		paused = abandoned_checkouts.save_recovery_settings(enabled=False)
		self.assertEqual((paused["enabled"], paused["flow_name"]), (False, saved["flow_name"]))
		self.assertTrue(get_boot()["can_use_automations"])

	def test_an_automation_of_a_colleague_is_published_once_the_administrator_agrees(self):
		if not frappe.db.exists("Role", "Admin"):
			frappe.get_doc({"doctype": "Role", "role_name": "Admin"}).insert(ignore_permissions=True)
		administrator = self.make_user("zz-quest-admin@example.com", [COMMERA_ADMIN, "Automations", "Admin"])
		frappe.set_user(self.owner)
		name = automations.create_automation_from_template("post_delivery_review")["name"]
		abandoned_checkouts.save_recovery_settings(enabled=False)

		def asked():
			listed = automations.get_automations()["automations"]
			return [
				next(row for row in listed if row["name"] == name)["ask_before_publishing"],
				abandoned_checkouts.get_recovery_settings()["ask_before_publishing"],
			]

		self.assertEqual(asked(), [None, None])
		frappe.set_user(administrator)
		for question in asked():
			self.assertIn("ZZ Quest", question)
		with self.assertRaisesRegex(frappe.ValidationError, "ZZ Quest"):
			automations.set_automation_enabled(name, 1)
		with self.assertRaisesRegex(frappe.ValidationError, "ZZ Quest"):
			abandoned_checkouts.save_recovery_settings(enabled=True)

		self.assertTrue(automations.set_automation_enabled(name, 1, take_over=1)["enabled"])
		self.assertTrue(abandoned_checkouts.save_recovery_settings(enabled=True, take_over=1)["enabled"])
		self.assertEqual(asked(), [None, None])

	def test_the_reason_an_email_stayed_back_is_said_once(self):
		run = {
			"status": "succeeded",
			"outputs": {
				"quote": {"status": "Skipped", "detail": "Skipped: the quote is no longer open"},
				"again": {"status": "Skipped", "detail": "Skipped: the quote is no longer open"},
				"cart": {
					"status": "Suppressed",
					"detail": "Suppressed: Order already placed.",
					"suppression_reason": "Order already placed.",
				},
				"steps of other apps": {"status": 200},
				"nothing": None,
			},
		}

		with print_language("en"):
			said = quest_flows.why_kept_back(run)
		self.assertEqual(said, "The quote is no longer open · Order already placed.")
		self.assertEqual(quest_flows.status_of(run), "Skipped")
		run["outputs"]["sent"] = {"status": "Sent"}
		self.assertEqual(quest_flows.status_of(run), "Success")
		self.assertIsNone(quest_flows.why_kept_back({"outputs": {"sent": {"status": "Sent"}}}))

	def test_a_seller_without_the_quest_role_is_offered_no_automation(self):
		frappe.set_user(self.seller_only)

		self.assertFalse(get_boot()["can_use_automations"])
		self.assertFalse(abandoned_checkouts.get_recovery_settings()["enabled"])
		with self.assertRaises(frappe.PermissionError):
			automations.get_automation_templates()
