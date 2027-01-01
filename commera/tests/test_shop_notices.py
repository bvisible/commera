# //// Neoffice — added file (no upstream equivalent): who hears what happens in the shop, by e-mail and by the bell.
"""One late payment wrote to eleven accounts that held a role, two of them outside the business: the e-mails go to the
addresses the shop chose, one message each, and the bell rings for whoever may open what it speaks of."""

import sys
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.desk.doctype.notification_log.notification_log import enqueue_create_notification
from frappe.email.doctype.email_account.email_account import EmailAccount
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, get_datetime, now_datetime

from commera import invoice_payments, order_notice, refunds, shop_notices, side_jobs, unplaced_payments
from commera.api.admin import shop_notices as notices_page
from commera.api.admin.settings import get_advanced_settings
from commera.b2b import quote_destination, quote_requests, visitor_request
from commera.checkout import payment_request
from commera.commera_b2b.customizations import CUSTOM_FIELDS
from commera.commera_payment_gateways import late_payments
from commera.commera_swiss_payments import bridge
from commera.events import delivery as plugin_events
from commera.orders import return_requests
from commera.plugins import hooks
from commera.sdk import as_plugin_user
from commera.sdk.events import CommeraEvent
from commera.tests.stand_ins import stand_in
from commera.tests.test_admin_customers import make_customer, make_item, make_webshop_order
from commera.tests.test_order_access import make_staff_user

CONTACT = "contact@example.com"
FIRST, SECOND = "first@example.com", "second@example.com"
BELL = "commera.shop_notices.enqueue_create_notification"
# Opened by a system manager, and not by a merchant.
RECORD = ("Role", "Guest")


def make_store_order():
	return make_webshop_order(make_customer(), make_item())


