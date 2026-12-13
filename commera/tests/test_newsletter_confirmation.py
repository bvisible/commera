# //// Neoffice — added file (no upstream equivalent)
"""Subscribing to the newsletter asks for a confirmation by mail: nobody joins before the link is used."""

from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import set_request
from frappe.website.serve import get_response

from commera.api.storefront import shop as storefront_shop
from commera.notifications import get_customer_email_setting, render_customer_email
from commera.sdk import shop

GROUP = shop.NEWSLETTER_EMAIL_GROUP


class TestNewsletterConfirmation(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")
		self.addCleanup(frappe.db.rollback)
		self.email = f"news-{frappe.generate_hash(length=8)}@example.com"
		self.member = {"email_group": GROUP, "email": self.email}
		# Every direct call shares one rate-limit counter for this address, and it outlives the test.
		frappe.local.request_ip = f"10.{frappe.generate_hash(length=6)}"
		self.addCleanup(frappe.cache.delete_keys, f"rl:*{frappe.local.request_ip}*")
		self.addCleanup(delattr, frappe.local, "request_ip")

	def ask(self, email: str | None = None):
		with patch("commera.notifications.send_customer_email") as send:
			shop.subscribe_to_newsletter(email or self.email)
		return send

	def get_code(self, send) -> str:
		return parse_qs(urlsplit(send.call_args.args[2]["confirm_url"]).query)["code"][0]

	def members(self) -> int:
		return frappe.db.count("Email Group Member", self.member)

	def test_asking_adds_nobody_and_sends_one_confirmation_mail(self):
		send = self.ask(f" {self.email} ")

		send.assert_called_once()
		self.assertEqual(send.call_args.args[0], "newsletter_confirmation")
		self.assertEqual(send.call_args.args[1], [self.email])
		self.assertEqual(self.members(), 0)

	def test_the_link_adds_the_address_once(self):
		code = self.get_code(self.ask())

		self.assertTrue(shop.confirm_newsletter_subscription(code))
		self.assertEqual(self.members(), 1)
		self.assertEqual(frappe.db.get_value("Email Group Member", self.member, "unsubscribed"), 0)
		self.assertFalse(shop.confirm_newsletter_subscription(code))
		self.assertEqual(self.members(), 1)

	def test_a_code_the_mail_never_carried_adds_nobody(self):
		for code in ("", "x" * 32, "../" * 8):
			with self.subTest(code=code):
				self.assertFalse(shop.confirm_newsletter_subscription(code))
		self.assertEqual(self.members(), 0)

	def test_an_expired_code_adds_nobody(self):
		code = self.get_code(self.ask())
		frappe.cache.delete_value(shop.get_newsletter_confirmation_key(code))

		self.assertFalse(shop.confirm_newsletter_subscription(code))
		self.assertEqual(self.members(), 0)

	def test_asking_again_keeps_an_unsubscribe_until_the_link_is_used(self):
		shop.confirm_newsletter_subscription(self.get_code(self.ask()))
		frappe.db.set_value("Email Group Member", self.member, "unsubscribed", 1)

		send = self.ask()

		send.assert_called_once()
		self.assertEqual(frappe.db.get_value("Email Group Member", self.member, "unsubscribed"), 1)
		self.assertTrue(shop.confirm_newsletter_subscription(self.get_code(send)))
		self.assertEqual(frappe.db.get_value("Email Group Member", self.member, "unsubscribed"), 0)
		self.assertEqual(self.members(), 1)

	def test_an_address_that_already_receives_the_newsletter_gets_no_mail(self):
		shop.confirm_newsletter_subscription(self.get_code(self.ask()))

		self.ask().assert_not_called()
		self.assertEqual(self.members(), 1)

	def test_an_address_gets_three_confirmation_mails_an_hour_without_an_error(self):
		sent = sum(self.ask().call_count for _ in range(5))

		self.assertEqual(sent, shop.MAX_NEWSLETTER_REQUESTS_PER_HOUR)
		self.assertEqual(self.ask(self.email.upper()).call_count, 0)
		self.assertEqual(self.members(), 0)

	def test_a_text_that_is_not_an_address_sends_nothing(self):
		with patch("commera.notifications.send_customer_email") as send:
			self.assertRaises(frappe.InvalidEmailAddressError, shop.subscribe_to_newsletter, "not-an-email")
		send.assert_not_called()

	def test_the_mail_carries_the_link_and_the_store_name(self):
		send = self.ask()
		args = send.call_args.args[2]

		mail = render_customer_email("newsletter_confirmation", args)

		self.assertIn(args["confirm_url"], mail["html"].replace("&amp;", "&"))
		self.assertIn(args["store_name"], mail["subject"])
		self.assertTrue(args["confirm_url"].startswith(frappe.utils.get_url()))
		self.assertIn("/storefront-newsletter?code=", args["confirm_url"])

	def test_a_site_installed_before_gets_the_mail_row_from_a_patch(self):
		from commera.patches import seed_customer_emails

		settings = frappe.get_single("Commera Settings")
		settings.customer_emails = [
			row for row in settings.customer_emails if row.email != "newsletter_confirmation"
		]
		settings.save()
		self.assertIsNone(get_customer_email_setting("newsletter_confirmation"))

		seed_customer_emails.execute()
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

		self.assertEqual(get_customer_email_setting("newsletter_confirmation").enabled, 1)
		patches = frappe.get_app_path("commera", "patches.txt")
		with open(patches) as file:
			self.assertIn("commera.patches.seed_customer_emails #newsletter-confirmation-email", file.read())

	def test_the_confirmation_mail_cannot_be_turned_off(self):
		from commera.notifications import ALWAYS_ON_EMAILS

		self.assertIn("newsletter_confirmation", ALWAYS_ON_EMAILS)

	def test_the_page_post_lands_back_on_the_page_with_the_outcome(self):
		frappe.set_user("Guest")
		code = self.get_code(self.ask())

		storefront_shop.confirm_newsletter_subscription(code)
		self.assertEqual(frappe.local.response["type"], "redirect")
		self.assertEqual(frappe.local.response["location"], "/storefront-newsletter?state=confirmed")
		self.assertEqual(self.members(), 1)

		storefront_shop.confirm_newsletter_subscription(code)
		self.assertEqual(frappe.local.response["location"], "/storefront-newsletter?state=expired")

	def test_the_page_hands_the_code_to_a_post_and_never_spends_it_on_a_get(self):
		frappe.db.set_single_value("Commera Settings", "storefront_published", 1)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		code = self.get_code(self.ask())

		frappe.set_user("Guest")
		set_request(method="GET", path="/storefront-newsletter", query_string=f"code={code}")
		frappe.local.form_dict = frappe._dict(code=code)
		response = get_response()
		body = response.get_data(as_text=True)

		self.assertEqual(response.status_code, 200)
		self.assertIn("commera.api.storefront.shop.confirm_newsletter_subscription", body)
		self.assertIn(f'value="{code}"', body)
		# A plain script: the storefront layout of a Frappe 15 site does not start Alpine on this page.
		self.assertIn('document.getElementById("newsletter-confirmation").submit()', body)
		self.assertEqual(self.members(), 0)
		self.assertTrue(frappe.cache.get_value(shop.get_newsletter_confirmation_key(code)))
