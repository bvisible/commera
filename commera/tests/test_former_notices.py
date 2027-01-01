# //// Neoffice — added file (no upstream equivalent)
"""A buyer is told once that the order is received: before the takeover, after it, and once it is undone."""

from unittest.mock import MagicMock, patch

import frappe
from erpnext.selling.doctype.quotation.quotation import _make_sales_order
from frappe.utils import today

from commera.checkout.payment_request import on_payment_request_update
from commera.emails.notifications import get_customer_email_setting, seed_customer_emails
from commera.orders.access import set_order_access_key
from commera.patches import stop_the_notices_of_a_former_shop
from commera.tests import test_customer_emails
from commera.tests import test_payment_hooks as hooks
from commera.tests.full_queue import play_whole_rollbacks
from commera.tests.test_admin_customers import make_webshop_order
from commera.tests.test_left_behind import Reading
from commera.tests.test_order_event_emails import run_enqueued_jobs_now
from commera.tests.test_webshop_catalog_migration import MigrationCase
from commera.webshop_catalog import former_notices, left_behind, migration, takeover, way_back

try:
	from frappe.tests.roles import as_role
except ImportError:  # upstream's Frappe
	from contextlib import nullcontext as as_role

OF_THE_SHOP = 'doc.order_type=="Shopping Cart"'
STOPS = "Your email “{0}” stops: the shop sends its own confirmation."
GOES_ON = (
	"Your email “{0}” goes on, because it does not go to the buyers of the shop alone: they may receive two"
	" confirmations."
)


class NoticeCase(Reading, MigrationCase):
	def setUp(self):
		super().setUp()
		self.make_people()
		self.addCleanup(setattr, frappe.flags, "mute_emails", frappe.flags.mute_emails)
		frappe.flags.mute_emails = True
		# A real site has notices of its own.
		frappe.db.set_value("Notification", {"enabled": 1}, "enabled", 0)
		self.addCleanup(former_notices.clear_notification_cache)
		former_notices.clear_notification_cache()
		seed_customer_emails()
		self.answer_order_confirmation(1)
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")

	def answer_order_confirmation(self, enabled):
		frappe.db.set_value(
			"Commera Email", get_customer_email_setting("order_confirmation").name, "enabled", enabled
		)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def write_notice(self, condition=OF_THE_SHOP, recipients=None, **values) -> str:
		name = f"ZZ Notice {frappe.generate_hash(length=6)}"
		notice = {
			"doctype": "Notification",
			"name": name,
			"subject": "ZZ Thank you",
			"message": "Your order {{ doc.name }}",
			"document_type": "Sales Order",
			"event": "Submit",
			"channel": "Email",
			"enabled": 1,
			"condition": condition,
			"recipients": recipients or [{"receiver_by_document_field": "contact_email"}],
		}
		return frappe.get_doc({**notice, **values}).insert(ignore_permissions=True).name

	def is_on(self, name) -> bool:
		return bool(frappe.db.get_value("Notification", name, "enabled"))

	def said(self) -> list[str]:
		return [text for text in self.read(left_behind.get_lines()) if text.startswith("Your email")]


