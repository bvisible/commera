# //// Neoffice — added file (no upstream equivalent): what neo_sign_in.py answers to whoever asks for a sign-in code
"""A buyer had ordered without an account and asked for a code: the page said it had left, and nothing was ever sent."""

from contextlib import suppress
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.api.signup import send_checkout_otp, send_login_otp, verify_checkout_otp, verify_login_otp
from commera.api.storefront import account, auth
from commera.b2b import visitor_request
from commera.core import create_party, get_otp_attempts_key, get_otp_key, get_party
from commera.neo_core import MAX_OTP_SENDS_PER_HOUR, get_otp_sends_key
from commera.shopper_auth import CHECKOUT, LOGIN, SIGNUP, enqueue_shopper_otp, verify_otp
from commera.tests.shop_support import use_shop
from commera.tests.test_admin_orders import make_test_sales_order
from commera.tests.test_partner_account_pages import render_page

DOORS = (send_login_otp, auth.send_login_code)
NO_CODE = "commera_no_code"


class TestACodeAskedIsAlwaysAnswered(IntegrationTestCase):
	def setUp(self):
		self.local_part = f"zz-code-{frappe.generate_hash(length=8)}"
		self.email = f"{self.local_part}@example.com"
		for key in (
			*(get_otp_key(self.email, purpose) for purpose in (LOGIN, CHECKOUT)),
			get_otp_sends_key(self.email),
		):
			self.addCleanup(frappe.cache.delete_value, key)
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.clear_document_cache, "Website Settings", "Website Settings")
		self.addCleanup(frappe.set_user, "Administrator")
		self.sendmail = self.replace(frappe, "sendmail")
		login_manager = MagicMock()
		login_manager.login_as.side_effect = frappe.set_user
		self.replace(frappe.local, "login_manager", login_manager, create=True)
		self.replace(visitor_request, "can_request_account", return_value=True)
		self.set_disable_signup(0)
		use_shop(self, b2b_only=0, is_default=1)
		frappe.set_user("Guest")

	def replace(self, target, name: str, *new, **options):
		guard = patch.object(target, name, *new, **options)
		self.addCleanup(guard.stop)
		return guard.start()

	def ask(self, door) -> dict:
		"""What the e-mail of this request is made of: its template and its arguments."""
		self.sendmail.reset_mock()
		with patch("frappe.enqueue") as enqueue:
			self.assertIsNone(door(self.email))
		enqueue.assert_called_once()
		(job,) = enqueue.call_args.args
		options = {key: value for key, value in enqueue.call_args.kwargs.items() if key != "queue"}
		job(**options)
		self.sendmail.assert_called_once()
		sent = self.sendmail.call_args.kwargs
		self.assertEqual(sent["recipients"], [self.email])
		return sent

	def get_code(self, purpose=LOGIN):
		"""A code that can be typed: the one awaited where none was sent is not made of digits."""
		code = frappe.cache.get_value(get_otp_key(self.email, purpose))
		return code if str(code).isdigit() else None

	def read(self, sent: dict) -> str:
		"""The e-mail as it is drawn."""
		self.assertEqual(sent["template"], NO_CODE)
		return frappe.render_template(f"commera/templates/emails/{NO_CODE}.html", sent["args"])

	def create_user(self, *roles, enabled=1) -> str:
		frappe.set_user("Administrator")
		user = frappe.get_doc(
			{
				"doctype": "User",
				"email": self.email,
				"first_name": "Zz",
				"enabled": enabled,
				"send_welcome_email": 0,
				"roles": [{"role": role} for role in roles],
			}
		).insert(ignore_permissions=True)
		frappe.set_user("Guest")
		return user.name

	def set_disable_signup(self, value: int):
		frappe.db.set_single_value("Website Settings", "disable_signup", value)
		frappe.clear_document_cache("Website Settings", "Website Settings")

	def place_an_order_without_account(self) -> tuple[str, str]:
		"""An order of a guest's cart, as the checkout leaves it: its customer, their contact, nobody's account."""
		frappe.set_user("Administrator")
		customer, _contact = create_party(self.email, "Asha Rao", first_name="Asha", last_name="Rao")
		order = make_test_sales_order()
		order.db_set({"owner": "Administrator", "contact_email": self.email, "customer": customer.name})
		cart = frappe.get_doc(
			{
				"doctype": "Quotation",
				"quotation_to": "Customer",
				"party_name": customer.name,
				"company": order.company,
				"currency": order.currency,
				"conversion_rate": 1,
				"order_type": "Shopping Cart",
				"custom_guest_cart_key": frappe.generate_hash(length=64),
				"items": [{"item_code": order.items[0].item_code, "qty": 1, "rate": 10}],
			}
		).insert(ignore_permissions=True)
		frappe.db.set_value("Sales Order Item", order.items[0].name, "prevdoc_docname", cart.name)
		frappe.set_user("Guest")
		return order.name, customer.name

	def test_an_address_without_account_gets_a_code_that_opens_one(self):
		for door, sign_in in ((DOORS[0], verify_login_otp), (DOORS[1], auth.log_in)):
			with self.subTest(door=door.__module__):
				code = str(self.ask(door)["args"]["code"])

				sign_in(self.email, code)

				self.assertEqual(frappe.session.user, self.email)
				frappe.set_user("Administrator")
				self.assertEqual(frappe.db.get_value("User", self.email, "first_name"), self.local_part)
				self.assertEqual(frappe.db.get_value("User", self.email, "user_type"), "Website User")
				frappe.delete_doc("User", self.email, force=True, ignore_permissions=True)
				frappe.set_user("Guest")

	def test_the_account_shows_what_was_ordered_before_it(self):
		order, customer = self.place_an_order_without_account()

		auth.log_in(self.email, str(self.ask(auth.send_login_code)["args"]["code"]))

		self.assertEqual([row["name"] for row in account.list_orders()["orders"]], [order])
		frappe.set_user("Administrator")
		self.assertEqual(get_party(self.email).name, customer)

	def test_the_account_takes_the_name_the_buyer_gave(self):
		"""Frappe writes the name of a new user on their contact: made of the address, it would replace theirs."""
		self.place_an_order_without_account()

		auth.log_in(self.email, str(self.ask(auth.send_login_code)["args"]["code"]))

		names = frappe.db.get_value("User", self.email, ["first_name", "last_name"])
		self.assertEqual(names, ("Asha", "Rao"))

	def test_the_checkouts_account_takes_it_too(self):
		self.place_an_order_without_account()
		send_checkout_otp(self.email)

		verify_checkout_otp(self.email, str(self.sendmail.call_args.kwargs["args"]["code"]))

		names = frappe.db.get_value("User", self.email, ["first_name", "last_name"])
		self.assertEqual(names, ("Asha", "Rao"))

	def test_a_contact_that_holds_the_address_as_a_second_one_keeps_its_name(self):
		frappe.set_user("Administrator")
		contact = frappe.get_doc({"doctype": "Contact", "first_name": "Asha", "last_name": "Rao"})
		contact.add_email(f"first-{self.email}", is_primary=True)
		contact.add_email(self.email)
		contact.insert()
		frappe.set_user("Guest")

		auth.log_in(self.email, str(self.ask(auth.send_login_code)["args"]["code"]))

		names = frappe.db.get_value("Contact", contact.name, ["first_name", "last_name"])
		self.assertEqual(names, ("Asha", "Rao"))

	def play(self, *steps) -> list[str]:
		"""What a stranger reads: `(purpose, 0)` asks for a code, `(purpose, n)` types n wrong ones."""
		said = []
		for purpose, guesses in steps:
			for _guess in range(guesses):
				with self.assertRaises(frappe.ValidationError) as refused:
					verify_otp(self.email, "000000", purpose)
				said.append(str(refused.exception))
			if guesses:
				continue
			if purpose == CHECKOUT:
				try:
					send_checkout_otp(self.email)
				except frappe.RateLimitExceededError as refused:
					said.append(str(refused))
				continue
			with patch("frappe.enqueue") as enqueue:
				enqueue_shopper_otp(self.email, signup=purpose == SIGNUP, purpose=purpose)
			options = {key: value for key, value in enqueue.call_args.kwargs.items() if key != "queue"}
			with suppress(frappe.RateLimitExceededError, RuntimeError):  # in a job: nobody reads it
				enqueue.call_args.args[0](**options)
		return said

	def forget_the_codes(self):
		for purpose in (LOGIN, CHECKOUT, SIGNUP):
			frappe.cache.delete_value(get_otp_key(self.email, purpose))
			frappe.cache.delete_value(get_otp_attempts_key(self.email, purpose))
		frappe.cache.delete_value(get_otp_sends_key(self.email))

	def test_wrong_codes_and_limits_tell_nobody_who_has_an_account(self):
		"""Where no code is sent, one nobody can type is awaited all the same."""
		ways = {
			"one code": [(LOGIN, 7), (LOGIN, 0), (LOGIN, 7)],
			"another door in between": [(CHECKOUT, 0), (CHECKOUT, 3), (LOGIN, 0), (CHECKOUT, 2)],
			"a second sign-up": [(SIGNUP, 0), (SIGNUP, 3), (SIGNUP, 0), (SIGNUP, 2)],
			"a request too many": [(CHECKOUT, 0)] * 10 + [(CHECKOUT, 3), (CHECKOUT, 0), (CHECKOUT, 2)],
			"sign-ups, then the checkout": [(SIGNUP, 0)] * 10 + [(CHECKOUT, 0)],
		}
		new = {}
		for way, steps in ways.items():
			self.forget_the_codes()
			new[way] = self.play(*steps)
		self.create_user("System Manager")
		for way, steps in ways.items():
			with self.subTest(way):
				self.forget_the_codes()
				self.assertEqual(self.play(*steps), new[way])
		self.assertEqual(len(set(new["one code"])), 2)
		self.forget_the_codes()

	def test_the_tries_end_with_the_code_whoever_asked(self):
		ends = []
		for made in (False, True):
			if made:
				self.create_user("System Manager")
			self.forget_the_codes()
			self.play((LOGIN, 0))
			code = frappe.cache.make_key(get_otp_key(self.email, LOGIN))
			frappe.cache.pexpire(code, 60_000)
			self.play((LOGIN, 1))
			tries = frappe.cache.make_key(get_otp_attempts_key(self.email, LOGIN))
			ends.append(0 < frappe.cache.pttl(tries) <= 60_000)
		self.assertEqual(ends, [True, True])
		self.forget_the_codes()

	def test_the_code_nobody_was_sent_cannot_be_typed(self):
		self.create_user("System Manager")
		self.play((LOGIN, 0))

		awaited = frappe.cache.get_value(get_otp_key(self.email, LOGIN))

		self.assertGreaterEqual(len(awaited), 32)
		self.assertNotIn(awaited, str(self.sendmail.call_args))

	def test_a_contact_known_by_its_last_name_alone_keeps_it(self):
		frappe.set_user("Administrator")
		contact = frappe.get_doc({"doctype": "Contact", "last_name": "Rao"})
		contact.add_email(self.email, is_primary=True)
		contact.insert()
		frappe.set_user("Guest")

		auth.log_in(self.email, str(self.ask(auth.send_login_code)["args"]["code"]))

		self.assertEqual(frappe.db.get_value("Contact", contact.name, "last_name"), "Rao")

	def test_a_shop_for_businesses_says_where_an_account_is_asked_for(self):
		use_shop(self, b2b_only=1)
		for door in DOORS:
			with self.subTest(door=door.__module__):
				message = self.read(self.ask(door))

				self.assertIsNone(self.get_code())
				self.assertIn("/b2b/request", message)

	def test_a_site_that_opens_no_account_says_there_is_none(self):
		self.set_disable_signup(1)

		message = self.read(self.ask(auth.send_login_code))

		self.assertIsNone(self.get_code())
		self.assertNotIn("/b2b/request", message)
		self.assertIn("There is no account for this email address.", message)
		self.assertNotIn("Your account is safe.", message)

	def test_an_account_of_the_team_is_sent_to_its_password(self):
		self.create_user("System Manager")
		for door in DOORS:
			with self.subTest(door=door.__module__):
				message = self.read(self.ask(door))

				self.assertIsNone(self.get_code())
				self.assertIn('/login"', message)

	def test_a_disabled_account_is_told_to_ask_the_shop(self):
		self.create_user(enabled=0)
		for door in DOORS:
			with self.subTest(door=door.__module__):
				message = self.read(self.ask(door))

				self.assertIsNone(self.get_code())
				self.assertNotIn('/login"', message)

	def test_the_checkout_answers_them_too(self):
		for roles, enabled in ((("System Manager",), 1), ((), 0)):
			with self.subTest(enabled=enabled):
				self.create_user(*roles, enabled=enabled)
				self.sendmail.reset_mock()

				self.assertIsNone(send_checkout_otp(self.email))

				self.assertIsNone(self.get_code(CHECKOUT))
				self.read(self.sendmail.call_args.kwargs)
				frappe.set_user("Administrator")
				frappe.delete_doc("User", self.email, force=True, ignore_permissions=True)

	def test_the_checkout_sends_no_code_it_would_refuse(self):
		"""Upstream mailed one to a new address, and refused it once typed."""
		self.set_disable_signup(1)

		self.assertIsNone(send_checkout_otp(self.email))

		self.assertIsNone(self.get_code(CHECKOUT))
		self.read(self.sendmail.call_args.kwargs)

	def test_the_page_promises_a_code_where_every_address_gets_one(self):
		for closed in (0, 1):
			with self.subTest(closed=closed):
				self.set_disable_signup(closed)

				_, page = render_page("account/login", requires_auth=False)

				self.assertIn("We have sent a code to this email.", page)
				self.assertEqual("If an account exists for this email" in page, bool(closed))

	def test_the_request_tells_nobody_who_has_an_account(self):
		"""The same job for each address: what differs is said in the e-mail alone."""
		use_shop(self, b2b_only=1)
		asked = []
		for made in (False, True):
			if made:
				self.create_user("Customer")
			for door in DOORS:
				with patch("frappe.enqueue") as enqueue:
					self.assertIsNone(door(self.email))
				asked.append(enqueue.call_args)
		self.assertEqual(asked[:2], asked[2:])
		self.sendmail.assert_not_called()

	def test_an_address_is_not_written_to_without_end(self):
		self.create_user("System Manager")
		for _asked in range(MAX_OTP_SENDS_PER_HOUR):
			self.ask(auth.send_login_code)

		with self.assertRaises(frappe.RateLimitExceededError):
			self.ask(auth.send_login_code)
		self.sendmail.assert_not_called()
