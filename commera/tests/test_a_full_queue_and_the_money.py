# //// Neoffice — added file (no upstream equivalent)
"""Money arrives while the queue of the site is full: Frappe refuses every new background job then, and a buyer who had paid was
left without an order, the shop without a word. The order, its amounts and what its buyer and the shop read are the same."""

from unittest.mock import patch

import frappe
from bwh_payments_core.connectors.stripe.stub import StubStripeClient
from bwh_payments_core.engine import webhook
from bwh_payments_core.models import WebhookEvent
from frappe.email.doctype.email_account.email_account import EmailAccount
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, flt, now_datetime

from commera import invoice_payments, neo_storefront_access, side_jobs, unplaced_payments
from commera.api.storefront.browser_checkout import confirm_payment
from commera.checkout.jobs import sync_pending_gateway_payments
from commera.checkout.payment_request import on_payment_request_update
from commera.commera_b2b.offline import ACCOUNT, TRANSFER
from commera.commera_loyalty import emails, sales
from commera.events import delivery as plugin_events
from commera.tests import (
	test_gift_card_sales,
	test_invoice_payments,
	test_offline_payments,
	test_quote_payment_methods,
	test_swiss_payments,
)
from commera.tests import test_payment_hooks as hooks
from commera.tests.full_queue import FULL_FOR_EVERYBODY, as_on_a_site, fill_the_queue, play_whole_rollbacks
from commera.tests.test_offline_payments import make_staff
from commera.tests.test_order_refunds import refund_part
from commera.tests.test_unplaced_payments import SHOP_ADMIN, make_shop_admin

REQUEST = "Gateway Payment Request"


class MoneyCase(IntegrationTestCase):
	"""What is read of a sale, whatever paid it."""

	def watch(self) -> None:
		sender = patch.object(frappe, "sendmail")
		self.sendmail = sender.start()
		self.addCleanup(sender.stop)
		self.enterContext(patch.object(EmailAccount, "find_outgoing", return_value=True))
		self.enterContext(patch.object(frappe.db, "commit"))
		make_shop_admin()

	def get_mails(self, address: str) -> list[dict]:
		return [
			call.kwargs
			for call in self.sendmail.call_args_list
			if address in frappe.parse_json(frappe.as_json(call.kwargs.get("recipients") or []))
		]

	def get_bells(self, doctype: str, name: str) -> list[str]:
		filters = {"document_type": doctype, "document_name": name, "for_user": SHOP_ADMIN}
		return frappe.get_all("Notification Log", filters, pluck="subject")

	def assert_sold(self, order: str, total: float, buyer: str, paid: bool) -> None:
		"""One order at its price, what is paid booked once, its buyer and the shop told once."""
		sale = frappe.get_doc("Sales Order", order)
		self.assertEqual(sale.docstatus, 1)
		self.assertAlmostEqual(flt(sale.rounded_total or sale.grand_total), flt(total), places=2)
		receipts = frappe.get_all(
			"Payment Entry Reference",
			filters={"reference_doctype": "Sales Invoice", "docstatus": 1, "allocated_amount": (">", 0)},
			or_filters={"reference_name": ("in", self.get_bills(order) or [""])},
			pluck="allocated_amount",
		)
		self.assertEqual([flt(amount, 2) for amount in receipts], [flt(total, 2)] if paid else [])
		confirmations = [mail for mail in self.get_mails(buyer) if order in str(mail.get("subject"))]
		self.assertEqual(len(confirmations), 1, [mail.get("subject") for mail in self.get_mails(buyer)])
		self.assertEqual(len(self.get_bells("Sales Order", order)), 1)

	def get_bills(self, order: str) -> list[str]:
		lines = {"sales_order": order, "docstatus": 1}
		return frappe.get_all("Sales Invoice Item", lines, pluck="parent", distinct=True)


