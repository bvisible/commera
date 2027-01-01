# //// Neoffice — added file (no upstream equivalent)
"""The two e-mails that lead back to a shop, the reminder of a cart and « back in stock », wait while it is closed and leave
once it is open again, each of them once. Another shop goes on writing to its own shoppers."""

from contextlib import contextmanager
from unittest.mock import patch
from urllib.parse import urlsplit

import frappe
from frappe.utils import add_to_date, get_datetime, now_datetime

from commera.abandoned_checkout import neo_closed_shop, recovery, tracker
from commera.abandoned_checkout.recovery import AUDIENCE_ANYONE
from commera.api.admin import abandoned_checkouts
from commera.api.admin import closure as admin_closure
from commera.api.admin import shops as admin_shops
from commera.automation import actions, quest_nodes
from commera.emails.notifications import seed_customer_emails
from commera.tests.guest_gate_support import CUSTOMER
from commera.tests.test_admin_shops import MERCHANT, PROFILE, TITLE, ShopScreenCase
from commera.webshop_catalog import restock

BESIDE = "ZZ Shop Beside"
CHECKOUT = tracker.ABANDONED_CHECKOUT_DOCTYPE
STATE = ("status", "recovery_email_status")


class ClosedShopMessages(ShopScreenCase):
	"""Two shops online, and what each e-mail door was given to send."""

	def setUp(self):
		super().setUp()
		self.make_shop()
		admin_shops.create_shop(BESIDE, "zz-beside.example.test")
		for name in (TITLE, BESIDE):
			frappe.db.set_value(PROFILE, name, "website_online", 1)
		if not frappe.db.exists(PROFILE, {"is_default": 1}):
			frappe.db.set_value(PROFILE, BESIDE, "is_default", 1)
		frappe.set_user("Administrator")
		seed_customer_emails()
		self.sent = []
		for patcher in (
			patch("commera.emails.back_in_stock.send_customer_email", side_effect=self.keep),
			patch("commera.emails.notifications.deliver_customer_email", side_effect=self.keep),
			patch("commera.emails.notifications.is_customer_email_enabled", return_value=True),
		):
			patcher.start()
			self.addCleanup(patcher.stop)
		self.addCleanup(setattr, frappe.flags, "mute_emails", frappe.flags.mute_emails)
		frappe.flags.mute_emails = True

	def keep(self, email, recipients, *args, **options):
		self.sent.append((email, recipients[0]))

	@contextmanager
	def by_the_merchant(self):
		frappe.set_user(MERCHANT)
		try:
			yield
		finally:
			frappe.set_user("Administrator")

	def close(self, name: str | None = TITLE, ends: str | None = None) -> None:
		with self.by_the_merchant():
			admin_closure.close_shop(name, "We are counting our stock.", ends)

	def open(self, name: str | None = TITLE) -> None:
		with self.by_the_merchant():
			admin_closure.open_shop(name)


