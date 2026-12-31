# //// Neoffice — added file (no upstream equivalent)
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.api.signup import (
	create_shopper_user,
	send_checkout_otp,
	verify_checkout_otp,
	verify_login_otp,
	verify_otp,
)
from commera.core import (
	get_otp_attempts_key,
	get_otp_key,
	send_otp,
)
from commera.neo_core import MAX_OTP_SENDS_PER_HOUR, get_otp_sends_key
from commera.sdk import auth
from commera.shopper_auth import CHECKOUT, LOGIN, MAX_OTP_ATTEMPTS, SIGNUP

CODE = 123456
WRONG_CODE = "000001"


class TestSignInCodeGuessBudget(IntegrationTestCase):
	"""A sign-in code survives five wrong guesses, however the address is spelled and whichever door is used."""

	def setUp(self):
		self.email = f"zz-otp-budget-{frappe.generate_hash(length=8)}@example.com"
		self.addCleanup(self.clear_codes)
		self.addCleanup(frappe.db.rollback)
		self.login_manager = self.mock_login_manager()

	def clear_codes(self):
		for purpose in (None, LOGIN, SIGNUP, CHECKOUT):
			frappe.cache.delete_value(get_otp_key(self.email, purpose))
			frappe.cache.delete_value(get_otp_attempts_key(self.email, purpose))
		frappe.cache.delete_value(get_otp_sends_key(self.email))

	def mock_login_manager(self):
		missing = not hasattr(frappe.local, "login_manager")
		previous = getattr(frappe.local, "login_manager", None)
		manager = MagicMock()
		frappe.local.login_manager = manager
		self.addCleanup(
			lambda: delattr(frappe.local, "login_manager")
			if missing
			else setattr(frappe.local, "login_manager", previous)
		)
		return manager

	def set_code(self, purpose=None):
		frappe.cache.set_value(get_otp_key(self.email, purpose), CODE, expires_in_sec=60)

	def make_user(self, role: str | None = None) -> str:
		user = frappe.new_doc("User")
		user.email = self.email
		user.first_name = "Zz"
		user.send_welcome_email = 0
		if role:
			user.append_roles(role)
		user.insert(ignore_permissions=True)
		return user.name

	def test_the_code_is_burnt_after_five_wrong_guesses(self):
		self.set_code()

		for _guess in range(MAX_OTP_ATTEMPTS):
			with self.assertRaises(frappe.ValidationError):
				verify_otp(self.email, WRONG_CODE)

		with self.assertRaises(frappe.ValidationError):
			verify_otp(self.email, str(CODE))

	def test_every_spelling_of_the_address_spends_the_same_guesses(self):
		with patch.dict(frappe.conf, {"developer_mode": 1}):
			send_checkout_otp(self.email)
		code = frappe.cache.get_value(get_otp_key(self.email, CHECKOUT))
		self.assertTrue(code)
		spellings = [
			self.email.upper(),
			f" {self.email}",
			f"{self.email} ",
			f"  {self.email}",
			self.email.title(),
		]

		for spelling in spellings:
			with self.assertRaises(frappe.ValidationError):
				verify_checkout_otp(spelling, WRONG_CODE)

		with self.assertRaises(frappe.ValidationError):
			verify_checkout_otp(self.email, str(code))
		self.login_manager.login_as.assert_not_called()

	def test_a_shopper_can_still_sign_in_with_the_right_code(self):
		user = create_shopper_user(self.email, "Zz")
		self.set_code(CHECKOUT)
		with self.assertRaises(frappe.ValidationError):
			verify_checkout_otp(self.email, WRONG_CODE)

		verify_checkout_otp(self.email, str(CODE))

		self.login_manager.login_as.assert_called_once_with(user)

	def test_a_new_code_gives_back_the_whole_budget(self):
		self.set_code()
		for _guess in range(MAX_OTP_ATTEMPTS - 1):
			with self.assertRaises(frappe.ValidationError):
				verify_otp(self.email, WRONG_CODE)

		with patch.dict(frappe.conf, {"developer_mode": 1}):
			send_otp(self.email)
		new_code = frappe.cache.get_value(get_otp_key(self.email))
		for _guess in range(MAX_OTP_ATTEMPTS - 1):
			with self.assertRaises(frappe.ValidationError):
				verify_otp(self.email, WRONG_CODE)

		verify_otp(self.email, str(new_code))

	def test_a_staff_account_never_signs_in_with_a_shopper_code(self):
		staff = self.make_user(role="Sales User")
		self.assertEqual(frappe.db.get_value("User", staff, "user_type"), "System User")

		for sign_in, purpose in ((verify_checkout_otp, CHECKOUT), (verify_login_otp, LOGIN)):
			with self.subTest(sign_in=sign_in.__name__):
				self.set_code(purpose)
				with self.assertRaises(frappe.AuthenticationError):
					sign_in(self.email, str(CODE))

		self.set_code(LOGIN)
		with self.assertRaises(frappe.AuthenticationError):
			auth.log_in(self.email, str(CODE))
		self.login_manager.login_as.assert_not_called()

	def test_a_code_opens_no_account_where_the_shop_opens_none(self):
		"""Mailed before the merchant closed the accounts, or guessed: the address proves nothing more there."""
		self.addCleanup(frappe.clear_document_cache, "Website Settings", "Website Settings")
		frappe.db.set_single_value("Website Settings", "disable_signup", 1)
		frappe.clear_document_cache("Website Settings", "Website Settings")
		for sign_in in (verify_login_otp, auth.log_in):
			with self.subTest(sign_in=sign_in.__module__):
				self.set_code(LOGIN)
				with self.assertRaisesRegex(frappe.ValidationError, "New accounts cannot be created"):
					sign_in(self.email, str(CODE))

		self.assertFalse(frappe.db.exists("User", self.email))
		self.login_manager.login_as.assert_not_called()

	def test_an_address_is_sent_a_few_codes_an_hour_whatever_the_caller(self):
		with patch.dict(frappe.conf, {"developer_mode": 1}):
			for _send in range(MAX_OTP_SENDS_PER_HOUR):
				send_otp(self.email)

			with self.assertRaises(frappe.RateLimitExceededError):
				send_otp(self.email.upper())