class OnlineCase(MoneyCase):
	"""A cart paid by card. The provider's word is played where it comes from: its webhook, the buyer's page, the hourly run."""

	create_item = hooks.TestPaymentHookIdempotency.create_item
	create_customer = hooks.TestPaymentHookIdempotency.create_customer
	create_contact = hooks.TestPaymentHookIdempotency.create_contact
	create_cart_quotation = hooks.TestPaymentHookIdempotency.create_cart_quotation
	create_pending_payment_request = hooks.TestPaymentHookIdempotency.create_pending_payment_request
	create_paid_payment_request = hooks.TestPaymentHookIdempotency.create_paid_payment_request
	create_shopper_user = hooks.TestPaymentHookIdempotency.create_shopper_user
	submitted_sales_orders = hooks.TestPaymentHookIdempotency.submitted_sales_orders

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.clear_cache()
		hooks.configure_stripe_gateway()
		hooks.TestPaymentHookIdempotency.ensure_mode_of_payment()
		hooks.TestPaymentHookIdempotency.ensure_price_list()
		hooks.TestPaymentHookIdempotency.ensure_fiscal_year()

	@classmethod
	def tearDownClass(cls):
		super().tearDownClass()
		frappe.db.rollback()
		hooks.remove_stripe_gateway()
		mode = {"ignore_missing": True, "ignore_permissions": True, "force": True}
		frappe.delete_doc("Mode of Payment", hooks.GATEWAY, **mode)
		frappe.db.commit()

	def setUp(self):
		StubStripeClient.reset()
		self.addCleanup(frappe.set_user, frappe.session.user)
		self.addCleanup(setattr, frappe.flags, "mute_emails", frappe.flags.mute_emails)
		frappe.flags.mute_emails = True
		prices = frappe.db.get_single_value("Commera Settings", "sale_price_list")
		self.addCleanup(hooks.set_sale_price_list, prices)
		hooks.set_sale_price_list(hooks.PRICE_LIST)
		self.watch()
		self.item_code = self.create_item()
		self.customer = self.create_customer()
		self.contact_email = self.create_contact(self.customer)
		self.quotation = self.create_cart_quotation()
		self.shopper = self.create_shopper_user(self.contact_email)
		self.total = self.quotation.rounded_total or self.quotation.grand_total

	def said_by(self, request) -> str:
		"""The provider's webhook, saved for its job as Commera's endpoint does. The session it names is this payment's."""
		event = WebhookEvent(
			session_id=request.order_ref, status="Paid", sync_status=True, event_id=frappe.generate_hash()
		)
		return webhook.log_webhook(
			hooks.GATEWAY, event=event, status="Queued", reference_docname=request.name
		).name

	def come_back(self, request) -> dict:
		"""The page a buyer comes back to asks this every three seconds."""
		frappe.set_user(self.shopper)
		try:
			return confirm_payment(request.name)
		finally:
			frappe.set_user("Administrator")

	def ask_hourly(self, request) -> None:
		request.db_set("creation", add_to_date(now_datetime(), minutes=-30), update_modified=False)
		sync_pending_gateway_payments()

	def assert_one_order(self, request) -> str:
		"""And none more when the provider, the page and the hourly run say it all again."""
		orders = self.submitted_sales_orders()
		self.assertEqual(len(orders), 1)
		webhook.process_webhook(self.said_by(request))
		self.assertEqual(self.come_back(request)["order_name"], orders[0])
		self.ask_hourly(request)
		unplaced_payments.look_after_all()
		on_payment_request_update(frappe.get_doc(REQUEST, request.name))
		self.assertEqual(self.submitted_sales_orders(), orders)
		self.assertFalse(frappe.db.get_value(REQUEST, request.name, unplaced_payments.FLAG))
		return orders[0]


