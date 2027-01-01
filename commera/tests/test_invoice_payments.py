# //// Neoffice — added file (no upstream equivalent)
"""An invoice of the ERP paid from the account: the buyer opens the payment, the provider's webhook settles it."""

from unittest.mock import patch

import frappe
from bwh_payments_core.connectors.stripe.stub import StubStripeClient
from frappe.email.doctype.email_account.email_account import EmailAccount
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, getdate, nowdate
from frappe.utils.data import flt

from commera import invoice_payments
from commera.account_papers import INVOICE
from commera.api.storefront import invoices as api
from commera.api.storefront.browser_checkout import confirm_payment
from commera.checkout.refusals import CheckoutPriceChangedError
from commera.commera_b2b.method_rules import MIN_AGE_FIELD, TERMS_FIELD
from commera.commera_payment_gateways.api import return_from_gateway
from commera.localization import url
from commera.orders.neo_delivery_note import take_off_the_invoice
from commera.platform.compat import make_sales_return
from commera.shop_themes.papers_view import build_invoice_list_view
from commera.tests import test_payment_hooks as hooks
from commera.tests import test_swiss_payments as swiss
from commera.tests.test_account_menu import render_starter_page
from commera.tests.test_account_papers import bill, join_portal, pay
from commera.tests.test_admin_orders import ITEM_RATE, acting_as, make_test_sales_order
from commera.tests.test_cart_checkout import roll_back_retries_to_a_savepoint
from commera.tests.test_markets import allow_multi_currency_invoices
from commera.tests.test_order_access import make_website_user
from commera.tests.test_server_cart import commit_on_other_connection
from commera.tests.test_unplaced_payments import SHOP_ADMIN, make_shop_admin

REQUEST = "Gateway Payment Request"
METHOD = hooks.GATEWAY
TOTAL = 2 * ITEM_RATE