class ShopNoticeCase(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		create_custom_fields({"Commera Settings": CUSTOM_FIELDS["Commera Settings"]}, update=True)
		cls.merchant = make_staff_user("Commera Admin")
		cls.manager = make_staff_user("System Manager")
		cls.clerk = make_staff_user("Commera User")

	@classmethod
	def tearDownClass(cls):
		frappe.set_user("Administrator")
		frappe.db.rollback()
		super().tearDownClass()

	def setUp(self):
		frappe.set_user("Administrator")
		self.choose("")
		self.sendmail = self.enterContext(patch.object(frappe, "sendmail"))
		self.enterContext(patch.object(EmailAccount, "find_outgoing", return_value=True))
		self.contact = self.enterContext(
			patch.object(visitor_request, "read_contact_address", return_value=CONTACT)
		)
		self.bell = self.enterContext(patch(BELL))
		# No worker empties the queue of a bench under test: once it is full, the bell rings without a job.
		self.enterContext(patch.object(side_jobs, "is_full", return_value=False))

	def choose(self, addresses: str):
		frappe.db.set_single_value("Commera Settings", shop_notices.NOTICES_FIELD, addresses)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def written_to(self) -> list:
		return [call.kwargs["recipients"] for call in self.sendmail.call_args_list]


class TestWhereTheShopIsTold(ShopNoticeCase):
	def test_the_addresses_chosen_then_the_contact_form_s_then_nobody(self):
		self.choose(f"{FIRST}, {SECOND}")
		self.assertEqual(shop_notices.get_addresses(), [FIRST, SECOND])
		self.choose("")
		self.assertEqual(shop_notices.get_addresses(), [CONTACT])
		for nowhere in (None, "", "Administrator"):
			self.contact.return_value = nowhere
			self.assertEqual(shop_notices.get_addresses(), [], nowhere)

	def test_what_is_saved_is_read_when_the_cache_kept_the_former_settings(self):
		former = frappe.get_doc("Commera Settings")
		former.set(shop_notices.NOTICES_FIELD, "former@example.com")
		self.choose(FIRST)
		with patch.object(frappe, "get_cached_doc", return_value=former):
			self.assertEqual(shop_notices.get_addresses(), [FIRST])

	def test_each_address_gets_its_own_e_mail(self):
		self.choose(f"{FIRST}, {SECOND}")
		shop_notices.tell(*RECORD, "A subject", "<p>Words</p>")
		self.assertEqual(self.written_to(), [[FIRST], [SECOND]])
		sent = self.sendmail.call_args.kwargs
		self.assertEqual((sent["subject"], sent["message"]), ("A subject", "<p>Words</p>"))
		self.assertEqual((sent["reference_doctype"], sent["reference_name"]), RECORD)

	def test_an_address_that_is_refused_costs_the_others_nothing(self):
		self.choose(f"{FIRST}, {SECOND}")
		self.sendmail.side_effect = [frappe.OutgoingEmailError("refused"), None]
		with patch.object(frappe, "log_error") as logged:
			shop_notices.tell(*RECORD, "A subject", "<p>Words</p>")
		self.assertEqual(self.written_to(), [[FIRST], [SECOND]])
		self.assertEqual(logged.call_count, 1)
		self.assertIn(FIRST, logged.call_args.kwargs["message"])

	def test_without_an_address_or_an_outgoing_account_only_the_bell_tells(self):
		self.contact.return_value = None
		shop_notices.tell(*RECORD, "A subject", "<p>Words</p>")
		self.choose(FIRST)
		with patch.object(EmailAccount, "find_outgoing", return_value=None):
			shop_notices.tell(*RECORD, "A subject", "<p>Words</p>")
		self.sendmail.assert_not_called()
		self.assertEqual(self.bell.call_count, 2)

	def left_out(self, *users: str):
		"""As on an ERP that knows these accounts for the fiduciary's or an application's own."""
		told = SimpleNamespace(
			not_a_person_reason=lambda account, roles: "a mark" if account.name in users else None
		)
		apps = {*frappe.get_installed_apps(), "neoffice_theme"}
		self.enterContext(patch.object(frappe, "get_installed_apps", return_value=sorted(apps)))
		modules = {"neoffice_theme": SimpleNamespace(users=told), "neoffice_theme.users": told}
		self.enterContext(stand_in(modules))

	def test_the_bell_leaves_out_the_accounts_that_are_nobody_of_the_shop(self):
		self.left_out(self.manager)
		self.assertTrue(shop_notices.is_a_person(self.merchant))
		self.assertNotIn(self.manager, shop_notices.get_people(*RECORD))

	def test_the_shop_is_written_to_when_the_bell_has_nobody_to_ring(self):
		self.left_out(self.manager)
		for chosen, written_to in ((FIRST, FIRST), ("", CONTACT)):
			self.choose(chosen)
			self.sendmail.reset_mock()
			with patch.object(late_payments, "get_store_owners", return_value=[self.manager]):
				shop_notices.tell(*RECORD, "A subject", "<p>Words</p>")
			self.assertEqual(
				[call.kwargs["recipients"] for call in self.sendmail.call_args_list], [[written_to]]
			)
		self.bell.assert_not_called()

	def test_the_bell_leaves_the_fiduciary_out_where_the_erp_knows_it(self):
		if "neoffice_theme" not in frappe.get_installed_apps():
			self.skipTest("the marks are the theme's")
		self.assertIn(self.manager, shop_notices.get_people(*RECORD))
		frappe.db.set_value("User", self.manager, "full_name", "Fiduciary")
		self.addCleanup(frappe.db.set_value, "User", self.manager, "full_name", "ZZ Staff")
		self.assertNotIn(self.manager, shop_notices.get_people(*RECORD))

	def test_the_bell_rings_for_who_runs_the_shop_and_may_open_what_it_speaks_of(self):
		root = frappe.db.get_value("Item Group", {"is_group": 1}, "name")
		people = shop_notices.get_people("Item Group", root)
		self.assertIn(self.merchant, people)
		self.assertNotIn(self.clerk, people)
		self.assertNotIn("Guest", people)
		# A merchant does not open the roles of the site: a system manager does.
		people = shop_notices.get_people(*RECORD)
		self.assertIn(self.manager, people)
		self.assertNotIn(self.merchant, people)

		shop_notices.tell(*RECORD, "A subject", "<p>Words</p>", link="/commera/somewhere")
		rung, notice = self.bell.call_args.args
		self.assertEqual(rung, people)
		self.assertEqual(
			(notice["type"], notice["subject"], notice["link"]), ("Alert", "A subject", "/commera/somewhere")
		)
		self.assertEqual((notice["document_type"], notice["document_name"]), RECORD)

	def test_a_document_deleted_since_rings_nobody_and_is_still_written(self):
		self.choose(FIRST)
		shop_notices.tell("Role", "ZZ No Such Role", "A subject", "<p>Words</p>")
		self.bell.assert_not_called()
		self.assertEqual(self.written_to(), [[FIRST]])


class TestEachNoticeOfTheShop(ShopNoticeCase):
	"""The holders of a role get none of them by e-mail: only the addresses chosen."""

	def setUp(self):
		super().setUp()
		self.choose(FIRST)
		self.enterContext(patch.object(shop_notices, "get_people", return_value=[self.merchant]))

	def assert_told(self, link: str | None = None):
		self.assertEqual(self.written_to(), [[FIRST]])
		self.bell.assert_called_once()
		self.assertEqual(self.bell.call_args.args[0], [self.merchant])
		self.assertEqual(self.bell.call_args.args[1].get("link"), link)

	def quotation(self):
		quotation = frappe.new_doc("Quotation", name="ZZ-QTN-1", customer_name="ZZ Buyer")
		quotation.contact_display = "ZZ <b>Buyer</b>"
		return quotation

	def test_a_payment_that_came_late(self):
		request = frappe._dict(
			name=f"ZZ-{frappe.generate_hash(length=8)}",
			gateway="ZZ Pay",
			amount=12,
			currency_code="CHF",
			gateway_transaction_ref="ZZ-REF",
		)
		late_payments.notify_store_owners(self.quotation(), payment_request=request)
		self.assert_told()
		self.assertIn("ZZ-REF", self.sendmail.call_args.kwargs["message"])
		late_payments.notify_store_owners(self.quotation(), payment_request=request)
		self.assert_told()

	def test_a_payment_without_an_order_and_one_beyond_an_invoice(self):
		unplaced_payments.tell_the_shop(
			"ZZ-REQ-1", "Ten francs <b>too many</b>", subject="Payment beyond an invoice"
		)
		self.assert_told()
		sent = self.sendmail.call_args.kwargs
		self.assertEqual(sent["subject"], "Payment beyond an invoice")
		self.assertIn("&lt;b&gt;too many", sent["message"])

	def test_the_bell_of_a_payment_opens_what_was_paid(self):
		# The merchant's role does not open a payment request: the cart, the order or the invoice it paid, it does.
		name = frappe.db.get_value("Item Group", {}, "name")
		paid = frappe._dict(ref_doctype="Item Group", ref_docname=name)
		with patch.object(frappe.db, "get_value", return_value=paid):
			self.assertEqual(unplaced_payments.get_paid_document("ZZ-REQ-1"), ("Item Group", name))
		gone = ("Gateway Payment Request", "ZZ-REQ-1")
		self.assertEqual(unplaced_payments.get_paid_document("ZZ-REQ-1"), gone)

	def test_money_the_provider_sent_back(self):
		bridge.send_to_the_shop("Sent back <b>there</b>", "Sales Order", "ZZ-SO-1")
		self.assert_told()
		self.assertIn("&lt;b&gt;there", self.sendmail.call_args.kwargs["message"])

	def test_a_quote_asked_for_and_another_address_for_it(self):
		link = frappe.utils.get_url("/commera/quotes/ZZ-QTN-1")
		quote_requests.tell_the_shop(self.quotation())
		self.assert_told(link)
		message = self.sendmail.call_args.kwargs["message"]
		self.assertIn(link, message)
		self.assertNotIn("<b>Buyer", message)

		self.sendmail.reset_mock()
		self.bell.reset_mock()
		quote_requests.notify_owners(self.quotation(), "Another address", ["Line"], "Open the quote")
		self.assert_told(link)

	def test_a_return_rings_and_writes_to_nobody(self):
		order = frappe._dict(name="ZZ-SO-1", customer="ZZ", customer_name="ZZ Buyer")
		return_requests.tell_the_store(order, ["ZZ-RET-1"])
		self.assertEqual(self.bell.call_args.args[0], [self.merchant])
		self.assertEqual(self.bell.call_args.args[1]["document_name"], "ZZ-RET-1")
		self.sendmail.assert_not_called()


class TestAnOrderRingsTheBell(ShopNoticeCase):  # role-check: ok a job of the shop's service account rings
	def setUp(self):
		super().setUp()
		self.choose(FIRST)
		self.enterContext(patch.object(shop_notices, "get_people", return_value=[self.merchant]))
		self.order = make_store_order()

	def tell(self, **values):
		event = {"id": "ZZ", "name": "order_placed", "reference_doctype": "Sales Order", "data": {}}
		event |= {"reference_name": self.order.name, "created_at": now_datetime()} | values
		with as_plugin_user("commera"):
			order_notice.send(CommeraEvent(**event))

	def test_the_bell_says_who_ordered_and_for_how_much(self):
		self.tell()
		self.bell.assert_called_once()
		rung, notice = self.bell.call_args.args
		self.assertEqual(rung, [self.merchant])
		self.assertEqual((notice["document_type"], notice["document_name"]), ("Sales Order", self.order.name))
		self.assertEqual(notice["link"], frappe.utils.get_url(f"/commera/orders/{self.order.name}"))
		to_pay = self.order.rounded_total or self.order.grand_total
		for said in (self.order.name, self.order.customer_name, f"{to_pay:.2f}"):
			self.assertIn(said, notice["subject"])
		self.sendmail.assert_not_called()

	def test_an_event_that_comes_twice_rings_once(self):
		self.bell.side_effect = enqueue_create_notification
		self.tell()
		self.tell()
		told = {"document_name": self.order.name, "for_user": self.merchant}
		self.assertEqual(frappe.db.count("Notification Log", told), 1)

	def test_an_order_deleted_since_rings_nobody(self):
		self.tell(reference_name="ZZ No Such Order")
		self.tell(created_at=add_to_date(get_datetime(self.order.creation), minutes=-5))
		self.bell.assert_not_called()

	def test_every_order_is_told_and_no_webhook_holds_it_back(self):
		handler = "commera.order_notice.send"
		self.assertIn(handler, hooks.get_handlers("commera_events", "order_placed"))
		self.assertNotIn(handler, hooks.get_handlers("commera_events", "order_paid"))
		self.assertEqual(plugin_events.get_lane(handler), handler)


class TestTheLanguageOfANotice(ShopNoticeCase):  # role-check: ok a job tells, only its words are read
	"""A notice is written while a buyer pays, or in a job: its words are the team's all the same."""

	def setUp(self):
		super().setUp()
		self.enterContext(patch.object(shop_notices, "get_team_language", return_value="it"))
		self.enterContext(patch.object(shop_notices, "get_people", return_value=[self.merchant]))
		self.enterContext(patch.object(frappe.local, "lang", "de"))
		self.spoken = []
		self.bell.side_effect = lambda *args, **kwargs: self.spoken.append(frappe.local.lang)

	def test_each_notice_speaks_the_language_of_the_team(self):
		quotation = frappe.new_doc("Quotation", name="ZZ-QTN-1", customer_name="ZZ Buyer")
		order = frappe._dict(name="ZZ-SO-1", customer="ZZ", customer_name="ZZ Buyer")
		paid = frappe._dict(name=frappe.generate_hash(), gateway="ZZ Pay", amount=12, currency_code="CHF")
		with patch.object(quote_destination, "get_lines", return_value=["Street 1"]):
			for tell in (
				lambda: quote_requests.tell_the_shop(quotation),
				lambda: quote_destination.tell_the_shop(quotation, "ZZ", "Italy"),
				lambda: late_payments.notify_store_owners(quotation, payment_request=paid),
				lambda: unplaced_payments.tell_the_shop("ZZ-REQ-1", "Ten francs"),
				lambda: bridge.send_to_the_shop("Sent back", "Sales Order", "ZZ-SO-1"),
				lambda: return_requests.tell_the_store(order, ["ZZ-RET-1"]),
				lambda: order_notice.send(
					CommeraEvent(
						"ZZ", "order_placed", "Sales Order", make_store_order().name, {}, now_datetime()
					)
				),
			):
				self.spoken.clear()
				tell()
				self.assertEqual(self.spoken, ["it"])
				self.assertEqual(frappe.local.lang, "de")

	def test_the_reason_the_shop_reads_is_in_its_language_too(self):
		def refuse(*args):
			frappe.throw(frappe.local.lang)

		with patch.object(payment_request, "validate_charged_amount_matches_cart", refuse):
			self.assertEqual(payment_request.get_amount_mismatch(None, None), "it")

		def speak(*args, **kwargs):
			self.spoken.append(frappe.local.lang)

		paid = frappe._dict(name="ZZ-REQ-1", ref_docname="ZZ-SINV-1", gateway="ZZ Pay", currency_code="CHF")
		with patch.object(invoice_payments, "report_unplaced_payment", speak):
			invoice_payments.tell_about_a_payment_not_booked(paid, ValueError("closed"))
		with patch.object(invoice_payments, "tell_the_shop", speak):
			invoice = frappe._dict(name="ZZ-SINV-1", docstatus=1, add_comment=speak)
			invoice_payments.tell_about_an_advance(paid, invoice, 12)
		with patch.object(frappe.db, "get_value", speak):
			refunds.report_unbooked("ZZ-REF-1")
			bridge.report_refund("ZZ-INTENT-1")
		self.assertEqual(set(self.spoken), {"it"})
		self.assertEqual(len(self.spoken), 5)


class TestTheAddressesInTheSettings(ShopNoticeCase):
	def setUp(self):
		super().setUp()
		frappe.set_user(self.merchant)

	def test_the_merchant_chooses_the_addresses(self):
		self.assertEqual(notices_page.get_shop_notices(), {"addresses": "", "contact_address": CONTACT})

		saved = notices_page.save_shop_notices(" First@example.com;second@example.com\nfirst@example.com, ")
		self.assertEqual(saved["addresses"], "First@example.com, second@example.com")
		self.assertEqual(shop_notices.get_addresses(), ["First@example.com", SECOND])

		for refused in (f"{FIRST}, somebody", ", ".join(f"p{n}@example.com" for n in range(11))):
			self.assertRaises(frappe.ValidationError, notices_page.save_shop_notices, refused)
		self.assertEqual(
			notices_page.get_shop_notices()["addresses"], "First@example.com, second@example.com"
		)
		self.assertEqual(notices_page.save_shop_notices("")["addresses"], "")

	def test_nobody_else_chooses_them(self):
		for user in (self.clerk, "Guest"):
			frappe.set_user(user)
			self.assertRaises(frappe.PermissionError, notices_page.save_shop_notices, FIRST)
		frappe.set_user("Guest")
		self.assertRaises(frappe.PermissionError, notices_page.get_shop_notices)

	def test_they_are_set_on_their_own_page_alone(self):
		# The advanced settings write what they are given: a wrong address would pass there unseen.
		shown = [
			field["fieldname"] for group in get_advanced_settings()["groups"] for field in group["fields"]
		]
		self.assertTrue(shown)
		self.assertNotIn(shop_notices.NOTICES_FIELD, shown)