class TestAPaymentOnline(OnlineCase):  # role-check: ok the provider, the buyer or a job acts
	def test_the_order_is_placed_while_nobody_else_may_queue_a_job(self):
		request = self.create_pending_payment_request(self.quotation)
		queue = fill_the_queue(self)
		self.assertRaises(frappe.QueueOverloaded, frappe.enqueue, "frappe.ping")

		said = self.come_back(request)
		queue.work()

		self.assertEqual(said["status"], "Paid")
		self.assert_sold(self.assert_one_order(request), self.total, self.contact_email, paid=True)

	def test_the_provider_alone_tells_it(self):
		request = self.create_pending_payment_request(self.quotation)
		queue = fill_the_queue(self)

		webhook.process_webhook(self.said_by(request))
		queue.work()

		self.assert_sold(self.assert_one_order(request), self.total, self.contact_email, paid=True)

	def test_the_job_of_another_app_does_not_undo_it_either(self):
		request = self.create_pending_payment_request(self.quotation)
		fill_the_queue(self)
		with patch("commera.storefront.cache.bump_stock", queue_a_job):  # asked by the submit of each order
			self.come_back(request)

		self.assertEqual(len(self.submitted_sales_orders()), 1)

	def test_what_was_queued_for_an_order_is_taken_up_each_minute_when_its_job_is_lost(self):
		request = self.create_pending_payment_request(self.quotation)
		queue = fill_the_queue(self)
		self.come_back(request)
		queue.commit()
		queue.jobs.clear()
		self.assertEqual(self.get_mails(self.contact_email), [])

		plugin_events.run_due_deliveries()
		queue.work()

		self.assert_sold(self.submitted_sales_orders()[0], self.total, self.contact_email, paid=True)


class TestAPaymentOfThePaymentsApp(
	test_swiss_payments.SwissGatewayCase
):  # role-check: ok the provider or a job acts
	"""Wallee, Payrexx and TWINT: what the provider says is written there first, and a job of that save asks for the order."""

	def setUp(self):
		super().setUp()
		self.enable_gateway("payrexx")
		self.quotation, self.request = self.make_quotation_and_request()
		self.queue = fill_the_queue(self)

	def assert_ordered(self):
		self.queue.work()
		self.assertEqual(len(self.submitted_sales_orders(self.quotation.name)), 1)

	def test_the_provider_tells_it(self):
		with as_on_a_site():
			self.settle(self.request)
			self.assert_ordered()

	def test_the_hourly_run_asks(self):
		self.driver.status = "succeeded"
		ago = add_to_date(now_datetime(), minutes=-30)
		self.request.db_set("creation", ago, update_modified=False)
		with as_on_a_site():
			sync_pending_gateway_payments()
			self.assert_ordered()


def queue_a_job(doc, method=None):
	frappe.enqueue("frappe.ping", enqueue_after_commit=True)


def queue_a_job_if_there_is_room(doc, method=None):
	try:
		queue_a_job(doc)
	except frappe.QueueOverloaded:
		pass


class TestAQueueFullForEverybody(OnlineCase):  # role-check: ok the provider, the buyer or a job acts
	"""Past the places kept for the money: the payment is read again, and is never said lost."""

	def setUp(self):
		super().setUp()
		self.request = self.create_pending_payment_request(self.quotation)
		self.queue = fill_the_queue(self, FULL_FOR_EVERYBODY)

	def assert_nothing_yet(self):
		self.assertEqual(self.submitted_sales_orders(), [])
		saved = frappe.db.get_value(REQUEST, self.request.name, ["status", unplaced_payments.FLAG])
		self.assertEqual(saved, ("Pending", None))
		self.assertEqual(frappe.db.get_value("Quotation", self.quotation.name, "docstatus"), 0)

	def assert_ordered_once_there_is_room(self, ask):
		self.queue.waiting = 0
		ask()
		self.queue.work()
		self.assert_sold(self.assert_one_order(self.request), self.total, self.contact_email, paid=True)

	def test_the_page_of_the_buyer_goes_on_waiting(self):
		frappe.clear_messages()
		frappe.msgprint("Said before")
		# Frappe 15's other apps do so: refused, one goes on, and leaves the words of the refusal to be read.
		with patch("commera.commera_loyalty.orders.prepare_order", queue_a_job_if_there_is_room):
			self.assertEqual(self.come_back(self.request)["status"], "Pending")

		self.assert_nothing_yet()
		self.assertEqual([said["message"] for said in frappe.local.message_log], ["Said before"])
		self.assert_ordered_once_there_is_room(lambda: self.come_back(self.request))

	def test_the_job_of_the_provider_starts_again(self):
		log = self.said_by(self.request)
		# Frappe plays such a job again up to five times, a second later, then two, and so on.
		self.assertRaises(frappe.RetryBackgroundJobError, webhook.process_webhook, log)

		self.assert_nothing_yet()
		self.assert_ordered_once_there_is_room(lambda: webhook.process_webhook(log))

	def test_the_hourly_run_asks_again(self):
		self.ask_hourly(self.request)

		self.assert_nothing_yet()
		self.assert_ordered_once_there_is_room(lambda: self.ask_hourly(self.request))