class TestTheReminderOfACart(ClosedShopMessages):
	def leave_a_cart(self, name: str = TITLE, **values) -> str:
		"""A visitor went to the checkout of the shop `name` twenty minutes ago, and left."""
		item_code = self.size_item_codes[0]
		cart = frappe.new_doc("Commera Cart")
		cart.update({"cart_key": frappe.generate_hash(length=24), "shop": name})
		cart.append("lines", {"item_code": item_code, "qty": 1, "selected": 1})
		cart.insert(ignore_permissions=True)
		checkout = frappe.get_doc(
			{
				"doctype": CHECKOUT,
				"status": "In Progress",
				"email": f"zz-{frappe.generate_hash(length=8)}@example.com",
				"cart": cart.name,
				"cart_key": cart.cart_key,
				"recovery_email_status": "Not Sent",
				"last_activity_at": add_to_date(now_datetime(), minutes=-20),
				"lines": [{"item_code": item_code, "item_name": item_code, "qty": 1}],
				**values,
			}
		)
		checkout.flags.ignore_links = True
		checkout.insert(ignore_permissions=True, ignore_mandatory=True)
		return checkout.name

	def sweep(self, name: str) -> bool:
		return tracker.transition_checkout_to_abandoned(name)

	def remind(self, name: str) -> dict:
		"""The step of the automation, once its delay is over."""
		checkout = frappe.get_doc(CHECKOUT, name)
		return actions.SendAbandonedCheckoutEmail().execute(checkout, {"audience": AUDIENCE_ANYONE}, {})

	def get_state(self, name: str) -> tuple:
		return frappe.db.get_value(CHECKOUT, name, STATE)

	def get_sent(self, *names: str) -> list:
		return [("abandoned_checkout", frappe.db.get_value(CHECKOUT, name, "email")) for name in names]

	def test_it_waits_while_the_shop_is_closed_and_leaves_once_when_it_opens_again(self):
		name = self.leave_a_cart()
		self.assertTrue(self.sweep(name))
		self.close()

		self.assertEqual(self.remind(name)["status"], "Suppressed")
		neo_closed_shop.start_again()
		self.assertEqual((self.sent, self.get_state(name)), ([], ("Abandoned", "Not Sent")))

		self.open()
		neo_closed_shop.start_again()
		self.assertEqual(self.get_state(name), ("In Progress", "Not Sent"), "its delay starts again")
		self.assertTrue(self.sweep(name))
		self.assertEqual(self.remind(name)["status"], "Sent")
		self.assertEqual(self.sent, self.get_sent(name))

		neo_closed_shop.start_again()
		self.assertEqual(self.get_state(name), ("Abandoned", "Sent"))
		self.assertEqual(self.remind(name)["status"], "Suppressed")
		self.assertEqual(self.sent, self.get_sent(name), "it leaves once")

	def test_a_cart_left_in_another_shop_is_reminded(self):
		here, beside = self.leave_a_cart(), self.leave_a_cart(BESIDE)
		self.close()
		for name in (here, beside):
			self.sweep(name)
			self.remind(name)

		self.assertEqual(self.sent, self.get_sent(beside))

	def test_every_shop_closed_at_once_reminds_nobody(self):
		names = [self.leave_a_cart(), self.leave_a_cart(BESIDE), self.leave_a_cart("")]
		self.close(None)
		for name in names:
			self.sweep(name)
			self.remind(name)

		self.assertEqual(self.sent, [])

	def test_a_shop_open_since_its_hour_does_not_wait_for_its_record(self):
		name = self.leave_a_cart()
		hour = get_datetime(add_to_date(now_datetime(), hours=2)).replace(microsecond=0)
		self.close(ends=str(hour))
		self.sweep(name)
		self.remind(name)

		with patch("commera.closure.now_datetime", return_value=add_to_date(hour, seconds=1)):
			neo_closed_shop.start_again()

		self.assertEqual(self.get_state(name), ("In Progress", "Not Sent"))

	def test_a_cart_nobody_was_to_be_reminded_of_is_left_as_it_is(self):
		"""The reminders are off, or their delay is running: the opening of a shop starts nothing."""
		name = self.leave_a_cart()
		self.sweep(name)
		self.close()
		self.open()

		neo_closed_shop.start_again()

		self.assertEqual(self.get_state(name), ("Abandoned", "Not Sent"))

	def test_the_merchant_cannot_write_by_hand_for_a_closed_shop(self):
		name, reminded = self.leave_a_cart(), self.leave_a_cart()
		for each in (name, reminded):
			self.sweep(each)
		self.remind(reminded)
		self.close()

		for each in (name, reminded):
			with self.by_the_merchant(), self.assertRaisesRegex(frappe.ValidationError, "is closed"):
				abandoned_checkouts.send_recovery_email_now(each)
		self.assertEqual(self.sent, self.get_sent(reminded))
		self.assertEqual(
			self.get_state(reminded), ("Abandoned", "Sent"), "it was reminded, and still says so"
		)

		self.open()
		with self.by_the_merchant():
			abandoned_checkouts.send_recovery_email_now(name)
		self.assertEqual(self.sent, self.get_sent(reminded, name))

	def test_the_shop_is_known_once_the_draft_quotation_is_erased(self):
		"""jobs.delete_old_draft_quotations erases it after six hours, and a reminder may wait for a day."""
		name = self.leave_a_cart(quotation="ZZ-ERASED-QUOTATION")
		checkout = frappe.get_doc(CHECKOUT, name)
		self.assertEqual(neo_closed_shop.get_stamp(checkout), TITLE)

		with patch("commera.shop.get_origin", side_effect=lambda stamp=None: f"https://{stamp}.test"):
			url = recovery.get_recovery_url(checkout)

		self.assertEqual(urlsplit(url).netloc, f"{TITLE}.test")

	def test_an_automation_that_writes_to_the_shopper_ends_there_and_the_others_go_on(self):
		name = self.leave_a_cart()
		self.sweep(name)
		self.close()

		def why(operation: str) -> str | None:
			run = {"definition": {"steps": [{"id": "step", "operation": operation}]}, "outputs": {}}
			return quest_nodes.stop_reason({**run, "input": {"doctype": CHECKOUT, "name": name}})

		self.assertIsNone(why("alert"), "the team still learns that a cart was left")
		for operation in (quest_nodes.RECOVERY, quest_nodes.STORE_EMAIL, quest_nodes.EMAIL_TEMPLATE):
			with self.subTest(operation=operation):
				self.assertIn("is closed", why(operation) or "")
		self.open()
		self.assertIsNone(why(quest_nodes.RECOVERY))


class TestTheAlertOfAProductThatIsBack(ClosedShopMessages):
	def ask(self, user: str, name: str) -> None:
		subscription = {"doctype": restock.SUBSCRIPTION, "user": user, "item": self.size_item_codes[0]}
		frappe.get_doc({**subscription, "shop": name}).insert(ignore_permissions=True)

	def test_it_waits_while_the_shop_is_closed_and_leaves_once_when_it_opens_again(self):
		self.ask(CUSTOMER, TITLE)
		self.close()
		restock.notify_waiting_shoppers()
		self.assertEqual(self.sent, [])

		self.open()
		restock.notify_waiting_shoppers()
		restock.notify_waiting_shoppers()
		self.assertEqual(self.sent, [("back_in_stock", CUSTOMER)])

	def test_who_asked_in_another_shop_is_told(self):
		self.ask(CUSTOMER, TITLE)
		self.ask(MERCHANT, BESIDE)
		self.close()

		restock.notify_waiting_shoppers()

		self.assertEqual(self.sent, [("back_in_stock", MERCHANT)])
