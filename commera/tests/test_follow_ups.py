# //// Neoffice — added file (no upstream equivalent)
"""The emails after an order: who still gets one, about which products, in which words, on Quest and on Frappe 16.
The orders are rows written as they are; the automations are made and switched on by the shop's owner."""

import time
import unittest
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.translate import print_language
from frappe.utils import add_to_date, nowdate

from commera.abandoned_checkout.recovery import (
	NEWSLETTER_EMAIL_GROUP,
	resolve_language_code,
	unsubscribe_recovery_email,
)
from commera.api.admin import automations
from commera.automation import events, follow_up_steps, follow_ups
from commera.automation.actions import AutomationParamError
from commera.automation.engine import quest_is_installed, quest_runs_the_shop
from commera.events.outbox import fire_event
from commera.platform.roles import COMMERA_ADMIN, add_commera_roles

QUEST_HERE = quest_is_installed()


def make_item() -> str:
	"""An item of whatever category the site has: no demo data is needed."""
	key = frappe.generate_hash(length=8)
	return (
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": f"ZZ-FOLLOW-ITEM-{key}",
				"item_name": f"ZZ Follow Item {key}",
				"item_group": frappe.db.get_value("Item Group", {"is_group": 0}, "name"),
				"stock_uom": "Nos",
				"is_stock_item": 0,
			}
		)
		.insert(ignore_permissions=True)
		.name
	)