class TestASavepointTakenAway(OnlineCase):  # role-check: ok the buyer or a job acts
	"""By a deadlock, or by the payments app, which commits a settled payment: to go back to it is an error of its own."""

	def setUp(self):
		super().setUp()
		play_whole_rollbacks(self)
		self.request = self.create_pending_payment_request(self.quotation)

	def refuse(self, savepoint: str):
		"""The end of the first payment."""
		settle, first = type(self.request).sync_status, self.request.name

		def sync_status(request):
			if request.name != first:
				return settle(request)
			frappe.db.release_savepoint(savepoint)
			raise unplaced_payments.NoPlaceLeft("full")

		return patch.object(type(self.request), "sync_status", sync_status)

	def test_the_page_of_the_buyer_goes_on_waiting(self):
		with self.refuse("commera_sync"):
			self.assertEqual(self.come_back(self.request)["status"], "Pending")

	def test_the_hourly_run_asks_about_the_next_payment(self):
		self.request.db_set("creation", add_to_date(now_datetime(), minutes=-40), update_modified=False)
		self.quotation = self.create_cart_quotation()
		following = self.create_pending_payment_request(self.quotation)

		with self.refuse(f"sweep_{self.request.name}"):
			self.ask_hourly(following)

		self.assertEqual(len(self.submitted_sales_orders()), 1)


class TestBeforeAnythingIsPaid(IntegrationTestCase):
	"""A cart, an account made at the checkout, the job of a webhook: the call itself has a place, whatever it writes."""

	def ask(self, method: str) -> None:
		fill_the_queue(self)
		with patch.object(neo_storefront_access, "get_api_method", return_value=method):
			neo_storefront_access.guard_api_request()
		frappe.enqueue("frappe.ping", queue="short")

	def test_who_buys_and_who_tells_a_payment_may_queue_a_job(self):
		for method in (
			"commera.api.storefront.cart.add_lines",
			"commera.api.storefront.browser_checkout.confirm_payment",
			"commera.commera_payment_gateways.api.handle_webhook",
			"commera.api.storefront.auth.send_login_code",
			"commera.api.storefront.invoices.get_payment",
			"payments.api.webhook_wallee.handle",
		):
			with self.subTest(method=method):
				self.ask(method)

	def test_nobody_else_may(self):
		for method in ("commera.api.admin.catalog.get_products", ""):
			with self.subTest(method=method):
				self.assertRaises(frappe.QueueOverloaded, self.ask, method)

	def test_a_site_without_a_limit_gets_none(self):
		"""Frappe 15, unless the site asks for one: only money would meet it."""
		fill_the_queue(self, FULL_FOR_EVERYBODY)
		frappe.local.conf.max_queued_jobs = None
		before = self.may_queue()

		side_jobs.keep_a_place()

		self.assertEqual(self.may_queue(), before)

	def may_queue(self) -> bool:
		try:
			frappe.enqueue("frappe.ping", queue="short")
		except frappe.QueueOverloaded:
			return False
		return True


