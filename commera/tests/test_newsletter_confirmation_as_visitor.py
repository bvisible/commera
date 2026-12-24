# //// Neoffice — added file (no upstream equivalent)
"""The newsletter confirmation played by a visitor, the only identity that really uses it (never Administrator)."""

from contextlib import contextmanager
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import frappe
from frappe.tests import IntegrationTestCase

from commera.api.storefront import shop as storefront_shop
from commera.sdk import neo_shop, shop

GROUP = shop.NEWSLETTER_EMAIL_GROUP


@contextmanager
def as_visitor():
	user = frappe.session.user
	frappe.set_user("Guest")
	try:
		yield
	finally:
		frappe.set_user(user)


class TestNewsletterConfirmationAsVisitor(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		self.email = f"visitor-{frappe.generate_hash(length=8)}@example.com"
		self.member = {"email_group": GROUP, "email": self.email}
		# Every call shares one counter per address, and the limiter of the endpoints counts per IP: both outlive a test.
		frappe.local.request_ip = f"10.{frappe.generate_hash(length=6)}"
		self.addCleanup(frappe.cache.delete_keys, f"rl:*{frappe.local.request_ip}*")
		self.addCleanup(frappe.cache.delete_keys, f"*{neo_shop.NEWSLETTER_REQUESTS_PREFIX}*{self.email}*")
		self.addCleanup(delattr, frappe.local, "request_ip")

	def ask(self, email: str | None = None):
		with as_visitor(), patch("commera.notifications.send_customer_email") as send:
			shop.subscribe_to_newsletter(email or self.email)
		return send

	def code_of(self, send) -> str:
		return parse_qs(urlsplit(send.call_args.args[2]["confirm_url"]).query)["code"][0]

	def land(self, code: str) -> str:
		with as_visitor():
			storefront_shop.confirm_newsletter_subscription(code)
		return frappe.local.response["location"].rsplit("state=", 1)[1]

	def test_a_visitor_gets_three_mails_then_the_same_silent_answer_whatever_the_spelling(self):
		spellings = [self.email, f" {self.email.upper()} ", self.email, self.email, self.email.title()]

		sent = [self.ask(email).call_count for email in spellings]

		self.assertEqual(sent, [1, 1, 1, 0, 0])
		self.assertEqual(frappe.db.count("Email Group Member", self.member), 0)

	def test_a_visitor_who_follows_the_link_is_added_once_and_the_link_then_says_expired(self):
		code = self.code_of(self.ask())

		self.assertEqual(self.land(code), "confirmed")
		self.assertEqual(self.land(code), "expired")
		self.assertEqual(frappe.db.count("Email Group Member", self.member), 1)

	def test_a_made_up_or_tampered_code_lands_on_expired_and_adds_nobody(self):
		code = self.code_of(self.ask())

		for tampered in ("", "f" * 32, code.upper(), f" {code}", f"{code} ", code[:-1], code + "0"):
			with self.subTest(code=tampered):
				self.assertEqual(self.land(tampered), "expired")

		self.assertEqual(frappe.db.count("Email Group Member", self.member), 0)
		self.assertEqual(self.land(code), "confirmed")

	def test_a_visitor_asking_again_does_not_bring_back_an_unsubscribed_address(self):
		self.land(self.code_of(self.ask()))
		frappe.db.set_value("Email Group Member", self.member, "unsubscribed", 1)

		send = self.ask()

		send.assert_called_once()
		self.assertEqual(frappe.db.get_value("Email Group Member", self.member, "unsubscribed"), 1)
		self.assertEqual(self.land(self.code_of(send)), "confirmed")
		self.assertEqual(frappe.db.get_value("Email Group Member", self.member, "unsubscribed"), 0)

	def test_a_visitor_may_post_the_confirm_method_and_only_post_it(self):
		name = storefront_shop.confirm_newsletter_subscription.__name__
		guest = [fn for fn in frappe.guest_methods if fn.__name__ == name]
		self.assertEqual(len(guest), 1)
		self.assertEqual(tuple(frappe.allowed_http_methods_for_whitelisted_func[guest[0]]), ("POST",))