class TestTheBuyerIsToldOnce(NoticeCase):  # role-check: ok a payment's webhook places the order
	"""The whole of it: a former shop with its notice, its takeover, orders paid here, and the way back."""

	create_item = hooks.TestPaymentHookIdempotency.create_item
	create_customer = hooks.TestPaymentHookIdempotency.create_customer
	create_contact = hooks.TestPaymentHookIdempotency.create_contact
	create_cart_quotation = hooks.TestPaymentHookIdempotency.create_cart_quotation
	create_shopper_user = hooks.TestPaymentHookIdempotency.create_shopper_user
	create_paid_payment_request = hooks.TestPaymentHookIdempotency.create_paid_payment_request
	submitted_sales_orders = hooks.TestPaymentHookIdempotency.submitted_sales_orders
	get_queued_emails = test_customer_emails.TestCustomerEmails.get_queued_emails

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		hooks.TestPaymentHookIdempotency.setUpClass()

	@classmethod
	def tearDownClass(cls):
		hooks.TestPaymentHookIdempotency.tearDownClass()
		super().tearDownClass()

	def setUp(self):
		super().setUp()
		self.publish(self.plain, web_item_name="Oak Table")
		frappe.db.set_global(takeover.PROGRESS, None)  # the site may have been taken over for real
		self.item_code = self.create_item()
		self.customer = self.create_customer()
		self.contact_email = self.create_contact(self.customer)
		self.shopper = self.create_shopper_user(self.contact_email)
		self.notice = self.write_notice()

	def subjects(self, order) -> list[str]:
		emails = self.get_queued_emails(order)
		self.assertTrue(all(email["recipients"] == [self.contact_email] for email in emails), emails)
		return [email["subject"].replace(order, "…") for email in emails]

	def order_in_the_former_shop(self) -> list[str]:
		"""It writes an order of the type of a shop and submits it; it sends nothing of its own."""
		order = make_webshop_order(self.customer, self.item_code)
		order.db_set("contact_email", self.contact_email)
		order.submit()
		return self.subjects(order.name)

	def order_here(self) -> list[str]:
		run_enqueued_jobs_now(self)
		quotation = self.create_cart_quotation()
		quotation.db_set("language", "en")
		on_payment_request_update(self.create_paid_payment_request(quotation))
		[order] = self.submitted_sales_orders(quotation.name)
		return self.subjects(order)

	def test_before_the_takeover_after_it_and_once_it_is_undone(self):
		self.assertEqual(self.order_in_the_former_shop(), ["ZZ Thank you"])

		migration.run()
		self.assertEqual(self.order_here(), ["Order … confirmed"])

		migration.rollback()
		self.assertEqual(self.order_in_the_former_shop(), ["ZZ Thank you"])

	def test_an_order_paid_here_is_confirmed_once_whenever_its_money_comes(self):
		"""A payment begun here ends once the former shop serves again, and its notice with it. Each shop confirms the orders it
		takes: ours says more, and its link opens the page of the order."""
		on_creation = self.write_notice(event="New")
		migration.run()
		self.assertEqual(self.order_here(), ["Order … confirmed"], "before")
		stops = patch.dict(migration.UNDO, reviews=MagicMock(side_effect=ValueError))
		held = patch.object(way_back, "count_open_payments", return_value=1)
		with stops:
			self.assertRaises(ValueError, migration.rollback)
		for moment in ("the switch", "the pages gone", "the end"):
			with self.subTest(moment=moment):
				if moment == "the pages gone":
					with held:
						self.assertIn("waits_for_payments", way_back.go_back())
				if moment == "the end":
					way_back.go_back()
					self.assertEqual(takeover.get_progress(), takeover.GIVEN_BACK)
				self.assertTrue(self.is_on(self.notice) and self.is_on(on_creation))
				self.assertEqual(self.order_here(), ["Order … confirmed"])
				self.assertEqual(self.order_in_the_former_shop(), ["ZZ Thank you"])

	def test_an_order_that_began_before_the_switch_and_is_saved_after_it(self):
		"""It reads the site as it was; the list of the notices, kept for everybody, already names the former shop's."""
		migration.run()
		frappe.db.set_value("Notification", self.notice, "enabled", 1)
		former_notices.clear_notification_cache()
		frappe.new_doc("Sales Order").run_notifications("on_update")  # Frappe keeps the list from here on
		frappe.db.set_value("Notification", self.notice, "enabled", 0)

		self.assertEqual(self.order_here(), ["Order … confirmed"])

	def test_the_buyer_reads_theirs_when_ours_is_off(self):
		migration.run()
		with patch.object(way_back, "count_open_payments", return_value=1):
			migration.rollback()
		self.answer_order_confirmation(0)
		self.assertEqual(self.order_here(), ["ZZ Thank you"])

	def order_a_cart_of_the_former_shop(self, cart) -> list[str]:
		"""As it does when the provider tells it that the cart is paid."""
		play_whole_rollbacks(self)
		order = frappe.get_doc(_make_sales_order(cart.name, ignore_permissions=True))
		order.update({"delivery_date": today(), "contact_email": self.contact_email})
		order.flags.ignore_permissions = True
		with patch.object(frappe.db, "commit"):
			frappe.db.after_commit.reset()
			order.insert()
			order.submit()
			frappe.db.after_commit.run()
		return self.subjects(order.name)

	def fill_a_cart(self):
		cart = self.create_cart_quotation()
		cart.submit()
		return cart

	def test_a_cart_of_the_former_shop_paid_once_this_one_has_opened(self):
		"""It sends nothing of its own, and its notice is stopped: the buyer who had begun to pay there would read nothing."""
		on_creation = self.write_notice(event="New", subject="ZZ We have it")
		before = [self.fill_a_cart() for _cart in range(3)]
		self.assertEqual(
			sorted(self.order_a_cart_of_the_former_shop(before.pop())), ["ZZ Thank you", "ZZ We have it"]
		)

		migration.run()
		self.assertFalse(self.is_on(self.notice) or self.is_on(on_creation))
		self.assertEqual(
			sorted(self.order_a_cart_of_the_former_shop(before.pop())), ["ZZ Thank you", "ZZ We have it"]
		)
		self.assertEqual(self.order_a_cart_of_the_former_shop(self.fill_a_cart()), [], "a cart of today")

		migration.rollback()
		self.assertEqual(
			sorted(self.order_a_cart_of_the_former_shop(before.pop())), ["ZZ Thank you", "ZZ We have it"]
		)

	def test_that_cart_is_confirmed_once_though_frappes_list_still_names_the_notice(self):
		cart = self.fill_a_cart()
		migration.run()
		frappe.db.set_value("Notification", self.notice, "enabled", 1, update_modified=False)
		former_notices.clear_notification_cache()
		frappe.new_doc("Sales Order").run_notifications("on_update")  # Frappe keeps the list from here on
		frappe.db.set_value("Notification", self.notice, "enabled", 0, update_modified=False)

		self.assertEqual(self.order_a_cart_of_the_former_shop(cart), ["ZZ Thank you"])

	def test_a_notice_that_fails_then_undoes_no_order(self):
		cart = self.fill_a_cart()
		migration.run()
		errors = frappe.db.count("Error Log")
		with patch.object(former_notices, "evaluate_alert", side_effect=ValueError):
			self.assertEqual(self.order_a_cart_of_the_former_shop(cart), [])
		self.assertGreater(frappe.db.count("Error Log"), errors)
		self.assertTrue(self.submitted_sales_orders(cart.name))

	def test_an_order_paid_on_delivery_is_not_confirmed_again_by_its_submit(self):
		"""As the checkout of this shop leaves it: a draft, confirmed then."""
		self.assertEqual(self.submit_a_draft_once_undone("COD"), [])

	def test_one_of_the_former_shop_that_an_email_gave_a_key_is_confirmed(self):
		self.assertEqual(self.submit_a_draft_once_undone(""), ["ZZ Thank you"])

	def submit_a_draft_once_undone(self, payment_mode) -> list[str]:
		order = make_webshop_order(self.customer, self.item_code, payment_mode=payment_mode)
		order.db_set("contact_email", self.contact_email)
		set_order_access_key(order)
		migration.run()
		migration.rollback()

		with as_role("sales_user"):
			frappe.get_doc("Sales Order", order.name).submit()
		return self.subjects(order.name)

	def test_one_the_merchant_switched_on_again_speaks(self):
		migration.run()
		frappe.db.set_value("Notification", self.notice, "enabled", 1)
		former_notices.clear_notification_cache()
		self.assertEqual(sorted(self.order_here()), ["Order … confirmed", "ZZ Thank you"])

	def test_the_settings_alone_undone_to_be_played_again_leave_it_stopped(self):
		migration.run()
		migration.rollback(["settings"])
		self.assertFalse(self.is_on(self.notice))

		migration.run(["settings"])
		migration.rollback(migration.STEPS)
		self.assertTrue(self.is_on(self.notice))

	def test_the_former_shop_confirms_its_orders_until_this_one_opens(self):
		during = []
		read = migration.RUNNERS["codes"]

		def read_and_order(*args):
			during.append(self.order_in_the_former_shop())
			return read(*args)

		with patch.dict(migration.RUNNERS, codes=read_and_order):
			migration.run()

		self.assertEqual(during, [["ZZ Thank you"]])
		self.assertFalse(self.is_on(self.notice))

	def test_it_is_said_before_the_click_and_after(self):
		expected = STOPS.format(self.notice)
		self.assertIn(expected, self.read(self.ask_before()))
		migration.run()
		self.assertIn(expected, self.read(self.ask_home()))
		migration.rollback()
		self.assertEqual(self.said(), [])