class TestAGiftCardBought(OnlineCase):  # role-check: ok the buyer or a job acts
	def create_item(self):
		test_gift_card_sales.offer_cards()
		price = {"item_code": test_gift_card_sales.CARD_ITEM, "price_list": hooks.PRICE_LIST}
		if not frappe.db.exists("Item Price", price):
			frappe.get_doc({"doctype": "Item Price", **price, "price_list_rate": 100}).insert(
				ignore_permissions=True
			)
		return test_gift_card_sales.CARD_ITEM

	def test_the_cards_reach_their_buyer(self):
		request = self.create_pending_payment_request(self.quotation)
		queue = fill_the_queue(self)

		self.come_back(request)
		queue.work()

		order = self.assert_one_order(request)
		self.assert_sold(order, self.total, self.contact_email, paid=True)
		self.assertEqual(self.get_codes_sent(), self.get_codes(order))

	def get_codes(self, order: str) -> list[str]:
		[bill] = self.get_bills(order)
		codes = frappe.get_all("Coupon Code", {sales.SOLD_INVOICE: bill}, pluck="coupon_code")
		self.assertEqual(len(codes), 2)
		return sorted(codes)

	def get_codes_sent(self) -> list[str]:
		sent = [mail["args"].get("code") for mail in self.get_mails(self.contact_email) if mail.get("args")]
		return sorted(filter(None, sent))

	def test_a_code_whose_job_was_lost_is_sent_by_the_hourly_run_once(self):
		request = self.create_pending_payment_request(self.quotation)
		queue = fill_the_queue(self)
		self.come_back(request)
		queue.commit()
		queue.jobs = [job for job in queue.jobs if "send_card_codes" not in job.job_name]
		queue.work()
		codes = self.get_codes(self.submitted_sales_orders()[0])
		emails.send_codes_left()
		queue.work()
		self.assertEqual(self.get_codes_sent(), [], "its job may still be waiting")

		sold = {"coupon_code": ("in", codes)}
		frappe.db.set_value("Coupon Code", sold, "creation", add_to_date(now_datetime(), hours=-2))
		emails.send_codes_left()
		emails.send_codes_left()
		queue.work()
		emails.send_codes_left()
		queue.work()

		self.assertEqual(self.get_codes_sent(), codes)


class TestAnInvoicePaid(test_invoice_payments.InvoiceCase):  # role-check: ok the buyer or the provider acts
	"""From the account: there is no order, the money is booked on the invoice."""

	def setUp(self):
		super().setUp()
		self.invoice = self.make_invoice()
		self.reference = self.start(self.invoice)["reference_id"]

	def assert_booked_once(self):
		self.assertEqual(self.owed(self.invoice), 0)
		request = frappe.get_doc(REQUEST, self.reference)
		self.assertEqual(len(self.entries(request)), 1)
		self.assertFalse(request.get(unplaced_payments.FLAG))

	def test_it_is_booked(self):
		fill_the_queue(self)

		self.settle(self.reference)

		self.assert_booked_once()

	def test_it_is_read_again_when_nobody_may_queue_a_job(self):
		StubStripeClient.pay(frappe.db.get_value(REQUEST, self.reference, "order_ref"))

		# ERPNext queues a job for some receipts only.
		with patch.object(invoice_payments, "book_receipt", side_effect=frappe.QueueOverloaded("full")):
			self.assertEqual(self.read(self.invoice, self.reference)["status"], "pending")
		self.assertGreater(self.owed(self.invoice), 0)

		self.assertEqual(self.read(self.invoice, self.reference)["status"], "paid")
		self.assert_booked_once()

	def age(self):
		ago = add_to_date(now_datetime(), minutes=-30)
		frappe.db.set_value(REQUEST, self.reference, "creation", ago, update_modified=False)

	def test_one_nobody_booked_is_booked_by_the_hourly_run(self):
		with patch("commera.checkout.payment_request.settle_invoice"):
			self.settle(self.reference)
		self.assertGreater(self.owed(self.invoice), 0)
		self.age()

		unplaced_payments.look_after_all()
		unplaced_payments.look_after_all()

		self.assert_booked_once()

	def test_one_the_erp_refused_is_told_when_the_word_never_left(self):
		with (
			patch.object(invoice_payments, "create_payment_entry", side_effect=ValueError("closed")),
			patch.object(unplaced_payments, "tell", side_effect=frappe.QueueOverloaded),
		):
			self.settle(self.reference)
		self.assertEqual(self.mails(), [])
		self.age()

		unplaced_payments.look_after_all()
		unplaced_payments.look_after_all()

		[mail] = self.mails()
		self.assertIn(self.invoice.name, mail["subject"])
		self.assertGreater(self.owed(self.invoice), 0, "the shop was told to book it by hand")
		self.assertIn(self.reference, unplaced_payments.name_all_left())