class FollowUpCase(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(setattr, frappe.flags, "mute_emails", frappe.flags.mute_emails)
		frappe.flags.mute_emails = True
		self.sendmail = self.enterContext(patch("frappe.sendmail"))
		self.item = make_item()

	def make_order(self, *items, customer=None, email=None, told=1, **fields):
		key = frappe.generate_hash(length=8)
		if not customer:
			customer = f"Zoé Démo {key}"
			doc = frappe.get_doc(
				{"doctype": "Customer", "customer_name": customer, "customer_type": "Individual"}
			)
			doc.name = customer
			doc.db_insert()
		order = frappe.get_doc(
			{
				"doctype": "Sales Order",
				"docstatus": 1,
				"status": "To Deliver and Bill",
				"customer": customer,
				"customer_name": customer,
				"company": frappe.db.get_value("Company", {}, "name"),
				"order_type": "Shopping Cart",
				"contact_email": email or f"zz-follow-{key}@example.com",
				"language": "en",
				"transaction_date": nowdate(),
				follow_ups.NOTICE_FIELD: told,
				**fields,
			}
		)
		order.name = f"ZZ-FOLLOW-{key}"
		order.db_insert()
		self.add_rows(order, "Sales Order Item", items or [self.item])
		return frappe.get_doc("Sales Order", order.name)

	def add_rows(self, parent, doctype, items):
		for idx, item in enumerate(items, start=1):
			row = frappe.get_doc(
				{
					"doctype": doctype,
					"name": frappe.generate_hash(length=10),
					"parent": parent.name,
					"parenttype": parent.doctype,
					"parentfield": "items",
					"idx": idx,
					"docstatus": parent.docstatus,
					"item_code": item,
					"item_name": frappe.db.get_value("Item", item, "item_name"),
					"qty": 1,
					"amount": 100 - idx,
				}
			)
			row.db_insert()

	def make_invoice(self, order, item):
		"""What the buyer bought at the till, without an order."""
		invoice = frappe.get_doc(
			{
				"doctype": "Sales Invoice",
				"docstatus": 1,
				"customer": order.customer,
				"company": order.company,
				"posting_date": nowdate(),
			}
		)
		invoice.name = f"ZZ-FOLLOW-INV-{frappe.generate_hash(length=8)}"
		invoice.db_insert()
		self.add_rows(invoice, "Sales Invoice Item", [item])

	def later(self, *items, order, **fields):
		"""An order of the same buyer, placed after this one."""
		newer = self.make_order(*items, customer=order.customer, email=order.contact_email, **fields)
		frappe.db.set_value(
			"Sales Order",
			newer.name,
			"creation",
			add_to_date(order.creation, minutes=5),
			update_modified=False,
		)
		return newer

	def send(self, order, step="step_1", outputs=None, **params):
		return follow_up_steps.send(
			order,
			{**follow_ups.texts()["check_in"], **params},
			{},
			automation="zz-automation",
			step=step,
			outputs=outputs or {},
		)

	def sent(self) -> list[dict]:
		return [call.kwargs for call in self.sendmail.call_args_list]

	def reason(self, **asked) -> str | None:
		order = asked.pop("order")
		return follow_ups.why_ended(frappe.get_doc("Sales Order", order.name), **asked)


class TestWhoGetsAnEmailAfterAnOrder(FollowUpCase):  # role-check: ok a background job sends these emails
	def join_newsletter(self, email, unsubscribed=0):
		if not frappe.db.exists("Email Group", NEWSLETTER_EMAIL_GROUP):
			frappe.get_doc({"doctype": "Email Group", "title": NEWSLETTER_EMAIL_GROUP}).insert(
				ignore_permissions=True
			)
		frappe.get_doc(
			{
				"doctype": "Email Group Member",
				"email_group": NEWSLETTER_EMAIL_GROUP,
				"email": email,
				"unsubscribed": unsubscribed,
			}
		).insert(ignore_permissions=True)

	def test_a_buyer_told_at_the_checkout_gets_it_once(self):
		order = self.make_order()
		name = order.items[0].item_name

		self.assertIsNone(self.reason(order=order))
		self.assertEqual(self.send(order)["status"], "Sent")
		again = self.send(order)
		other_step = self.send(order, step="step_2")

		self.assertEqual((again["status"], other_step["status"]), ("Skipped", "Sent"))
		self.assertEqual(len(self.sent()), 2)
		mail = self.sent()[0]
		self.assertEqual(mail["recipients"], [order.contact_email])
		self.assertEqual(mail["subject"], f"How is it going with {name}?")
		self.assertIn("Hello Zoé,", mail["args"]["message_html"])
		self.assertIn("abandoned-checkout-unsubscribe", mail["args"]["unsubscribe_url"])
		self.assertEqual([product["item_name"] for product in mail["args"]["products"]], [name])

	def test_an_email_that_did_not_leave_is_not_counted(self):
		order = self.make_order()
		self.sendmail.side_effect = frappe.OutgoingEmailError("no server")
		with self.assertRaises(frappe.OutgoingEmailError):
			self.send(order)

		self.sendmail.side_effect = None
		self.assertEqual(self.send(order)["status"], "Sent")

	def test_nothing_leaves_after_a_cancelled_or_returned_order(self):
		self.assertEqual(self.reason(order=self.make_order(docstatus=2, status="Cancelled")), "cancelled")
		self.assertEqual(self.reason(order=self.make_order(custom_ecommerce_status="Returned")), "returned")
		order = self.make_order()
		frappe.db.set_value("Sales Order Item", order.items[0].name, "returned_qty", 1)
		self.assertEqual(self.reason(order=order), "returned")
		self.assertEqual(follow_ups.why_ended(None), "cancelled")

	def test_an_order_nobody_confirmed_gets_no_email_yet(self):
		for waiting in ({"docstatus": 0, "status": "Draft"}, {"status": "On Hold"}):
			order = self.make_order(**waiting)
			self.assertIsNone(self.reason(order=order))
			self.assertEqual(self.send(order)["status"], "Skipped")
		self.assertEqual(self.sent(), [])

	def test_nothing_leaves_for_who_refused(self):
		refused = self.make_order()
		unsubscribe_recovery_email(refused.contact_email)
		left = self.make_order()
		self.join_newsletter(left.contact_email, unsubscribed=1)
		company_wide = self.make_order()
		frappe.get_doc(
			{"doctype": "Email Unsubscribe", "email": company_wide.contact_email, "global_unsubscribe": 1}
		).insert(ignore_permissions=True)

		for order in (refused, left, company_wide):
			self.assertEqual(self.reason(order=order), "unsubscribed")

	def test_a_buyer_who_was_not_told_gets_it_only_as_a_subscriber(self):
		order = self.make_order(told=0)
		self.assertEqual(self.reason(order=order), "not_told")

		self.join_newsletter(order.contact_email)
		self.assertIsNone(self.reason(order=order))

	def test_the_run_of_the_order_leaves_the_rest_to_the_handover(self):
		order = self.make_order()
		asked = {"order": order, "started_by": "order_placed", "starts_at_handover": True}
		self.assertIsNone(self.reason(**asked))

		fire_event("order_delivered", "Sales Order", order.name)

		self.assertEqual(self.reason(**asked), "handed_over")
		self.assertIsNone(self.reason(**{**asked, "started_by": "order_delivered"}))
		self.assertIsNone(self.reason(**{**asked, "starts_at_handover": False}))


class TestWhatTheEmailIsAbout(FollowUpCase):  # role-check: ok a background job sends these emails
	def make_category(self, parent) -> str:
		name = f"ZZ Follow {frappe.generate_hash(length=6)}"
		frappe.get_doc(
			{"doctype": "Item Group", "item_group_name": name, "parent_item_group": parent, "is_group": 1}
		).insert(ignore_permissions=True)
		return name

	def test_no_choice_is_every_order(self):
		self.assertEqual(follow_ups.choose(self.make_order()), {"in_scope": 1, "items": [self.item]})

	def test_a_product_is_chosen_by_its_name_or_its_code(self):
		other = make_item()
		order = self.make_order(self.item, other)
		name = frappe.db.get_value("Item", other, "item_name")

		self.assertEqual(follow_ups.choose(order, products=[name])["items"], [other])
		self.assertEqual(follow_ups.choose(order, products=[self.item])["items"], [self.item])
		self.assertEqual(follow_ups.choose(self.make_order(), products=[other]), {"in_scope": 0, "items": []})
		# A product deleted since is not "every order".
		self.assertEqual(follow_ups.choose(order, products=["ZZ no such product"])["in_scope"], 0)
		with self.assertRaises(frappe.ValidationError):
			follow_ups.find_products(["ZZ no such product"])

	def test_a_product_stands_for_its_sizes(self):
		model = make_item()
		frappe.db.set_value("Item", self.item, "variant_of", model)
		frappe.clear_document_cache("Item", self.item)

		self.assertEqual(follow_ups.choose(self.make_order(), products=[model])["items"], [self.item])

	def test_a_category_holds_the_products_of_its_own_categories(self):
		root = frappe.db.get_value("Item Group", {"parent_item_group": ["is", "not set"]}, "name")
		parent = self.make_category(root)
		child = self.make_category(parent)
		elsewhere = self.make_category(root)
		frappe.db.set_value("Item", self.item, "item_group", child)
		frappe.clear_document_cache("Item", self.item)
		order = self.make_order(self.item, make_item())

		self.assertEqual(follow_ups.choose(order, categories=[parent])["items"], [self.item])
		self.assertEqual(follow_ups.choose(order, categories=[elsewhere])["in_scope"], 0)

	def test_the_email_names_only_the_products_chosen_and_kept(self):
		sent_back = make_item()
		order = self.make_order(sent_back, self.item, make_item())
		frappe.db.set_value("Sales Order Item", order.items[0].name, "returned_qty", 1)
		order.reload()
		outputs = {"step_0": {"in_scope": 1, "items": [sent_back, self.item]}}

		self.send(order, outputs=outputs)

		products = self.sent()[0]["args"]["products"]
		self.assertEqual(
			[product["item_name"] for product in products],
			[frappe.db.get_value("Item", self.item, "item_name")],
		)

	def test_the_restock_email_stops_for_what_was_bought_again(self):
		other = make_item()
		order = self.make_order(self.item, other)
		on_sale = [{"item_code": code} for code in (self.item, other)]
		sellable = self.enterContext(
			patch.object(follow_ups, "get_sellable_recovery_lines", return_value=on_sale)
		)
		self.assertEqual(follow_ups.items_to_buy_again(order, [self.item, other]), ([self.item, other], None))

		self.later(self.item, order=order)
		self.assertEqual(follow_ups.items_to_buy_again(order, [self.item, other]), ([other], None))

		self.make_invoice(order, other)
		frappe.db.set_value(
			"Sales Invoice", {"customer": order.customer}, "creation", add_to_date(order.creation, minutes=5)
		)
		self.assertEqual(follow_ups.items_to_buy_again(order, [self.item, other]), ([], "bought_again"))

		sellable.return_value = []
		self.assertEqual(follow_ups.items_to_buy_again(self.make_order(), [self.item]), ([], "not_for_sale"))

	def test_an_order_since_stops_only_the_emails_that_ask_for_it(self):
		order = self.make_order()
		cancelled = self.later(make_item(), order=order, docstatus=2)
		self.assertEqual(self.send(order, step="a", unless_ordered_since=1)["status"], "Sent")

		self.later(make_item(), order=order)

		self.assertTrue(cancelled)
		self.assertEqual(self.send(order, step="b", unless_ordered_since=1)["status"], "Skipped")
		self.assertEqual(self.send(order, step="b")["status"], "Sent")


class TestTheWordsOfTheEmail(FollowUpCase):  # role-check: ok a background job sends these emails
	def test_a_starter_text_leaves_in_the_language_of_the_order(self):
		with print_language("de"):
			german = follow_ups.texts()["check_in"]
		order = self.make_order(language="de")
		page = {self.item: {"handle": "zz-soap", "title": order.items[0].item_name}}

		with patch.object(follow_ups.LineProducts, "get_cart_products", return_value=page):
			self.send(order, heading="Written by the merchant for {customer}")

		mail = self.sent()[0]
		name = order.items[0].item_name
		self.assertEqual(mail["subject"], german["subject"].replace("{product}", name))
		self.assertEqual(mail["args"]["button_label"], german["button_label"])
		self.assertEqual(mail["args"]["heading"], "Written by the merchant for Zoé")
		self.assertIn(f"/{resolve_language_code('de')}/", mail["args"]["unsubscribe_url"])

	def test_the_foot_of_the_email_is_in_the_language_of_the_order_too(self):
		spoken = []  # the frame, with the link to unsubscribe, is written when Frappe takes the email
		self.sendmail.side_effect = lambda **mail: spoken.append(frappe.local.lang)
		with print_language("en"):
			self.send(self.make_order(language="de"))
		self.assertEqual(spoken, ["de"])

	def test_a_name_is_never_run_nor_read_as_html(self):
		frappe.db.set_value("Item", self.item, "item_name", "{{ 7 * 7 }} <b>{order}</b>")
		order = self.make_order()

		self.send(order, message="About {product}")

		mail = self.sent()[0]
		self.assertEqual(mail["subject"], "How is it going with {{ 7 * 7 }} <b>{order}</b>?")
		self.assertIn("{{ 7 * 7 }} &lt;b&gt;{order}&lt;/b&gt;", mail["args"]["message_html"])
		body = frappe.render_template("templates/emails/commera_automation_email.html", mail["args"])
		self.assertIn("{{ 7 * 7 }} &lt;b&gt;", body)
		self.assertNotIn("<b>{order}", body)

	def test_a_product_leads_to_its_page_in_the_shop(self):
		published = {
			self.item: {
				"handle": "zz-soap",
				"title": "Savon",
				"variant_title": "100 g",
				"image": "/files/zz.png",
			}
		}
		order = self.make_order(language="fr")
		with patch.object(follow_ups.LineProducts, "get_cart_products", return_value=published):
			self.send(order)

		args = self.sent()[0]["args"]
		self.assertTrue(args["button_url"].endswith(f"/{resolve_language_code('fr')}/products/zz-soap"))
		self.assertEqual(args["products"][0]["url"], args["button_url"])
		self.assertTrue(args["products"][0]["image"].startswith("http"))
		body = frappe.render_template("templates/emails/commera_automation_email.html", args)
		self.assertIn("zz-soap", body)
		self.assertIn("100 g", body)

	def test_a_product_that_left_the_shop_leads_to_the_shop(self):
		order = self.make_order(language="fr")

		self.send(order)

		args = self.sent()[0]["args"]
		self.assertTrue(args["button_url"].endswith(f"/{resolve_language_code('fr')}/products"))
		self.assertIsNone(args["products"][0]["url"])
		with print_language("fr"):
			self.assertEqual(args["button_label"], follow_ups.texts()["go_with"]["button_label"])

	def test_a_word_nothing_fills_in_is_refused_when_the_step_is_written(self):
		step = follow_up_steps.SendFollowUpEmail()
		for field, text in (
			("subject", "{produit} pour vous"),
			("heading", "Bonjour {Customer}"),
			("message", "<p>Commande { order }</p>"),
			("button_label", "Voir {product_name}"),
		):
			with self.subTest(field=field), self.assertRaises(AutomationParamError) as refused:
				step.validate({"subject": "Merci", field: text}, "Sales Order")
			self.assertEqual(refused.exception.fieldname, field)
			self.assertIn("{product}, {order}", str(refused.exception))

		for email in follow_ups.texts().values():
			step.validate(email, "Sales Order")
		step.validate({"subject": "{product} {{ trigger.name }} {% if doc %}a{% endif %}"}, "Sales Order")

	def test_no_starter_text_says_how_many_days_went_by(self):
		for email, fields in follow_ups.texts().items():
			for field, text in fields.items():
				self.assertNotRegex(text, r"\d", f"{email} {field}")


class AutomationCase(FollowUpCase):
	"""An automation made by the shop's owner from a starter template."""

	def setUp(self):
		super().setUp()
		add_commera_roles()
		self.owner = f"zz-follow-owner-{frappe.generate_hash(length=6)}@example.com"
		roles = [COMMERA_ADMIN, *(["Automations"] if QUEST_HERE else [])]
		frappe.get_doc(
			{
				"doctype": "User",
				"email": self.owner,
				"first_name": "ZZ Follow",
				"send_welcome_email": 0,
				"roles": [{"role": role} for role in roles],
			}
		).insert(ignore_permissions=True)

	def make_automation(self, template, enabled=1) -> str:
		frappe.set_user(self.owner)
		name = automations.create_automation_from_template(template)["name"]
		if enabled:
			automations.set_automation_enabled(name, 1)
		frappe.set_user("Administrator")
		return name

	def subjects(self) -> list[str]:
		return [mail["subject"] for mail in self.sent()]

	def expected(self, order, *emails) -> list[str]:
		texts = follow_ups.texts()
		return [texts[email]["subject"].replace("{product}", order.items[0].item_name) for email in emails]


@unittest.skipUnless(QUEST_HERE, "needs Quest Automations")
class TestFollowUpsOnQuest(AutomationCase):
	def setUp(self):
		super().setUp()
		# Quest's worker commits as it goes: held here, or the automations stay on the site.
		self.enterContext(patch.object(frappe.db, "commit"))
		from quest_automations.store import TRIGGER_CACHE

		self.addCleanup(frappe.cache.delete_value, TRIGGER_CACHE)
		frappe.local.commera_quest_actions = None

	def happens(self, event, order) -> None:
		"""The shop's event reaches Quest, whose worker takes each run it starts to its first wait."""
		from quest_automations import jobs

		with patch("frappe.enqueue") as enqueue:
			fire_event(event, "Sales Order", order.name)
		with patch.object(jobs, "wake"):
			for call in enqueue.call_args_list:
				if call.args and call.args[0] == "quest_automations.jobs.receive_document":
					jobs.receive_document(call.kwargs["payload"])

	def runs(self, automation, order) -> dict:
		"""{the event that started it: its run}"""
		from quest_automations.store import Store

		return {
			run["input"]["commerce_event"]: run
			for run in Store().runs(automation)
			if run["input"].get("reference_name") == order.name
		}

	def go_on(self, run):
		"""The run's wait is over: the worker takes it to its next wait, or to its end."""
		from quest_automations.core.graph import process
		from quest_automations.store import Store, load, put

		run = load(run["id"], True)
		run.update(status="running", due=time.time())
		put(run["id"], "Run", run, run["workflow_id"])
		frappe.set_user(self.owner)
		process(run, Store())
		frappe.set_user("Administrator")
		return Store().run(run["id"])

	def test_a_template_is_born_switched_off_and_sends_nothing(self):
		automation = self.make_automation("follow_up_7_14_21", enabled=0)
		order = self.make_order()

		self.happens("order_placed", order)

		self.assertEqual(self.runs(automation, order), {})
		row = next(row for row in self.listed() if row["name"] == automation)
		self.assertFalse(row["enabled"])
		self.assertEqual(row["custom_event"], events.FOLLOW_UP_EVENT)

	def listed(self):
		frappe.set_user(self.owner)
		rows = automations.get_automations()["automations"]
		frappe.set_user("Administrator")
		return rows

	def test_three_emails_leave_one_after_each_wait(self):
		automation = self.make_automation("follow_up_7_14_21")
		order = self.make_order()
		self.happens("order_placed", order)

		run = self.go_on(self.runs(automation, order)["order_placed"])
		self.assertEqual((run["status"], self.subjects()), ("waiting", []))
		for emails in (["check_in"], ["check_in", "review"], ["check_in", "review", "go_with"]):
			run = self.go_on(run)
			self.assertEqual(self.subjects(), self.expected(order, *emails))
		self.assertEqual(run["status"], "succeeded")

	def test_the_trace_of_an_email_does_not_wake_the_engine(self):
		automation = self.make_automation("follow_up_7_14_21")
		order = self.make_order()
		self.happens("order_placed", order)
		run = self.go_on(self.runs(automation, order)["order_placed"])

		with patch("frappe.enqueue") as enqueue:
			self.go_on(run)

		self.assertEqual(self.subjects(), self.expected(order, "check_in"))
		queued = [call.args[0] for call in enqueue.call_args_list if call.args]
		self.assertNotIn("quest_automations.jobs.receive_document", queued)

	def test_the_days_start_again_at_the_handover_and_no_email_leaves_twice(self):
		automation = self.make_automation("follow_up_7_14_21")
		order = self.make_order()
		self.happens("order_placed", order)
		placed = self.go_on(self.go_on(self.runs(automation, order)["order_placed"]))
		self.assertEqual(self.subjects(), self.expected(order, "check_in"))

		self.happens("order_delivered", order)
		placed = self.go_on(placed)
		self.assertEqual(placed["status"], "canceled")
		self.assertEqual(placed["error"], follow_ups.in_english("handed_over"))

		delivered = self.go_on(self.go_on(self.runs(automation, order)["order_delivered"]))
		self.assertEqual(self.subjects(), self.expected(order, "check_in"))
		self.go_on(delivered)
		self.assertEqual(self.subjects(), self.expected(order, "check_in", "review"))

	def test_a_cancelled_order_and_a_buyer_who_refuses_end_the_run(self):
		automation = self.make_automation("follow_up_30_60_90")
		cancelled, refused = self.make_order(), self.make_order()
		for order in (cancelled, refused):
			self.happens("order_placed", order)
			self.go_on(self.runs(automation, order)["order_placed"])
		frappe.db.set_value("Sales Order", cancelled.name, {"docstatus": 2, "status": "Cancelled"})
		unsubscribe_recovery_email(refused.contact_email)

		for order, reason in ((cancelled, "cancelled"), (refused, "unsubscribed")):
			run = self.go_on(self.runs(automation, order)["order_placed"])
			self.assertEqual((run["status"], run["error"]), ("canceled", follow_ups.in_english(reason)))
		self.assertEqual(self.sent(), [])

		frappe.set_user(self.owner)
		with print_language("fr"):
			said = {row["error_summary"] for row in automations.get_automation_runs(automation)["runs"]}
			self.assertIn(follow_ups.reasons()["unsubscribed"], said)

	def test_the_history_says_that_a_second_request_for_a_review_stayed_back(self):
		order = self.make_order()
		first, second = (self.make_automation("post_delivery_review") for _automation in range(2))
		self.happens("order_delivered", order)
		for automation in (first, second):
			run = self.go_on(self.go_on(self.runs(automation, order)["order_delivered"]))
			self.assertEqual(run["status"], "succeeded")
		self.assertEqual(len(self.sent()), 1)

		frappe.set_user(self.owner)
		with print_language("fr"):
			said = [
				(run["status"], run["error_summary"])
				for automation in (first, second)
				for run in automations.get_automation_runs(automation)["runs"]
			]
			self.assertEqual(said, [("Success", None), ("Skipped", follow_ups.reasons()["review_asked"])])
		listed = {row["name"]: row["last_run_status"] for row in self.listed()}
		self.assertEqual([listed[first], listed[second]], ["Success", "Skipped"])

	def test_switching_it_off_stops_the_runs_that_wait(self):
		automation = self.make_automation("restock_reminder")
		order = self.make_order()
		self.happens("order_placed", order)
		run = self.go_on(self.runs(automation, order)["order_placed"])

		self.assertTrue(follow_ups.are_on())
		frappe.set_user(self.owner)
		automations.set_automation_enabled(automation, 0)
		frappe.set_user("Administrator")
		run = self.go_on(run)

		self.assertEqual((run["status"], run["error"]), ("canceled", follow_ups.in_english("off")))
		self.assertEqual(self.sent(), [])

	def test_only_the_products_chosen_start_the_wait(self):
		from quest_automations.store import Store

		automation = self.make_automation("restock_reminder", enabled=0)
		other = make_item()
		frappe.set_user(self.owner)
		workflow = Store().workflow(automation)
		draft = workflow["draft"]
		draft["steps"][0]["configJson"] = frappe.as_json({"products": [other], "categories": []})
		workflow = Store().save(draft, automation, workflow["revision"])
		automations.set_automation_enabled(automation, 1)
		frappe.set_user("Administrator")
		concerned, not_concerned = self.make_order(self.item, other), self.make_order()
		for order in (concerned, not_concerned):
			self.happens("order_placed", order)

		self.assertEqual(self.go_on(self.runs(automation, concerned)["order_placed"])["status"], "waiting")
		run = self.go_on(self.runs(automation, not_concerned)["order_placed"])
		self.assertEqual((run["status"], run["error"]), ("canceled", follow_ups.in_english("out_of_scope")))

	def test_the_choice_also_stops_the_other_steps_of_an_automation(self):
		from commera.automation import quest_nodes

		steps = [
			{"id": "choose", "operation": quest_nodes.CHOOSE_ORDERS},
			{"id": "code", "operation": "other"},
		]
		for in_scope, reason in ((0, follow_ups.in_english("out_of_scope")), (1, None)):
			run = {"definition": {"steps": steps}, "outputs": {"choose": {"in_scope": in_scope}}, "input": {}}
			self.assertEqual(quest_nodes.stop_reason(run), reason)

	def test_a_wait_after_another_says_that_its_days_are_added(self):
		from commera.automation import quest_flows

		for template in ("follow_up_7_14_21", "follow_up_30_60_90"):
			_triggers, steps = quest_flows.BUILDERS[template](self.owner)
			waits = [step["label"] for step in steps if step["kind"] == "wait"]
			with self.subTest(template=template):
				self.assertEqual(waits, ["Wait", "Wait again", "Wait again"])

	def test_a_product_nobody_has_is_refused_when_the_step_is_written(self):
		from commera.automation import quest_nodes

		with self.assertRaises(ValueError):
			quest_nodes.validate(quest_nodes.CHOOSE_ORDERS, {"products": ["ZZ no such product"]})
		quest_nodes.validate(quest_nodes.CHOOSE_ORDERS, {"products": [self.item], "categories": []})


@unittest.skipIf(quest_runs_the_shop(), "needs a Frappe 16 whose own automation engine runs the shop")
class TestFollowUpsOnFrappe16(AutomationCase):
	def happens(self, event, order, automation) -> str | None:
		fire_event(event, "Sales Order", order.name)
		return frappe.db.get_value(
			"Automation Trigger Queue",
			{"automation": automation, "ref_name": order.name, "status": "Pending"},
			"name",
			order_by="creation desc",
		)

	def go_on(self, queue_name) -> str | None:
		"""Runs what is queued, to the next wait or to the end; returns what resumes it."""
		from frappe.automation_engine import runner

		before = set(frappe.get_all("Automation Trigger Queue", pluck="name"))
		runner.execute_automation(queue_name)
		new = set(frappe.get_all("Automation Trigger Queue", pluck="name")) - before
		self.assertLessEqual(len(new), 1)
		resumed = next(iter(new), None)
		return resumed

	def test_a_template_is_born_switched_off_and_sends_nothing(self):
		automation = self.make_automation("follow_up_7_14_21", enabled=0)

		self.assertIsNone(self.happens("order_placed", self.make_order(), automation))
		self.assertFalse(follow_ups.are_on())

	def test_three_emails_leave_one_after_each_wait(self):
		automation = self.make_automation("follow_up_7_14_21")
		order = self.make_order()

		queued = self.go_on(self.happens("order_placed", order, automation))
		self.assertEqual(self.sent(), [])
		for emails in (["check_in"], ["check_in", "review"], ["check_in", "review", "go_with"]):
			queued = self.go_on(queued)
			self.assertEqual(self.subjects(), self.expected(order, *emails))
		self.assertIsNone(queued)

	def test_the_days_start_again_at_the_handover_and_no_email_leaves_twice(self):
		automation = self.make_automation("follow_up_7_14_21")
		order = self.make_order()
		placed = self.go_on(self.go_on(self.happens("order_placed", order, automation)))
		self.assertEqual(self.subjects(), self.expected(order, "check_in"))

		delivered = self.happens("order_delivered", order, automation)
		self.assertNotEqual(delivered, placed)
		self.go_on(self.go_on(placed))
		delivered = self.go_on(self.go_on(delivered))
		self.assertEqual(self.subjects(), self.expected(order, "check_in"))
		self.go_on(delivered)
		self.assertEqual(self.subjects(), self.expected(order, "check_in", "review"))

	def test_nothing_leaves_after_a_refusal_a_cancellation_or_a_switch_off(self):
		automation = self.make_automation("follow_up_30_60_90")
		refused, cancelled, kept = self.make_order(), self.make_order(), self.make_order()
		waiting = {
			order.name: self.go_on(self.happens("order_placed", order, automation))
			for order in (refused, cancelled, kept)
		}
		unsubscribe_recovery_email(refused.contact_email)
		frappe.db.set_value("Sales Order", cancelled.name, {"docstatus": 2, "status": "Cancelled"})
		self.go_on(waiting[refused.name])
		self.go_on(waiting[cancelled.name])
		self.assertEqual(self.sent(), [])

		self.assertTrue(follow_ups.are_on())
		frappe.set_user(self.owner)
		automations.set_automation_enabled(automation, 0)
		frappe.set_user("Administrator")
		self.go_on(waiting[kept.name])
		self.assertEqual(self.sent(), [])

	def test_only_the_product_chosen_gets_the_email(self):
		automation = self.make_automation("follow_up_30_60_90", enabled=0)
		other = make_item()
		flow = frappe.get_doc("Automation Flow", automation)
		flow.actions[0].params = frappe.as_json({"product": other})
		flow.save(ignore_permissions=True)
		frappe.set_user(self.owner)
		automations.set_automation_enabled(automation, 1)
		frappe.set_user("Administrator")

		for order in (self.make_order(), self.make_order(self.item, other)):
			self.go_on(self.go_on(self.happens("order_placed", order, automation)))

		name = frappe.db.get_value("Item", other, "item_name")
		self.assertEqual(self.subjects(), [f"Still happy with {name}?"])


class TestTheCheckoutTellsTheBuyer(FollowUpCase):
	def test_the_notice_is_kept_from_the_cart_to_the_order(self):
		for doctype in ("Quotation", "Sales Order"):
			field = frappe.get_meta(doctype).get_field(follow_ups.NOTICE_FIELD)
			self.assertEqual((field.fieldtype, field.no_copy, field.hidden), ("Check", 0, 1))

	def test_the_event_a_flow_waits_for_says_which_moment_it_is(self):
		self.assertIn(events.FOLLOW_UP_EVENT, events.AUTOMATION_EVENTS)
		self.assertIn("commerce_event", events.SCALAR_EVENT_PAYLOAD_KEYS)
