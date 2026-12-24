# //// Neoffice — added file (no upstream equivalent)
"""Subscribing to the newsletter asks for a confirmation by mail: nobody joins before the link is used."""

from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, now_datetime, set_request
from frappe.utils.data import sha256_hash
from frappe.website.serve import get_response

from commera.api.storefront import shop as storefront_shop
from commera.notifications import get_customer_email_setting, render_customer_email
from commera.sdk import neo_shop, shop

GROUP = shop.NEWSLETTER_EMAIL_GROUP
CONFIRMATION = "Commera Newsletter Confirmation"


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
		frappe.db.set_value(
			CONFIRMATION, sha256_hash(code), "expires_on", add_to_date(now_datetime(), seconds=-1)
		)

		self.assertFalse(shop.confirm_newsletter_subscription(code))
		self.assertEqual(self.members(), 0)

	def test_a_waiting_link_survives_a_cache_flush(self):
		# A restart or an eviction of the cache must not kill a link the shopper still has three days to use.
		code = self.get_code(self.ask())

		frappe.clear_cache()

		self.assertTrue(shop.confirm_newsletter_subscription(code))
		self.assertEqual(self.members(), 1)

	def test_a_failure_while_adding_the_member_keeps_the_link(self):
		code = self.get_code(self.ask())
		frappe.db.savepoint("before_confirmation")

		with patch.object(neo_shop, "add_newsletter_member", side_effect=frappe.ValidationError("boom")):
			self.assertRaises(frappe.ValidationError, shop.confirm_newsletter_subscription, code)
		# What the request does with an error.
		frappe.db.rollback(save_point="before_confirmation")

		self.assertEqual(self.members(), 0)
		self.assertTrue(shop.confirm_newsletter_subscription(code))
		self.assertEqual(self.members(), 1)

	def test_two_links_for_one_address_add_it_once_and_both_answer_confirmed(self):
		first = self.get_code(self.ask())
		second = self.get_code(self.ask())

		self.assertTrue(shop.confirm_newsletter_subscription(first))
		self.assertTrue(shop.confirm_newsletter_subscription(second))
		self.assertEqual(self.members(), 1)

	def test_an_address_is_kept_in_lower_case(self):
		send = self.ask(f"  {self.email.upper()}  ")

		self.assertEqual(send.call_args.args[1], [self.email])
		shop.confirm_newsletter_subscription(self.get_code(send))
		self.assertEqual(frappe.db.get_value("Email Group Member", self.member, "email"), self.email)

	def test_the_daily_job_deletes_the_expired_confirmations_only(self):
		from commera import jobs

		old = self.get_code(self.ask(f"old-{self.email}"))
		current = self.get_code(self.ask(f"current-{self.email}"))
		frappe.db.set_value(
			CONFIRMATION, sha256_hash(old), "expires_on", add_to_date(now_datetime(), days=-1)
		)

		jobs.delete_expired_newsletter_confirmations()

		self.assertFalse(frappe.db.exists(CONFIRMATION, sha256_hash(old)))
		self.assertTrue(frappe.db.exists(CONFIRMATION, sha256_hash(current)))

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

		self.assertEqual(sent, neo_shop.MAX_NEWSLETTER_REQUESTS_PER_HOUR)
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
		patches = frappe.get_app_path("commera", "neoffice_patches.txt")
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
		self.assertTrue(frappe.db.exists(CONFIRMATION, sha256_hash(code)))