class TestMoneyGivenBack(OnlineCase):
	def test_a_return_is_credited_and_refunded(self):
		request = self.create_pending_payment_request(self.quotation)
		self.come_back(request)
		[order] = self.submitted_sales_orders()
		frappe.set_user(make_staff())
		fill_the_queue(self)

		refund = refund_part(frappe.get_doc("Sales Order", order), 40)

		frappe.set_user("Administrator")
		given = frappe.db.get_value("Payment Entry", refund, ["docstatus", "payment_type", "paid_amount"])
		self.assertEqual(given, (1, "Pay", 40))


class TestAnOrderWithoutAProvider(MoneyCase):  # role-check: ok self.shopper places the order
	"""By transfer or on invoice: no payment is there to be read again, the buyer reads the refusal."""

	OFFLINE = test_offline_payments.OfflineCase
	create_item = hooks.TestPaymentHookIdempotency.create_item
	create_customer = hooks.TestPaymentHookIdempotency.create_customer
	create_contact = hooks.TestPaymentHookIdempotency.create_contact
	create_cart_quotation = hooks.TestPaymentHookIdempotency.create_cart_quotation
	create_shopper_user = hooks.TestPaymentHookIdempotency.create_shopper_user
	submitted_sales_orders = hooks.TestPaymentHookIdempotency.submitted_sales_orders
	give_the_cart_an_address = OFFLINE.give_the_cart_an_address
	set_method = OFFLINE.set_method
	check_out = OFFLINE.check_out

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.clear_cache()
		hooks.TestPaymentHookIdempotency.ensure_price_list()
		hooks.TestPaymentHookIdempotency.ensure_fiscal_year()

	def setUp(self):
		self.OFFLINE.setUp(self)
		self.watch()

	def assert_sold_by(self, method: str):
		queue = fill_the_queue(self)

		_said, order = self.check_out(method)
		queue.work()

		total = self.quotation.rounded_total or self.quotation.grand_total
		self.assert_sold(order.name, total, self.contact_email, paid=False)
		return order

	def test_by_transfer(self):
		self.assertEqual(self.assert_sold_by(TRANSFER).status, "On Hold")

	def test_on_invoice(self):
		order = self.assert_sold_by(ACCOUNT)

		self.assertEqual(len(self.get_bills(order.name)), 1)


class TestAQuotePaid(MoneyCase):  # role-check: ok the buyer or the provider acts
	QUOTES = test_quote_payment_methods.TestQuotePaidWithoutAGateway
	create_shopper = QUOTES.create_shopper
	create_item = QUOTES.create_item
	publish_variant = QUOTES.publish_variant
	set_price = QUOTES.set_price
	set_settings = QUOTES.set_settings
	make_approved_buyer = QUOTES.make_approved_buyer
	make_address = QUOTES.make_address
	set_method = QUOTES.set_method
	quoted = QUOTES.quoted
	write_addresses = QUOTES.write_addresses
	make_gateway_mode = QUOTES.make_gateway_mode
	pay_online = QUOTES.pay_online

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		settings = frappe.get_cached_doc("Commera Settings")
		cls.default_price_list = settings.get_default_price_list()
		cls.sale_price_list = settings.get_sale_price_list()
		cls.warehouse = settings.ecommerce_warehouse
		cls.company = settings.company or frappe.db.get_single_value("Global Defaults", "default_company")
		cls.currency = frappe.db.get_value("Price List", cls.default_price_list, "currency")
		hooks.TestPaymentHookIdempotency.ensure_fiscal_year()

	def setUp(self):
		self.QUOTES.setUp(self)
		StubStripeClient.reset()
		hooks.configure_stripe_gateway()
		self.addCleanup(hooks.remove_stripe_gateway)
		self.make_gateway_mode()
		self.watch()

	def test_it_becomes_one_order(self):
		name = self.quoted()
		queue = None

		def quoted_before():
			nonlocal queue
			queue = fill_the_queue(self)
			return name

		with patch.object(self, "quoted", quoted_before):
			order = self.pay_online()
		queue.work()

		orders = frappe.get_all("Sales Order", {"commera_b2b_quote": name}, pluck="name")
		self.assertEqual(orders, [order.name])
		quote = frappe.db.get_value("Quotation", name, ["rounded_total", "grand_total", "contact_email"])
		self.assert_sold(order.name, quote[0] or quote[1], quote[2], paid=True)