class TestWhichNoticesStop(NoticeCase):
	def test_one_that_writes_to_the_buyers_of_the_shop_alone(self):
		for condition in (
			OF_THE_SHOP,
			"'Shopping Cart' == doc.order_type",
			'doc.get("order_type") == "Shopping Cart" and doc.grand_total > 0',
			'doc.order_type in ("Shopping Cart",)',
			'not doc.order_type != "Shopping Cart"',
		):
			with self.subTest(condition=condition):
				notice = self.write_notice(condition)
				self.assertEqual(former_notices.stop({})["stops"], [notice])
				self.assertFalse(self.is_on(notice))

	def test_one_that_serves_something_else_too_goes_on_and_is_named(self):
		buyer = {"receiver_by_document_field": "contact_email"}
		for values in (
			{"condition": ""},
			{"condition": "doc.grand_total > 100"},
			{"condition": f'{OF_THE_SHOP} or doc.customer_group == "ZZ"'},
			{"condition": 'doc.order_type in ("Shopping Cart", "Sales")'},
			{"recipients": [buyer, {"receiver_by_role": "Sales User"}]},
			{"recipients": [{**buyer, "cc": "team@example.com"}]},
			{"send_to_all_assignees": 1},
		):
			with self.subTest(values=values):
				notice = self.write_notice(**values)
				left_behind.keep({"notices": former_notices.stop({})})
				self.assertTrue(self.is_on(notice))
				self.assertEqual(self.said(), [GOES_ON.format(notice)])
				frappe.db.set_value("Notification", notice, "enabled", 0)
				self.assertEqual(self.said(), [])

	def test_one_the_buyers_of_the_shop_do_not_receive_is_neither_touched_nor_named(self):
		buyer = {"receiver_by_document_field": "contact_email"}
		for values in (
			{"recipients": [{"receiver_by_role": "Sales User"}]},
			{"condition": 'doc.order_type == "Sales"'},
			{"condition": 'doc.order_type != "Shopping Cart" and doc.grand_total > 0'},
			{"condition": "", "recipients": [{**buyer, "condition": 'doc.order_type == "Sales"'}]},
			{"event": "Cancel"},
			{"document_type": "Sales Invoice", "condition": ""},
			{"enabled": 0},
		):
			with self.subTest(values=values):
				notice = self.write_notice(**values)
				before = frappe.db.get_value("Notification", notice, ["enabled", "modified"])
				self.assertEqual(former_notices.stop({}), {"stops": [], "goes_on": []})
				self.assertEqual(frappe.db.get_value("Notification", notice, ["enabled", "modified"]), before)

	def test_the_filters_of_frappe_16(self):
		if not frappe.get_meta("Notification").has_field("condition_type"):
			self.skipTest("Frappe 15 has the condition alone")
		of_the_shop = ["Sales Order", "order_type", "=", "Shopping Cart"]
		for filters, expected in (
			([of_the_shop], "stops"),
			([of_the_shop, ["Sales Order", "grand_total", ">", 0]], "stops"),
			([["Sales Order", "grand_total", ">", 0]], "goes_on"),
			([["Sales Order", "order_type", "=", "Sales"]], None),
		):
			with self.subTest(filters=filters):
				notice = self.write_notice(None, condition_type="Filters", filters=frappe.as_json(filters))
				self.assertEqual(former_notices.weigh(frappe.get_doc("Notification", notice)), expected)

	def test_nothing_stops_while_the_shops_own_confirmation_is_off(self):
		notice = self.write_notice()
		self.answer_order_confirmation(0)

		self.assertEqual(former_notices.stop({}), {"stops": [], "goes_on": []})
		self.assertTrue(self.is_on(notice))

	def test_one_that_cannot_be_read_is_left_as_it_is(self):
		broken, notice = self.write_notice(), self.write_notice()
		frappe.db.set_value("Notification", broken, "condition", "doc.order_type ==")

		self.assertEqual(former_notices.stop({}), {"stops": [notice], "goes_on": []})
		self.assertTrue(self.is_on(broken))


