# //// Neoffice — added file (no upstream equivalent)
"""The shop's form keeps no list and no proof of its own: it asks the theme, whose tests play the link of the mail."""

from unittest.mock import MagicMock, patch

import frappe
from frappe.tests import IntegrationTestCase

from commera import newsletter
from commera.abandoned_checkout.recovery import is_email_subscribed
from commera.automation.follow_ups import is_unsubscribed
from commera.emails.notifications import ALWAYS_ON_EMAILS, render_customer_email
from commera.sdk import shop


class TestNewsletterDoor(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.set_user, "Administrator")
		self.email = f"door-{frappe.generate_hash(length=8)}@example.com"

	def ask(self):
		"""What the visitor's request hands to the theme."""
		frappe.set_user("Guest")
		door = MagicMock()
		with patch.object(frappe, "get_attr", return_value=door) as get_attr:
			shop.subscribe_to_newsletter(self.email)
		get_attr.assert_called_once_with("neoffice_theme.newsletter.api.request_subscription")
		door.assert_called_once()
		return door.call_args

	def test_the_form_writes_nobody_and_names_the_list_of_the_shop(self):
		call = self.ask()

		self.assertEqual(call.args, (self.email, "Newsletter"))
		self.assertEqual((call.kwargs["source"], call.kwargs["language"]), ("shop", frappe.local.lang))
		self.assertFalse(frappe.db.exists("Email Group Member", {"email": self.email}))

	def test_the_mail_is_the_one_the_merchant_dresses_with_the_link_of_the_theme(self):
		write = self.ask().kwargs["write"]
		with patch("commera.emails.notifications.send_customer_email") as send:
			write("https://shop.example/confirm?email=a&_signature=b", 3)

		kind, recipients, context = send.call_args.args
		self.assertEqual((kind, recipients), ("newsletter_confirmation", [self.email]))
		self.assertIn(kind, ALWAYS_ON_EMAILS)
		mail = render_customer_email(kind, context)
		self.assertIn(context["confirm_url"], mail["html"].replace("&amp;", "&"))
		self.assertIn(context["store_name"], mail["subject"])

	def test_the_letter_of_another_site_is_no_yes_to_the_shop_but_leaving_it_is_a_no(self):
		"""A member of a club's letter would have received the reminder of his cart."""
		group = f"ZZ letter {frappe.generate_hash(length=6)}"
		frappe.get_doc({"doctype": "Email Group", "title": group}).insert(ignore_permissions=True)
		member = frappe.get_doc(
			{"doctype": "Email Group Member", "email_group": group, "email": self.email}
		).insert(ignore_permissions=True)

		with (
			patch.object(newsletter, "get_groups", return_value=["Newsletter", group]),
			patch("commera.automation.follow_ups.get_groups", return_value=["Newsletter", group]),
		):
			self.assertFalse(is_email_subscribed(self.email))
			self.assertFalse(is_unsubscribed(self.email))
			member.db_set("unsubscribed", 1)
			self.assertTrue(is_unsubscribed(self.email))

	def test_the_lists_are_those_of_the_chrome_of_every_site(self):
		if not frappe.db.exists("DocType", newsletter.CHROME):
			self.assertEqual(newsletter.get_groups(), ["Newsletter"])
			return
		group = f"ZZ letter {frappe.generate_hash(length=6)}"
		frappe.get_doc({"doctype": "Email Group", "title": group}).insert(ignore_permissions=True)
		frappe.db.set_single_value(newsletter.CHROME, "newsletter_email_group", group)
		self.assertLessEqual({"Newsletter", group}, set(newsletter.get_groups()))