class TestWhatTheShopHears(OnlineCase):  # role-check: ok the provider or a job acts
	"""Of money that could not become an order. The workers may be what is broken: it does not wait for them."""

	def take_too_little(self):
		request = self.create_paid_payment_request(self.quotation)
		ago = add_to_date(now_datetime(), minutes=-30)
		request.db_set({"amount": self.quotation.grand_total - 1, "creation": ago}, update_modified=False)
		request.reload()
		return request

	def flag(self):
		on_payment_request_update(self.take_too_little())

	def count_told(self) -> tuple[int, int]:
		"""Of this cart: an hourly run speaks of what the other tests left, too."""
		mails = [mail for mail in self.get_mails(SHOP_ADMIN) if self.quotation.name in mail["message"]]
		return len(self.get_bells("Quotation", self.quotation.name)), len(mails)

	def test_a_full_queue_does_not_keep_it(self):
		for waiting in (2000, FULL_FOR_EVERYBODY):
			with self.subTest(waiting=waiting):
				self.sendmail.reset_mock()
				self.quotation = self.create_cart_quotation()
				request = self.take_too_little()
				queue = fill_the_queue(self, waiting)
				with as_on_a_site():
					on_payment_request_update(request)
					self.assertEqual(self.count_told(), (0, 0), "not before the commit")
					queue.commit()

				self.assertEqual(self.count_told(), (1, 1))
				self.assertEqual(queue.jobs, [])

	def test_a_bell_that_fails_takes_nothing_with_it(self):
		"""It is written in a commit that others wait for too: the e-mail, and the jobs of another app. What the ERP says of it
		is not for the buyer, whose answer may still be on its way."""
		play_whole_rollbacks(self)
		request, left = self.take_too_little(), []
		queue = fill_the_queue(self)
		refuse = patch(
			"commera.shop_notices.make_notification_logs", lambda *_args: frappe.throw("ZZ No bell today")
		)
		with as_on_a_site(), refuse:
			on_payment_request_update(request)
			frappe.db.after_commit.add(lambda: left.append("of another app"))
			queue.commit()

		self.assertEqual(self.count_told(), (0, 1))
		self.assertEqual(left, ["of another app"])
		self.assertNotIn("ZZ No bell today", str(frappe.local.message_log))

	def test_what_already_waited_leaves_once_though_the_bell_saves_and_then_fails(self):
		"""The ERP sends a bell to the phones and saves what it learns there."""
		play_whole_rollbacks(self)
		request, left = self.take_too_little(), []
		queue = fill_the_queue(self)
		frappe.db.commit.side_effect = queue.commit

		def ring(*_args):
			frappe.db.commit()
			raise ValueError

		with as_on_a_site(), patch("commera.shop_notices.make_notification_logs", ring):
			on_payment_request_update(request)
			frappe.db.after_commit.add(lambda: left.append("of another app"))
			queue.commit()

		self.assertEqual(self.count_told(), (0, 1))
		self.assertEqual(left, ["of another app"])

	def test_a_site_without_a_limit_is_told_at_once_too(self):
		"""Frappe 15 takes any number of jobs: thousands before this one are hours of silence."""
		request = self.take_too_little()
		queue = fill_the_queue(self)
		frappe.local.conf.max_queued_jobs = None
		with as_on_a_site():
			on_payment_request_update(request)
			queue.commit()

		self.assertEqual(self.count_told(), (1, 1))

	def test_a_slow_queue_does_not_make_the_hourly_run_repeat_itself(self):
		"""Nothing says yet that the shop was told: the jobs that do it are still waiting."""
		request = self.take_too_little()
		queue = fill_the_queue(self, 400)
		with as_on_a_site():
			on_payment_request_update(request)
			queue.commit()
			self.assertEqual(self.count_told(), (0, 0))
			for _hour in range(3):
				unplaced_payments.look_after_all()
				queue.commit()

		self.assertEqual(self.count_told(), (1, 1))

	def test_an_empty_queue_takes_it_as_before(self):
		request = self.take_too_little()
		queue = fill_the_queue(self, 0)
		with as_on_a_site():
			on_payment_request_update(request)
			queue.commit()
			self.assertEqual(self.count_told(), (0, 0))
			queue.work()

		self.assertEqual(self.count_told(), (1, 1))

	def test_an_order_placed_meanwhile_rings_too(self):
		request = self.create_paid_payment_request(self.quotation)
		queue = fill_the_queue(self)
		on_payment_request_update(request)

		with as_on_a_site():
			queue.work()

		self.assertEqual(len(self.get_bells("Sales Order", self.submitted_sales_orders()[0])), 1)

	def test_a_word_that_never_left_is_said_again_once(self):
		with patch.object(unplaced_payments, "tell", side_effect=frappe.QueueOverloaded):
			self.flag()
		self.assertEqual(self.count_told(), (0, 0))

		unplaced_payments.look_after_all()
		unplaced_payments.look_after_all()

		self.assertEqual(self.count_told(), (1, 1))
		self.assertEqual(self.submitted_sales_orders(), [], "the shop was told to place it by hand")

	def test_an_email_that_left_is_enough(self):
		self.sendmail.side_effect = self.keep_in_the_queue
		with patch("commera.shop_notices.ring"):
			self.flag()

		unplaced_payments.look_after_all()

		self.assertEqual(self.count_told(), (0, 1))

	def keep_in_the_queue(self, recipients, message, reference_doctype, reference_name, **_others):
		kept = {"reference_doctype": reference_doctype, "reference_name": reference_name}
		mail = frappe.get_doc({"doctype": "Email Queue", "message": message, "sender": SHOP_ADMIN, **kept})
		mail.append("recipients", {"recipient": recipients[0]})
		mail.insert(ignore_permissions=True)

	def test_what_the_shop_settled_by_hand_is_said_no_more(self):
		with patch.object(unplaced_payments, "tell", side_effect=frappe.QueueOverloaded):
			self.flag()

		with patch.object(unplaced_payments, "is_booked", return_value=True):
			unplaced_payments.look_after_all()

		self.assertEqual(self.count_told(), (0, 0))