class TestTheWordOfTheMerchantHolds(NoticeCase):
	def test_one_switched_on_again_is_not_stopped_twice(self):
		notice, journal = self.write_notice(), {}
		former_notices.stop(journal)
		left_behind.keep({"notices": {"stops": [notice]}})
		frappe.db.set_value("Notification", notice, "enabled", 1)

		self.assertEqual(former_notices.stop(journal)["stops"], [])
		self.assertTrue(self.is_on(notice))
		self.assertEqual(self.said(), [])

	def test_the_way_back_leaves_one_somebody_wrote_in_since(self):
		notice, untouched, journal = self.write_notice(), self.write_notice(), {}
		former_notices.stop(journal)
		frappe.db.set_value("Notification", notice, "subject", "ZZ Another subject")

		former_notices.start_again(frappe.parse_json(frappe.as_json(journal)))

		self.assertFalse(self.is_on(notice))
		self.assertTrue(self.is_on(untouched))

	def test_a_shop_taken_over_before_is_told_once_by_its_update(self):
		notice = self.write_notice()
		stop_the_notices_of_a_former_shop.execute()
		self.assertTrue(self.is_on(notice), "a shop never taken over")

		migration.save_journal({takeover.FIRST_STEP: {}})
		with patch.object(takeover, "read_awaited", return_value=False):
			stop_the_notices_of_a_former_shop.execute()
			self.assertFalse(self.is_on(notice))
			self.assertEqual(self.said(), [STOPS.format(notice)])
			frappe.db.set_value("Notification", notice, "enabled", 1)
			stop_the_notices_of_a_former_shop.execute()

		self.assertTrue(self.is_on(notice))