class InvoiceCase(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.clear_cache()
		hooks.configure_stripe_gateway()
		hooks.TestPaymentHookIdempotency.ensure_mode_of_payment()
		hooks.TestPaymentHookIdempotency.ensure_fiscal_year()

	@classmethod
	def tearDownClass(cls):
		super().tearDownClass()
		frappe.db.rollback()
		hooks.remove_stripe_gateway()
		frappe.delete_doc("Mode of Payment", METHOD, ignore_missing=True, ignore_permissions=True, force=True)
		frappe.db.commit()

	def setUp(self):
		StubStripeClient.reset()
		self.addCleanup(frappe.set_user, "Administrator")
		# The gateway of the class is not committed: a whole rollback would take it away from the next test.
		frappe.db.savepoint("invoice_case")
		self.addCleanup(lambda: frappe.db.rollback(save_point="invoice_case"))
		# A site that copies the order's terms would write over the due dates given here.
		frappe.db.set_single_value("Accounts Settings", "automatically_fetch_payment_terms", 0)
		self.sendmail = self.enterContext(patch.object(frappe, "sendmail"))
		self.enterContext(patch.object(EmailAccount, "find_outgoing", return_value=True))
		# A refusal that keeps a receipt commits: the fixtures stay in the test's transaction.
		self.enterContext(patch.object(frappe.db, "commit"))
		make_shop_admin()
		self.shopper = make_website_user()
		self.other = make_website_user()

	def make_invoice(self, order_type="Sales", owner=None, **values):
		order = make_test_sales_order(order_type=order_type)
		order.db_set("owner", owner or self.shopper)
		if "currency" in values:
			# The customer's account is in the company's currency: the ERP lets it owe another one only when told to.
			allow_multi_currency_invoices(self)
			order.db_set({"currency": values["currency"], "conversion_rate": values["conversion_rate"]})
		invoice = bill(order, submit=False)
		if values:
			invoice.update(values)
			invoice.save(ignore_permissions=True)
		invoice.flags.ignore_permissions = True
		invoice.submit()
		return invoice

	def start(self, invoice, amount=TOTAL, user=None, method=METHOD):
		frappe.set_user(user or self.shopper)
		try:
			return api.start_payment(invoice.name, method, amount)
		finally:
			frappe.set_user("Administrator")

	def read(self, invoice, reference_id, user=None):
		"""The page the buyer comes back to, which asks how the payment ended."""
		frappe.set_user(user or self.shopper)
		try:
			return api.get_payment(invoice.name, reference_id)
		finally:
			frappe.set_user("Administrator")

	def settle(self, reference_id):
		"""The buyer pays at the provider, whose webhook comes as a visitor."""
		request = frappe.get_doc(REQUEST, reference_id)
		StubStripeClient.pay(request.order_ref)
		frappe.set_user("Guest")
		try:
			request.sync_status()
		finally:
			frappe.set_user("Administrator")
		return frappe.get_doc(REQUEST, reference_id)

	def entries(self, request):
		names = frappe.get_all("Payment Entry", {"reference_no": request.order_ref}, pluck="name")
		return [frappe.get_doc("Payment Entry", name) for name in names]

	def owed(self, invoice):
		return flt(frappe.db.get_value(INVOICE, invoice.name, "outstanding_amount"), 2)

	def requests(self, invoice):
		return frappe.get_all(
			REQUEST,
			{"ref_doctype": INVOICE, "ref_docname": invoice.name},
			pluck="status",
			order_by="creation",
		)

	def give_credit(self, invoice, qty=2, by_the_shop=False):
		"""As the office does: ERPNext leaves the invoice and its credit note open until someone matches them. The
		return of the shop takes its note off the invoice."""
		note = make_sales_return(invoice.name)
		note.items[0].qty = -qty
		note.flags.ignore_permissions = True
		if by_the_shop:
			note.run_method("calculate_taxes_and_totals")
			take_off_the_invoice(note, frappe.get_doc(INVOICE, invoice.name))
		note.insert()
		note.submit()
		note.db_set("owner", self.shopper)
		return note

	def mails(self):
		return [
			call.kwargs for call in self.sendmail.call_args_list if SHOP_ADMIN in call.kwargs["recipients"]
		]


class TestABuyerWithTwoWindows(InvoiceCase):
	"""A class of its own: the locks other tests keep until their class ends would stop the second connection."""

	def test_a_payment_opened_by_another_window_at_the_same_time_is_seen(self):
		invoice = self.make_invoice()
		name = frappe.generate_hash(length=10)
		commit_on_other_connection(
			"insert into `tabGateway Payment Request` (name, ref_doctype, ref_docname, status)"
			" values (%s, 'Sales Invoice', %s, 'Pending')",
			name,
			invoice.name,
		)
		self.addCleanup(
			commit_on_other_connection, "delete from `tabGateway Payment Request` where name = %s", name
		)

		with (
			patch.object(invoice_payments, "lock_open_requests", return_value=[]),
			self.assertRaisesRegex(frappe.ValidationError, "just been opened"),
		):
			self.start(invoice)
		self.assertEqual(StubStripeClient.created_sessions, [])


class TestPayingAnInvoice(InvoiceCase):
	def test_the_buyer_pays_the_invoice_and_it_is_settled(self):
		invoice = self.make_invoice()

		session = self.start(invoice)

		request = frappe.get_doc(REQUEST, session["reference_id"])
		self.assertEqual((request.ref_doctype, request.ref_docname), (INVOICE, invoice.name))
		self.assertEqual((flt(request.amount), request.customer_ref), (TOTAL, invoice.customer))
		self.assertEqual(request.customer_email, self.shopper)
		self.assertEqual(session["redirect_url"], request.order_url)
		self.assertEqual(self.read(invoice, request.name)["status"], "pending")

		request = self.settle(request.name)

		self.assertEqual(request.status, "Paid")
		self.assertEqual(self.owed(invoice), 0)
		[entry] = self.entries(request)
		self.assertEqual((entry.docstatus, flt(entry.paid_amount), entry.party), (1, TOTAL, invoice.customer))
		self.assertEqual(request.capture_payment_entry, entry.name)
		answer = self.read(invoice, request.name)
		self.assertEqual((answer["status"], answer["invoice"]["is_payable"]), ("paid", False))
		self.assertEqual(self.mails(), [])

	def test_the_buyer_comes_back_to_the_page_of_the_invoice(self):
		invoice = self.make_invoice()
		session = self.start(invoice)

		page = frappe.db.get_value(REQUEST, session["reference_id"], "redirect_to")
		self.assertEqual(page, invoice_payments.get_pay_url(invoice.name, session["reference_id"]))
		self.assertTrue(page.startswith(url("/account/invoices/pay") + "?"))
		params = StubStripeClient.created_sessions[-1]
		self.assertNotIn("/cart/checkout", params["cancel_url"])
		self.assertIn(invoice.name, params["line_items"][0]["price_data"]["product_data"]["name"])
		self.assertIsNone(frappe.flags.commera_payment_label)

	def test_a_replayed_payment_is_booked_once(self):
		invoice = self.make_invoice()
		request = self.settle(self.start(invoice)["reference_id"])

		frappe.set_user("Guest")
		request.sync_status()
		invoice_payments.settle_invoice(request)
		frappe.set_user("Administrator")

		self.assertEqual(len(self.entries(request)), 1)

	def test_a_deposit_is_taken_off_what_is_asked(self):
		invoice = self.make_invoice()
		pay(invoice, 100)

		with self.assertRaises(CheckoutPriceChangedError):
			self.start(invoice, TOTAL)
		self.assertEqual(self.requests(invoice), [])
		request = self.settle(self.start(invoice, TOTAL - 100)["reference_id"])

		self.assertEqual(flt(request.amount), TOTAL - 100)
		self.assertEqual(self.owed(invoice), 0)

	def test_the_amount_of_the_browser_is_never_charged(self):
		invoice = self.make_invoice()
		for amount in (1, 0, -TOTAL, TOTAL + 1):
			with self.subTest(amount), self.assertRaises(CheckoutPriceChangedError):
				self.start(invoice, amount)
		self.assertEqual(self.requests(invoice), [])

	def test_what_owes_nothing_cannot_be_paid(self):
		paid, credited = self.make_invoice(), self.make_invoice()
		pay(paid)
		credit = self.give_credit(credited)
		draft = bill(self.owned_order(), submit=False)
		cancelled = self.make_invoice()
		cancelled.cancel()

		for invoice in (paid, credit):
			with self.subTest(invoice.name), self.assertRaises(CheckoutPriceChangedError):
				self.start(invoice)
		for invoice in (draft, cancelled):
			with self.subTest(invoice.name), self.assertRaises(frappe.DoesNotExistError):
				self.start(invoice)

	def test_a_receipt_booked_while_the_page_asks_is_not_told_as_an_advance(self):
		"""Seen on the shop: the lock reads the payment as the job has just booked it, the rest is read as before."""
		invoice = self.make_invoice()
		request = self.settle(self.start(invoice)["reference_id"])
		self.assertEqual(self.read(invoice, request.name)["status"], "paid")

		request.db_set("capture_payment_entry", "ZZ-NOT-SEEN-YET", update_modified=False)
		self.assertEqual(self.read(invoice, request.name)["status"], "pending")

	def test_nothing_is_asked_until_a_credit_note_is_taken_off(self):
		invoice = self.make_invoice()
		note = self.give_credit(invoice)
		self.assertEqual((self.owed(invoice), self.owed(note)), (TOTAL, -TOTAL))

		with self.assertRaisesRegex(CheckoutPriceChangedError, "credit note"):
			self.start(invoice)
		self.assertEqual(self.requests(invoice), [])
		frappe.set_user(self.shopper)
		shown, listed = api.get(invoice.name), build_invoice_list_view()
		frappe.set_user("Administrator")
		[row] = [row for row in listed["invoices"] if row["name"] == invoice.name]
		self.assertEqual((shown["is_credited"], shown["payment_methods"], row["pay_url"]), (True, [], None))
		self.assertTrue(row["is_credited"])
		self.assertIsNone(listed["to_pay"])

		# The office matches it for a part, whatever the way: the rest is paid online.
		frappe.db.set_value(INVOICE, note.name, "outstanding_amount", 0)
		frappe.db.set_value(INVOICE, invoice.name, "outstanding_amount", 100)
		request = self.settle(self.start(invoice, 100)["reference_id"])
		self.assertEqual((flt(request.amount), self.entries(request)[0].docstatus), (100, 1))

	def owned_order(self):
		order = make_test_sales_order()
		order.db_set("owner", self.shopper)
		return order

	def test_an_invoice_in_another_currency_is_paid_in_its_own(self):
		"""The customer's account is in the company's currency: 300 dollars at 80 are owed as 24000."""
		invoice = self.make_invoice(currency=hooks.FOREIGN_CURRENCY, conversion_rate=80)
		total = flt(invoice.grand_total)

		request = self.settle(self.start(invoice, total)["reference_id"])

		self.assertEqual((flt(request.amount), request.currency_code), (total, hooks.FOREIGN_CURRENCY))
		self.assertEqual(self.owed(invoice), 0)
		[entry] = self.entries(request)
		self.assertEqual((flt(entry.received_amount), entry.deductions), (total * 80, []))

	def test_an_early_payment_discount_is_not_taken_off_money_that_arrived(self):
		term = {"invoice_portion": 100, "credit_days": 30, "due_date_based_on": "Day(s) after invoice date"}
		discount = {
			"discount_type": "Percentage",
			"discount": 10,
			"discount_validity": 10,
			"discount_validity_based_on": "Day(s) after invoice date",
		}
		frappe.get_doc(
			{"doctype": "Payment Term", "payment_term_name": "ZZ 10 % early", **term, **discount}
		).insert(ignore_permissions=True)
		frappe.get_doc(
			{
				"doctype": "Payment Terms Template",
				"template_name": "ZZ 10 % early",
				"allocate_payment_based_on_payment_terms": 1,
				"terms": [{"payment_term": "ZZ 10 % early", **term, **discount}],
			}
		).insert(ignore_permissions=True)
		invoice = self.make_invoice(
			payment_terms_template="ZZ 10 % early", due_date=add_days(nowdate(), 30), payment_schedule=[]
		)
		self.assertTrue(invoice.payment_schedule[0].discount_date)

		request = self.settle(self.start(invoice)["reference_id"])

		[entry] = self.entries(request)
		self.assertEqual((flt(entry.paid_amount), entry.deductions), (TOTAL, []))
		self.assertEqual(getdate(entry.reference_date), getdate())
		self.assertEqual(self.owed(invoice), 0)

	def test_an_overdue_invoice_with_a_reminder_is_paid_and_the_reminder_is_closed(self):
		invoice = self.make_invoice(
			set_posting_time=1,
			posting_date=add_days(nowdate(), -3),
			due_date=add_days(nowdate(), -1),
			payment_schedule=[],
		)
		reminder = self.remind(invoice, fee=0)

		frappe.set_user(self.shopper)
		shown = api.get(invoice.name)
		frappe.set_user("Administrator")
		self.assertEqual((shown["is_overdue"], shown["due"]), (True, TOTAL))
		self.settle(self.start(invoice)["reference_id"])

		self.assertEqual(self.owed(invoice), 0)
		self.assertEqual(frappe.db.get_value("Dunning", reminder, "status"), "Resolved")

	def test_the_fee_of_a_reminder_stays_on_the_reminder(self):
		"""The page takes what the invoice owes: the office still sees the reminder's own fee as due."""
		invoice = self.make_invoice(
			set_posting_time=1,
			posting_date=add_days(nowdate(), -3),
			due_date=add_days(nowdate(), -1),
			payment_schedule=[],
		)
		reminder = self.remind(invoice, fee=20)

		request = self.settle(self.start(invoice)["reference_id"])

		self.assertEqual((flt(request.amount), self.owed(invoice)), (TOTAL, 0))
		self.assertEqual(frappe.db.get_value("Dunning", reminder, "status"), "Unresolved")

	def remind(self, invoice, fee):
		"""As the office sends one."""
		from erpnext.accounts.doctype.sales_invoice.sales_invoice import create_dunning

		reminder = create_dunning(invoice.name)
		income = frappe.db.get_value("Company", invoice.company, "default_income_account")
		reminder.update({"rate_of_interest": 0, "dunning_fee": fee, "income_account": income})
		reminder.flags.ignore_permissions = True
		reminder.insert()
		reminder.submit()
		return reminder.name


class TestWhoPaysAnInvoice(InvoiceCase):
	def test_another_account_neither_reads_nor_pays_it(self):
		invoice = self.make_invoice()
		reference = self.start(invoice)["reference_id"]
		frappe.set_user(self.other)

		def refused(call):
			with self.assertRaises(frappe.DoesNotExistError) as raised:
				call()
			return str(raised.exception).replace(invoice.name, "*").replace("ZZ-NONE", "*")

		for method, args in (
			(api.get, ()),
			(api.start_payment, (METHOD, TOTAL)),
			(api.get_payment, (reference,)),
		):
			with self.subTest(method.__name__):
				# It answers as an invoice that does not exist.
				self.assertEqual(
					refused(lambda method=method, args=args: method(invoice.name, *args)),
					refused(lambda method=method, args=args: method("ZZ-NONE", *args)),
				)

	def test_a_visitor_is_refused(self):
		invoice = self.make_invoice()
		frappe.set_user("Guest")
		for method, args in (
			(api.get, ()),
			(api.start_payment, (METHOD, TOTAL)),
			(api.get_payment, ("any",)),
		):
			with self.subTest(method.__name__), self.assertRaises(frappe.PermissionError):
				method(invoice.name, *args)

	def test_the_payment_of_something_else_is_not_told(self):
		"""Neither a stranger's payment nor the payment of the account's other invoice answers here."""
		mine, also_mine = self.make_invoice(), self.make_invoice()
		foreign = self.make_invoice(owner=self.other)
		strangers = self.start(foreign, user=self.other)["reference_id"]
		others = self.start(also_mine)["reference_id"]

		for reference in (strangers, others, frappe.db.get_value(REQUEST, strangers, "order_ref"), "ZZ-NONE"):
			with self.subTest(reference), self.assertRaises(frappe.DoesNotExistError):
				self.read(mine, reference)

	def test_a_colleague_of_the_customers_portal_pays_it_as_themselves(self):
		invoice = self.make_invoice()
		join_portal(invoice.customer, self.other)

		request = self.settle(self.start(invoice, user=self.other)["reference_id"])

		self.assertEqual(request.customer_email, self.other)
		self.assertEqual(self.owed(invoice), 0)

	def test_the_page_shows_ones_own_invoice_only(self):
		invoice = self.make_invoice()
		page = self.render(invoice, self.shopper)
		self.assertIn(f'data-invoice-payment="{invoice.name}"', page)
		self.assertIn('name="payment_method"', page)

		page = self.render(invoice, self.other)
		self.assertNotIn("data-invoice-payment", page)
		self.assertNotIn(invoice.customer, page)

	def render(self, invoice, user):
		frappe.set_user(user)  # which empties the request's parameters
		self.addCleanup(setattr, frappe.local, "form_dict", frappe.local.form_dict)
		frappe.local.form_dict = frappe._dict(id=invoice.name)
		return render_starter_page("account/invoice_payment")


class TestAnInvoiceIsPaidOnce(InvoiceCase):
	def test_another_payment_closes_the_one_left_open(self):
		invoice = self.make_invoice()
		first = self.start(invoice)["reference_id"]
		second = self.start(invoice)["reference_id"]

		self.assertNotEqual(frappe.db.get_value(REQUEST, first, "status"), "Pending")
		self.assertEqual(self.requests(invoice).count("Pending"), 1)
		self.settle(second)
		self.assertEqual(self.owed(invoice), 0)

	def test_a_payment_that_arrived_meanwhile_is_booked_and_no_other_opens(self):
		"""Two windows: the first is paid at the provider, whose answer is not here yet when the second pays."""
		invoice = self.make_invoice()
		first = frappe.get_doc(REQUEST, self.start(invoice)["reference_id"])
		StubStripeClient.pay(first.order_ref)

		with self.assertRaises(CheckoutPriceChangedError):
			self.start(invoice)

		self.assertEqual(self.requests(invoice), ["Paid"])
		self.assertEqual(self.owed(invoice), 0)
		self.assertEqual(len(self.entries(first)), 1)
		frappe.db.commit.assert_called()

	def test_money_for_an_invoice_settled_meanwhile_is_an_advance_of_the_customer(self):
		invoice = self.make_invoice()
		reference = self.start(invoice)["reference_id"]
		pay(invoice)

		request = self.settle(reference)

		[entry] = self.entries(request)
		self.assertEqual((entry.docstatus, flt(entry.paid_amount), entry.references), (1, TOTAL, []))
		self.assertEqual((entry.party, flt(entry.unallocated_amount)), (invoice.customer, TOTAL))
		self.assertEqual(self.owed(invoice), 0)
		self.assertEqual(self.read(invoice, request.name)["status"], "advance")
		self.assertIn(invoice.name, self.mails()[-1]["subject"])

	def test_an_advance_in_another_currency_is_booked_in_the_customers_account(self):
		invoice = self.make_invoice(currency=hooks.FOREIGN_CURRENCY, conversion_rate=80)
		total = flt(invoice.grand_total)
		reference = self.start(invoice, total)["reference_id"]
		pay(invoice)

		[entry] = self.entries(self.settle(reference))

		self.assertEqual(
			(flt(entry.received_amount), flt(entry.unallocated_amount)), (total * 80, total * 80)
		)
		self.assertEqual((entry.docstatus, entry.deductions), (1, []))

	def test_money_for_an_invoice_cancelled_meanwhile_is_an_advance_too(self):
		invoice = self.make_invoice()
		reference = self.start(invoice)["reference_id"]
		invoice.reload()
		invoice.cancel()

		request = self.settle(reference)

		[entry] = self.entries(request)
		self.assertEqual((entry.docstatus, flt(entry.unallocated_amount)), (1, TOTAL))
		self.assertEqual(len(self.mails()), 1)

	def test_what_goes_beyond_the_rest_is_kept_as_an_advance(self):
		invoice = self.make_invoice()
		reference = self.start(invoice)["reference_id"]
		pay(invoice, 100)

		request = self.settle(reference)

		[entry] = self.entries(request)
		self.assertEqual(self.owed(invoice), 0)
		self.assertEqual((flt(entry.paid_amount), flt(entry.unallocated_amount)), (TOTAL, 100))
		self.assertEqual(self.read(invoice, request.name)["status"], "paid")
		self.assertEqual(len(self.mails()), 1)

	def test_the_return_of_the_shop_leaves_the_rest_to_pay_online(self):
		invoice = self.make_invoice()
		note = self.give_credit(invoice, qty=1, by_the_shop=True)
		self.assertEqual((self.owed(invoice), self.owed(note)), (ITEM_RATE, 0))
		# What came back is said as such: nobody paid anything yet.
		frappe.set_user(self.shopper)
		page = invoice_payments.describe_invoice(invoice.name)
		frappe.set_user("Administrator")
		self.assertEqual((page["paid"], page["credited_off"], page["due"]), (0, ITEM_RATE, ITEM_RATE))

		request = self.settle(self.start(invoice, ITEM_RATE)["reference_id"])

		[entry] = self.entries(request)
		self.assertEqual((flt(entry.paid_amount), flt(entry.unallocated_amount)), (ITEM_RATE, 0))
		self.assertEqual((self.owed(invoice), self.mails()), (0, []))

	def test_a_return_of_the_shop_while_the_page_was_open_is_told_as_money_beyond(self):
		for qty in (1, 2):
			with self.subTest(qty):
				self.sendmail.reset_mock()
				invoice = self.make_invoice()
				reference = self.start(invoice)["reference_id"]
				self.give_credit(invoice, qty, by_the_shop=True)

				[entry] = self.entries(self.settle(reference))

				given_back = qty * ITEM_RATE
				self.assertEqual((flt(entry.paid_amount), flt(entry.unallocated_amount)), (TOTAL, given_back))
				self.assertEqual(self.owed(invoice), 0)
				[mail] = self.mails()
				self.assertIn(f"{given_back:.2f}", mail["message"])
				self.assertIn("advance of the customer", mail["message"])

	def test_a_credit_note_of_the_desk_while_the_page_was_open_is_told_too(self):
		"""It lowers nothing by itself: the receipt takes the whole invoice, and the note still owes the customer."""
		invoice = self.make_invoice()
		reference = self.start(invoice)["reference_id"]
		note = self.give_credit(invoice, qty=1)

		request = self.settle(reference)

		[entry] = self.entries(request)
		self.assertEqual((self.owed(invoice), self.owed(note)), (0, -ITEM_RATE))
		self.assertEqual((flt(entry.paid_amount), flt(entry.unallocated_amount)), (TOTAL, 0))
		[mail] = self.mails()
		self.assertIn(note.name, mail["message"])
		self.assertIn(f"{ITEM_RATE:.2f}", mail["message"])
		self.assertNotIn("advance of the customer", mail["message"])

	def test_a_deposit_and_a_credit_note_while_the_page_was_open_are_told_together(self):
		invoice = self.make_invoice()
		reference = self.start(invoice)["reference_id"]
		pay(invoice, 20)
		note = self.give_credit(invoice, qty=1)

		[entry] = self.entries(self.settle(reference))

		self.assertEqual(flt(entry.unallocated_amount), 20)
		[mail] = self.mails()
		for words in ("20.00", "advance of the customer", note.name, f"{ITEM_RATE:.2f}"):
			self.assertIn(words, mail["message"])

	def test_a_credit_note_older_than_a_payment_for_the_rest_is_not_told(self):
		"""The page asked for the rest alone: nothing came in excess."""
		invoice = self.make_invoice()
		note = self.give_credit(invoice, qty=1)
		with patch.object(invoice_payments, "get_credited", return_value=set()):
			reference = self.start(invoice)["reference_id"]
		frappe.db.set_value(REQUEST, reference, "amount", ITEM_RATE)

		self.settle(reference)

		self.assertEqual((self.owed(invoice), self.owed(note)), (ITEM_RATE, -ITEM_RATE))
		self.assertEqual(self.mails(), [])

	def test_money_the_erp_refuses_to_book_is_told_and_never_asked_again(self):
		invoice = self.make_invoice()
		reference = self.start(invoice)["reference_id"]

		def refuse(*args, **kwargs):
			frappe.get_doc({"doctype": "ToDo", "description": "ZZ half booked"}).insert(
				ignore_permissions=True
			)
			frappe.throw("The books are closed.")

		with patch.object(invoice_payments, "create_payment_entry", side_effect=refuse):
			request = self.settle(reference)

		self.assertEqual(request.status, "Paid")
		self.assertIn("The books are closed.", request.custom_unplaced_reason)
		self.assertFalse(frappe.db.exists("ToDo", {"description": ["like", "%ZZ half booked%"]}))
		self.assertEqual(self.read(invoice, request.name)["status"], "unbooked")
		self.assertIn(invoice.name, self.mails()[-1]["subject"])
		with self.assertRaisesRegex(frappe.ValidationError, "do not pay again"):
			self.start(invoice)
		self.assertEqual(self.requests(invoice), ["Paid"])
		self.assertEqual(self.shown(invoice), {"is_unbooked": True, "methods": [], "pay_url": None})

		# Entered by hand with the reference the shop was given, for a part: the rest can be paid again.
		self.assertIn(request.order_ref, request.custom_unplaced_reason)
		pay(invoice, 100).db_set("reference_no", request.order_ref)
		self.assertFalse(self.shown(invoice)["is_unbooked"])
		self.assertTrue(self.start(invoice, TOTAL - 100)["reference_id"])

	def shown(self, invoice):
		"""What the page and the list of the account say of it."""
		frappe.set_user(self.shopper)
		try:
			page = api.get(invoice.name)
			rows = build_invoice_list_view()["invoices"]
		finally:
			frappe.set_user("Administrator")
		[pay_url] = [row["pay_url"] for row in rows if row["name"] == invoice.name]
		return {
			"is_unbooked": page["is_unbooked"],
			"methods": page["payment_methods"],
			"pay_url": pay_url,
		}

	def test_a_receipt_the_shop_cancelled_does_not_let_the_buyer_pay_twice(self):
		"""The invoice of a shop order too: its payment then points at the order."""
		for order_type in ("Sales", "Shopping Cart"):
			with self.subTest(order_type):
				invoice = self.make_invoice(order_type=order_type)
				request = self.settle(self.start(invoice)["reference_id"])
				[entry] = self.entries(request)
				entry.cancel()

				self.assertEqual(self.owed(invoice), TOTAL)
				with self.assertRaisesRegex(frappe.ValidationError, "do not pay again"):
					self.start(invoice)
				self.assertEqual(self.shown(invoice), {"is_unbooked": True, "methods": [], "pay_url": None})

	def test_a_payment_that_loses_the_database_once_opens_once(self):
		invoice = self.make_invoice()
		roll_back_retries_to_a_savepoint(self)

		with patch.object(
			invoice_payments, "release", side_effect=[frappe.QueryDeadlockError, None]
		) as asked:
			session = self.start(invoice)

		self.assertEqual(asked.call_count, 2)
		self.assertEqual(self.requests(invoice), ["Pending"])
		self.assertEqual(frappe.db.get_value(REQUEST, session["reference_id"], "ref_docname"), invoice.name)

	def test_a_busy_database_leaves_the_payment_to_be_read_again(self):
		invoice = self.make_invoice()
		request = frappe.get_doc(REQUEST, self.start(invoice)["reference_id"])
		request.status = "Paid"
		frappe.set_user("Guest")

		with (
			patch.object(invoice_payments, "create_payment_entry", side_effect=frappe.QueryDeadlockError),
			self.assertRaises(frappe.QueryDeadlockError),
		):
			invoice_payments.settle_invoice(request)
		self.assertFalse(frappe.db.get_value(REQUEST, request.name, "custom_unplaced_reason"))

	def test_a_balance_older_than_the_lock_is_never_booked_against(self):
		"""Another payment was committed after this transaction's snapshot: it starts again."""
		invoice = self.make_invoice()
		locked = frappe.get_doc(INVOICE, invoice.name)
		locked.outstanding_amount = TOTAL - 100
		frappe.set_user("Guest")

		with self.assertRaises(frappe.QueryDeadlockError):
			invoice_payments.require_current_reads(locked)
		invoice_payments.require_current_reads(frappe.get_doc(INVOICE, invoice.name))


class TestMoneyForAClosedPayment(InvoiceCase):
	"""A card refused on the provider's page, then another one that pays there; an answer that comes hours later."""

	def closed(self, invoice, status="Not Paid", reason=None):
		request = frappe.get_doc(REQUEST, self.start(invoice)["reference_id"])
		request.db_set({"status": status, "status_reason_code": reason})
		return request

	def test_the_page_books_what_the_second_card_paid(self):
		invoice = self.make_invoice()
		request = self.closed(invoice)
		self.assertEqual(self.read(invoice, request.name)["status"], "failed")
		StubStripeClient.pay(request.order_ref)

		self.assertEqual(self.read(invoice, request.name)["status"], "paid")
		self.assertEqual((self.owed(invoice), len(self.entries(request))), (0, 1))
		self.assertEqual(self.read(invoice, request.name)["status"], "paid")
		self.assertEqual(len(self.entries(request)), 1)

	def test_another_payment_is_not_opened_over_it(self):
		invoice = self.make_invoice()
		request = self.closed(invoice)
		StubStripeClient.pay(request.order_ref)

		with self.assertRaisesRegex(CheckoutPriceChangedError, "just arrived"):
			self.start(invoice)

		self.assertEqual(self.requests(invoice), ["Paid"])
		self.assertEqual((self.owed(invoice), len(self.entries(request))), (0, 1))

	def test_a_refused_card_leaves_the_invoice_to_be_paid_again(self):
		invoice = self.make_invoice()
		self.closed(invoice)
		self.settle(self.start(invoice)["reference_id"])
		self.assertEqual(self.owed(invoice), 0)
		self.assertEqual(sorted(self.requests(invoice)), ["Not Paid", "Paid"])

	def test_a_provider_that_cannot_be_read_stops_nobody(self):
		invoice = self.make_invoice()
		request = self.closed(invoice)
		with patch.object(type(request), "get_payment_result", side_effect=ConnectionError):
			self.assertEqual(self.read(invoice, request.name)["status"], "failed")
			self.assertTrue(self.start(invoice)["reference_id"])

	def test_an_answer_that_comes_days_later_is_waited_for_then_booked(self):
		"""PayPal holds some payments: the request closes after six hours, the sweep and the webhook still ask."""
		invoice = self.make_invoice()
		request = self.closed(invoice, "Expired", "unconfirmed")
		self.assertEqual(self.read(invoice, request.name)["status"], "pending")
		with self.assertRaisesRegex(frappe.ValidationError, "still being confirmed"):
			self.start(invoice)
		self.assertEqual(self.requests(invoice), ["Expired"])

		StubStripeClient.pay(request.order_ref)
		request.reload()
		with patch.object(type(request.get_gateway_settings()), "verify_late_payment", True):
			request.record_late_payment()

		self.assertEqual(self.requests(invoice), ["Paid"])
		self.assertEqual((self.owed(invoice), len(self.entries(request))), (0, 1))
		self.assertEqual(self.read(invoice, request.name)["status"], "paid")


class TestAPaidInvoiceIsRefunded(InvoiceCase):
	def test_a_refund_written_at_the_desk_is_asked_of_the_provider_once(self):
		from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry

		invoice = self.make_invoice()
		request = self.settle(self.start(invoice)["reference_id"])
		[receipt] = self.entries(request)
		note = make_sales_return(invoice.name)
		note.flags.ignore_permissions = True
		note.insert()
		note.submit()

		with acting_as("accountant"):
			entry = get_payment_entry(INVOICE, note.name, bank_account=receipt.paid_to)
			entry.update({"mode_of_payment": METHOD, "reference_no": request.order_ref})
			entry.reference_date = nowdate()
			entry.insert()
			entry.submit()

		self.assertEqual([refund["amount"] for refund in StubStripeClient.created_refunds], [TOTAL * 100])
		self.assertEqual(frappe.db.get_value(REQUEST, request.name, "status"), "Refunded")
		self.assertEqual(self.read(invoice, request.name)["status"], "refunded")

	def test_the_refund_of_a_shop_order_finds_the_payment_of_its_invoice(self):
		from commera.tests.refund_support import create_refund_payment_entry

		invoice = self.make_invoice(order_type="Shopping Cart")
		request = self.settle(self.start(invoice)["reference_id"])

		frappe.set_user(SHOP_ADMIN)
		create_refund_payment_entry(invoice.items[0].sales_order)

		self.assertEqual([refund["amount"] for refund in StubStripeClient.created_refunds], [TOTAL * 100])
		self.assertEqual(frappe.db.get_value(REQUEST, request.name, "status"), "Refunded")


class TestAnInvoiceOfAShopOrder(InvoiceCase):
	def test_its_payment_follows_the_order(self):
		"""The merchant refunds it from the order, as a card order's."""
		invoice = self.make_invoice(order_type="Shopping Cart")
		order = invoice.items[0].sales_order

		with patch.object(invoice_payments, "fire_event") as fired:
			request = self.settle(self.start(invoice)["reference_id"])

		self.assertEqual((request.ref_doctype, request.ref_docname), ("Sales Order", order))
		fired.assert_called_once_with("order_paid", "Sales Order", order)
		self.assertEqual(self.read(invoice, request.name)["status"], "paid")

	def test_a_receipt_stays_booked_when_the_order_cannot_follow(self):
		invoice = self.make_invoice(order_type="Shopping Cart")

		with patch.object(invoice_payments, "fire_event", side_effect=RuntimeError("a broken handler")):
			request = self.settle(self.start(invoice)["reference_id"])

		self.assertEqual((request.ref_doctype, request.ref_docname), (INVOICE, invoice.name))
		self.assertEqual((self.owed(invoice), len(self.entries(request))), (0, 1))
		self.assertFalse(request.custom_unplaced_reason)

	def test_an_invoice_the_office_made_stays_on_itself(self):
		invoice = self.make_invoice()
		request = self.settle(self.start(invoice)["reference_id"])
		self.assertEqual((request.ref_doctype, request.ref_docname), (INVOICE, invoice.name))


class TestWaysToPayAnInvoice(InvoiceCase):
	def methods(self, invoice):
		"""As the buyer's page asks for them."""
		frappe.set_user(self.shopper)
		try:
			return invoice_payments.get_methods(frappe.get_doc(INVOICE, invoice.name))
		finally:
			frappe.set_user("Administrator")

	def test_only_online_methods_are_offered(self):
		invoice = self.make_invoice()
		methods = self.methods(invoice)
		self.assertIn(METHOD, methods)
		for offline in ("COD", "On Account", "Transfer Before Shipping"):
			self.assertNotIn(offline, methods)
		with self.assertRaises(frappe.ValidationError):
			self.start(invoice, method="COD")
		self.assertEqual(self.requests(invoice), [])

	def test_a_method_that_asks_the_buyer_for_more_is_left_out(self):
		invoice = self.make_invoice()
		for field, value in ((MIN_AGE_FIELD, 18), (TERMS_FIELD, "<p>ZZ terms</p>")):
			with (
				self.subTest(field),
				patch.object(
					invoice_payments, "get_method_settings", return_value=frappe._dict({field: value})
				),
			):
				self.assertNotIn(METHOD, self.methods(invoice))

	def test_the_groups_of_a_method_hold_for_an_invoice(self):
		invoice = self.make_invoice()
		seen = []

		def offered(cart, method):
			seen.append((cart.quotation_to, cart.party_name))
			return False

		with patch.object(invoice_payments, "is_offered", side_effect=offered):
			self.assertEqual(self.methods(invoice), [])
		self.assertEqual(set(seen), {("Customer", invoice.customer)})

	def test_another_company_is_not_paid_on_the_contract_of_the_shop(self):
		"""It has an account to book the money on, as each company with a till: that says nothing of who is paid."""
		booked = {"parent": METHOD, "company": hooks.COMPANY, "default_account": ["is", "set"]}
		self.assertTrue(frappe.db.exists("Mode of Payment Account", booked))
		self.assertTrue(invoice_payments.collects_for(hooks.COMPANY, METHOD))

		with patch.object(invoice_payments, "get_store_company", return_value="ZZ another"):
			self.assertFalse(invoice_payments.collects_for(hooks.COMPANY, METHOD))

	def test_a_customer_the_erp_books_nothing_on_has_none(self):
		invoice = self.make_invoice()
		self.let_frozen_customers_be_booked_by(None)
		for field in ("disabled", "is_frozen"):
			with self.subTest(field):
				frappe.db.set_value("Customer", invoice.customer, field, 1)
				frappe.clear_messages()  # « no roles enabled », of a user the decor made
				self.assertEqual(self.methods(invoice), [])
				self.assertEqual(frappe.local.message_log, [])
				frappe.db.set_value("Customer", invoice.customer, field, 0)

	def test_a_frozen_customer_pays_what_they_owe_where_the_erp_still_books_it(self):
		invoice = self.make_invoice()
		self.let_frozen_customers_be_booked_by("Accounts Manager")
		frappe.db.set_value("Customer", invoice.customer, "is_frozen", 1)

		request = self.settle(self.start(invoice)["reference_id"])

		self.assertEqual((request.custom_unplaced_reason, self.owed(invoice)), (None, 0))

	def let_frozen_customers_be_booked_by(self, role):
		"""Frappe 15 keeps that role in Accounts Settings, Frappe 16 on the company."""
		if frappe.get_meta("Accounts Settings").has_field("frozen_accounts_modifier"):
			frappe.db.set_single_value("Accounts Settings", "frozen_accounts_modifier", role)
			self.addCleanup(frappe.clear_document_cache, "Accounts Settings", "Accounts Settings")
		else:
			frappe.db.set_value("Company", hooks.COMPANY, "role_allowed_for_frozen_entries", role)

	def test_a_mode_of_payment_switched_off_takes_nothing(self):
		invoice = self.make_invoice()
		frappe.db.set_value("Mode of Payment", METHOD, "enabled", 0)
		self.assertNotIn(METHOD, self.methods(invoice))

	def list_view(self):
		frappe.set_user(self.shopper)
		try:
			return build_invoice_list_view()
		finally:
			frappe.set_user("Administrator")

	def test_the_list_leads_to_the_payment_of_what_is_owed(self):
		owed, paid = self.make_invoice(), self.make_invoice()
		pay(paid)

		view = self.list_view()

		urls = {row["name"]: row["pay_url"] for row in view["invoices"]}
		self.assertEqual(urls, {owed.name: invoice_payments.get_pay_url(owed.name), paid.name: None})
		self.assertEqual(view["to_pay"]["pay_url"], urls[owed.name])

	def test_with_several_owed_each_has_its_own_button(self):
		names = {self.make_invoice().name for _ in range(2)}
		view = self.list_view()
		self.assertEqual({row["name"] for row in view["invoices"] if row["pay_url"]}, names)
		self.assertIsNone(view["to_pay"]["pay_url"])

	def test_a_shop_without_an_online_method_shows_no_button(self):
		self.make_invoice()
		with patch.object(invoice_payments, "get_methods", return_value=[]):
			view = self.list_view()
		self.assertIsNone(view["invoices"][0]["pay_url"])
		self.assertIsNone(view["to_pay"]["pay_url"])


class TestSwissInvoicePayments(swiss.SwissGatewayCase):
	"""Payrexx, Wallee and TWINT bring the buyer back to the invoice, never to an order or to the cart."""

	def setUp(self):
		super().setUp()
		self.shopper = make_website_user()
		order = make_test_sales_order()
		order.db_set("owner", self.shopper)
		self.invoice = bill(order)

	def start(self, slug, method):
		self.enable_gateway(slug)
		# The clone's TWINT and the demo company do not share a currency: the methods are not what is tried here.
		self.enterContext(patch.object(invoice_payments, "get_methods", return_value=[method]))
		frappe.set_user(self.shopper)
		session = api.start_payment(self.invoice.name, method, TOTAL)
		return session, frappe.get_doc(REQUEST, session["reference_id"])

	def is_the_page(self, address, request):
		self.assertTrue(address.endswith(request.redirect_to), address)
		self.assertIn("/account/invoices/pay?", address)

	def test_payrexx_comes_back_to_the_invoice(self):
		from commera.commera_swiss_payments.gateway import confirmation_url

		_session, request = self.start("payrexx", "Payrexx")
		self.is_the_page(confirmation_url(request.order_ref), request)
		self.assertIn(self.invoice.name, self.driver.requests[-1].metadata["description"])

		frappe.set_user("Administrator")
		self.settle(request)
		self.assertEqual(frappe.db.get_value(INVOICE, self.invoice.name, "outstanding_amount"), 0)

	def test_wallee_comes_back_to_the_invoice_paid_or_not(self):
		_session, request = self.start("wallee", "Wallee")
		metadata = self.driver.requests[-1].metadata
		for address in (metadata["success_url"], metadata["failed_url"]):
			self.assertTrue(address.endswith(f"return_from_gateway?request={request.name}"), address)

		# That address reads the payment, then leads to the page.
		frappe.set_user("Guest")
		self.addCleanup(frappe.response.clear)
		return_from_gateway(request.name)
		self.is_the_page(frappe.response["location"], request)

	def test_twint_shows_its_code_and_both_ways_out_lead_to_the_invoice(self):
		from commera.commera_swiss_payments.twint_page import get_page_data

		self.driver.next_action = ("display_qr_payload", swiss.QR_PAYLOAD)
		session, request = self.start("twint", "TWINT")
		self.assertEqual((session["action"], session["qr_svg"]), ("qr", swiss.QR_PAYLOAD["qr_svg"]))

		page = get_page_data(request.name)
		self.is_the_page(page["confirmation_url"], request)
		self.is_the_page(page["checkout_url"], request)
		frappe.set_user("Administrator")
		frappe.set_user(make_website_user())
		with self.assertRaises(frappe.PermissionError) as refused:
			get_page_data(request.name)
		self.assertNotIn(self.invoice.name, str(refused.exception))

	def test_the_confirmation_of_an_order_does_not_tell_an_invoice(self):
		"""Its outcome is the page's: paid and not booked, it would read there as an order of nothing."""
		_session, request = self.start("payrexx", "Payrexx")
		with self.assertRaises(frappe.DoesNotExistError):
			confirm_payment(request.name)

	def test_a_second_card_after_a_refused_one_is_booked_by_the_webhook(self):
		_session, request = self.start("payrexx", "Payrexx")
		frappe.set_user("Administrator")
		self.settle(request, "failed")
		self.assertEqual(request.status, "Not Paid")

		self.settle(request)

		self.assertEqual(request.status, "Paid")
		self.assertTrue(request.capture_payment_entry)
		self.assertEqual(frappe.db.get_value(INVOICE, self.invoice.name, "outstanding_amount"), 0)

	def test_the_refusal_of_a_first_card_after_the_money_changes_nothing(self):
		_session, request = self.start("payrexx", "Payrexx")
		frappe.set_user("Administrator")
		self.settle(request)
		receipt = request.capture_payment_entry

		intent = frappe.get_doc("Payment Intent", request.order_ref)
		for status in ("failed", "succeeded"):
			self.assertFalse(intent.transition_to(status, event_source="webhook", ignore_invalid=True))
		request.reload()

		self.assertEqual((request.status, request.capture_payment_entry), ("Paid", receipt))
		booked = {"reference_no": request.order_ref, "docstatus": 1}
		self.assertEqual(frappe.db.count("Payment Entry", booked), 1)

	def test_a_wallee_payment_left_open_is_given_back(self):
		"""Wallee closes no payment left open: the buyer who clicks again finds it, not a refusal."""
		from payments.drivers.base import DriverResponse

		read = "commera.commera_swiss_payments.gateway.WalleeGateway.ask_provider"
		self.enterContext(patch(read, return_value="requires_action"))
		self.driver.cancel_intent = lambda intent: DriverResponse(
			status="requires_action", provider_intent_id=intent, error_code="wallee_not_voidable"
		)
		session, request = self.start("wallee", "Wallee")

		again = api.start_payment(self.invoice.name, "Wallee", TOTAL)

		self.assertEqual(
			(again["reference_id"], again["redirect_url"]), (request.name, session["redirect_url"])
		)
		self.assertEqual(len(self.driver.requests), 1)
		with (
			patch.object(invoice_payments, "get_methods", return_value=["Payrexx"]),
			patch.object(invoice_payments, "resolve_payment_mode", return_value="Payrexx"),
			self.assertRaisesRegex(frappe.ValidationError, "payment by Credit Card is already open"),
		):
			api.start_payment(self.invoice.name, "Payrexx", TOTAL)

	def test_a_refund_made_at_the_provider_is_told_on_the_invoice(self):
		from commera.commera_swiss_payments.bridge import report_refund

		_session, request = self.start("payrexx", "Payrexx")
		frappe.set_user("Administrator")
		self.settle(request)
		request.reload()

		report_refund(request.order_ref)

		[told] = self.comments()
		self.assertNotIn("never booked", told)

	def comments(self):
		comment = {"reference_doctype": INVOICE, "reference_name": self.invoice.name, "comment_type": "Info"}
		return [
			row for row in frappe.get_all("Comment", comment, pluck="content") if "sent money back" in row
		]

	def test_a_refund_of_money_never_booked_says_how_to_free_the_invoice(self):
		from commera.commera_swiss_payments.bridge import report_refund

		_session, request = self.start("payrexx", "Payrexx")
		frappe.set_user("Administrator")
		with patch.object(invoice_payments, "create_payment_entry", side_effect=frappe.ValidationError("no")):
			self.settle(request)
		self.assertTrue(request.custom_unplaced_reason)

		report_refund(request.order_ref)

		[told] = self.comments()
		self.assertIn("never booked", told)
		self.assertIn(request.order_ref, told)