class TestAPaidCartNobodyOrdered(OnlineCase):  # role-check: ok a job acts
	def setUp(self):
		super().setUp()
		self.request = self.create_paid_payment_request(self.quotation)
		self.age(minutes=-30)

	def age(self, **ago):
		self.request.db_set("creation", add_to_date(now_datetime(), **ago), update_modified=False)

	def test_the_hourly_run_places_its_order(self):
		queue = fill_the_queue(self, 0)

		unplaced_payments.look_after_all()
		queue.work()

		self.assert_sold(self.assert_one_order(self.request), self.total, self.contact_email, paid=True)

	def test_one_whose_buyer_is_still_there_is_left_to_the_page(self):
		self.age(minutes=-2)

		unplaced_payments.look_after_all()

		self.assertEqual(self.submitted_sales_orders(), [])

	def test_one_refused_does_not_stop_the_next(self):
		self.order_the_next(self.request)

	def test_a_deadlock_does_not_either(self):
		"""It has taken the savepoint with it."""
		play_whole_rollbacks(self)
		self.order_the_next(self.request, deadlock=True)

	def order_the_next(self, refused, deadlock=False):
		self.quotation, other = self.create_cart_quotation(), self.quotation
		last = self.create_paid_payment_request(self.quotation)
		last.db_set("creation", add_to_date(now_datetime(), minutes=-20), update_modified=False)
		read = frappe.get_doc

		def cannot_be_read(*args, **kwargs):
			if args[:2] == (REQUEST, refused.name):
				if deadlock:
					frappe.db.release_savepoint("commera_look_after")
				raise frappe.QueryDeadlockError if deadlock else ValueError("unreadable")
			return read(*args, **kwargs)

		with patch.object(frappe, "get_doc", cannot_be_read):
			unplaced_payments.look_after_all()

		self.assertEqual(self.submitted_sales_orders(other.name), [])
		self.assertEqual(len(self.submitted_sales_orders()), 1)
