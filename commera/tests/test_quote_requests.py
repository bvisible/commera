# //// Neoffice — added file (no upstream equivalent)
"""Anybody asks for a quote and pays it by the link of its e-mail. Played by who does it: a visitor without an account,
a signed-in customer, a reseller, and the merchant (Commera Admin)."""

from contextlib import contextmanager
from io import BytesIO
from unittest.mock import Mock, patch

import frappe
from bwh_payments_core.connectors.stripe.stub import StubStripeClient
from frappe.auth import CookieManager
from frappe.email.doctype.email_account.email_account import EmailAccount
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, flt, getdate, nowdate
from frappe.www import printview
from pypdf import PdfWriter
from pypdf.actions import JavaScript
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from commera import guest_gates, neo_storefront_access, shop, shop_notices, side_jobs
from commera.api.admin import b2b as admin_b2b
from commera.api.storefront import quotes as quotes_api
from commera.api.storefront import wholesale as b2b_api
from commera.automation.actions import render_quote_reminder
from commera.b2b import (
	neo_quotes,
	quote_access,
	quote_party,
	quote_print,
	quote_request_page,
	quote_requests,
	quote_settings,
	quotes,
)
from commera.b2b.quote_reminders import get_reminder_block_reason
from commera.b2b.quotes import list_buyer_quotes
from commera.checkout.addresses import get_guest_party
from commera.checkout.cod import COD_PAYMENT_MODE
from commera.checkout.guest import GUEST_CART_COOKIE
from commera.checkout.payments import resolve_checkout_payment
from commera.commera_b2b.offline import ACCOUNT, TRANSFER
from commera.commera_payment_gateways import late_payments
from commera.commera_payment_gateways.doctype.gateway_payment_request.test_gateway_payment_request import (
	GATEWAY,
	configure_stripe_gateway,
)
from commera.customers.party import _create_party_for_user, get_party
from commera.emails import notifications
from commera.storefront import access as storefront_access
from commera.storefront.cache import bump_epochs
from commera.tests import test_b2b_quotes, test_cart_checkout
from commera.tests.shop_sheet_support import use_sheets
from commera.tests.test_admin_orders import ensure_fiscal_year
from commera.tests.test_guest_forms import theme_with
from commera.tests.test_order_access import make_staff_user
from commera.webshop_catalog import shop_sheet
from commera.webshop_catalog.fields import install_fields

TELL_THE_SHOP = quote_requests.tell_the_shop  # the cases replace it, see setUp
ADDRESS = {
	"first_name": "Lou",
	"last_name": "Berger",
	"address_line1": "12 Model Street",
	"city": "Riyadh",
	"country": test_cart_checkout.COUNTRY,
	"phone": "+966500000123",
}


def make_pdf(script: str | None = None) -> bytes:
	writer = PdfWriter()
	writer.add_blank_page(width=72, height=72)
	if script:
		writer.add_open_action(JavaScript(script))  # pypdf 7 took add_js away
	content = BytesIO()
	writer.write(content)
	return content.getvalue()


class QuoteRequestCase(IntegrationTestCase):
	create_shopper = test_cart_checkout.TestCartCheckout.create_shopper
	create_item = test_cart_checkout.TestCartCheckout.create_item
	publish_variant = test_b2b_quotes.TestB2BQuotes.publish_variant
	set_price = test_b2b_quotes.TestB2BQuotes.set_price
	make_address = test_b2b_quotes.TestB2BQuotes.make_address

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		use_sheets(cls)
		install_fields("shop_rules")
		settings = frappe.get_cached_doc("Commera Settings")
		cls.default_price_list = settings.get_default_price_list()
		cls.sale_price_list = settings.get_sale_price_list()
		cls.warehouse = settings.ecommerce_warehouse
		cls.company = settings.company or frappe.db.get_single_value("Global Defaults", "default_company")
		cls.currency = frappe.db.get_value("Price List", cls.default_price_list, "currency")
		ensure_fiscal_year()

	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")
		self.addCleanup(guest_gates.reset)
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(setattr, frappe.flags, "mute_emails", frappe.flags.mute_emails)
		frappe.flags.mute_emails = True
		guest_gates.reset()
		# Every case asks from one address: the limit by the hour is the subject of none of them.
		frappe.cache.delete_keys("rl:*127.0.0.1*")
		self.mails = []
		self.tell(notifications, "deliver_customer_email", self.keep_mail)
		# The ERP writes who printed a document, and commits: everything a case made would stay on the site.
		self.tell(printview, "make_access_log", lambda *args, **kwargs: None)
		self.told = []
		# The shop is where its buyers are: a quote for no address yet is priced for its own country.
		self.tell(neo_quotes, "get_store_country", lambda: ADDRESS["country"])
		self.tell(quote_requests, "tell_the_shop", lambda quotation: self.told.append(quotation.name))
		# No worker empties the queue of a bench under test: once it is full, the bell rings without a job.
		self.tell(side_jobs, "is_full", lambda queue: False)
		# The guard of a visitor's form lives in the theme: here it finds a person.
		self.guard = Mock(return_value=frappe._dict(repeated=False, reasons=[]))
		self.held = Mock()
		self.enterContext(theme_with(check_guest_form=self.guard, hold_guest_form=self.held))
		self.item = self.create_item(sale_rate=24.0, stock_qty=50.0)
		self.second_item = self.create_item(sale_rate=8.0, stock_qty=50.0)
		self.route = self.publish_variant(self.item)
		self.publish_variant(self.second_item)
		self.set_settings(
			b2b_enabled=0,
			custom_quote_requests=quote_requests.EVERYONE,
			custom_quote_validity_days=30,
			b2b_require_po_number=0,
			cod_enabled=1,
			cod_charge=0,
			storefront_published=1,
		)
		self.email = f"zz-lou-{frappe.generate_hash(length=8)}@example.com"
		self.cookies = {}
		for name in ("request", "request_ip", "cookie_manager"):
			if hasattr(frappe.local, name):
				self.addCleanup(setattr, frappe.local, name, getattr(frappe.local, name))
			else:
				self.addCleanup(lambda name=name: hasattr(frappe.local, name) and delattr(frappe.local, name))

	def tell(self, module, name, replacement):
		mock = patch.object(module, name, replacement)
		mock.start()
		self.addCleanup(mock.stop)

	def keep_mail(self, email, recipients, args, *rest, **kwargs):
		self.mails.append(frappe._dict(email=email, to=recipients, args=args))

	def set_settings(self, **values):
		frappe.db.set_single_value("Commera Settings", values)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	@contextmanager
	def browser(self, user="Guest", jar=None):
		"""One request of a browser with its cookies: what a method sets is sent back with the next one."""
		jar = self.cookies if jar is None else jar
		cookie = "; ".join(f"{name}={value}" for name, value in jar.items())
		before = frappe.session.user
		frappe.local.request = Request(
			EnvironBuilder(path="/api/method/x", headers={"Cookie": cookie} if cookie else {}).get_environ()
		)
		frappe.local.request_ip = "127.0.0.1"
		frappe.local.cookie_manager = CookieManager()
		frappe.set_user(user)
		try:
			yield
		finally:
			for name, value in frappe.local.cookie_manager.cookies.items():
				jar[name] = value["value"]
			frappe.set_user(before)

	def ask(self, user="Guest", **values):
		contact = {"full_name": "Lou Berger", "company": "Auberge Exemple", "email": self.email} | values.pop(
			"contact", {}
		)
		lines = values.pop("lines", [{"item_code": self.item, "qty": 12}])
		with self.browser(user):
			answer = quote_requests.submit_request(contact, lines=lines, **values)
		return frappe.get_doc("Quotation", answer["name"])

	def merchant(self):
		if not getattr(self, "staff", None):
			self.staff = make_staff_user("Commera Admin")
		frappe.set_user(self.staff)

	def give_role(self, role):
		frappe.set_user("Administrator")
		frappe.get_doc("User", self.staff).add_roles(role)
		self.merchant()

	def send(self, quotation, rate=21, **values):
		"""The merchant answers with one price for every line, and the visitor gets the e-mail."""
		self.merchant()
		admin_b2b.send_quote(
			quotation.name,
			items=[{"name": row.name, "qty": row.qty, "rate": rate} for row in quotation.items],
			**values,
		)
		frappe.set_user("Administrator")
		quotation.reload()
		return quotation.get(quote_access.KEY_FIELD)


class TestWhoAsksForAQuote(QuoteRequestCase):
	def test_a_visitor_nobody_knows_is_filed_as_a_lead(self):
		before = frappe.db.count("Customer")

		quotation = self.ask(note="Can you engrave our logo?", needed_by=add_days(nowdate(), 20))

		self.assertEqual(quotation.quotation_to, "Lead")
		lead = frappe.get_doc("Lead", quotation.party_name)
		self.assertEqual((lead.email_id, lead.company_name), (self.email, "Auberge Exemple"))
		self.assertEqual(lead.lead_name, "Lou Berger")
		self.assertEqual(frappe.db.count("Customer"), before)
		self.assertEqual(quotation.docstatus, 0)
		self.assertEqual(quotation.commera_b2b_quote_status, "Requested")
		self.assertEqual(quotation.contact_email, self.email)
		self.assertEqual(quotation.contact_display, "Lou Berger")
		self.assertEqual(quotation.customer_name, "Auberge Exemple")
		self.assertEqual(quotation.commera_b2b_buyer_note, "Can you engrave our logo?")
		self.assertFalse(quotation.commera_is_wholesale)
		self.assertEqual(flt(quotation.items[0].rate), 24.0)
		self.assertEqual(getdate(quotation.valid_till), getdate(add_days(nowdate(), 30)))
		self.assertEqual(self.told, [quotation.name])

	def test_asking_twice_keeps_one_lead(self):
		first, second = self.ask(), self.ask(contact={"email": self.email.upper()})

		self.assertEqual(first.party_name, second.party_name)
		self.assertNotEqual(first.name, second.name)

	def test_typing_the_address_of_an_account_reaches_nothing_of_it(self):
		account = self.create_shopper()
		customer = _create_party_for_user(account).name

		quotation = self.ask(contact={"email": account})

		self.assertEqual(quotation.quotation_to, "Lead")
		self.merchant()
		detail = admin_b2b.get_quote(quotation.name)
		self.assertEqual(detail["buyer"]["known_customer"]["name"], customer)

	def test_the_record_of_an_earlier_order_without_an_account_is_used_again(self):
		customer, _contact = get_guest_party(self.email)

		quotation = self.ask()

		self.assertEqual((quotation.quotation_to, quotation.party_name), ("Customer", customer))

	def test_a_signed_in_customer_asks_as_themself_whatever_they_type(self):
		account = self.create_shopper()

		quotation = self.ask(account, contact={"email": "somebody@example.com"})

		frappe.set_user(account)
		self.assertEqual((quotation.quotation_to, quotation.party_name), ("Customer", get_party().name))
		self.assertEqual(quotation.contact_email, account)
		self.assertFalse(quotation.commera_is_wholesale)
		self.assertEqual([row["name"] for row in list_buyer_quotes()["quotes"]], [quotation.name])

	def test_the_merchant_chooses_who_may_ask(self):
		self.set_settings(custom_quote_requests=quote_requests.NOBODY)
		with self.assertRaises(frappe.PermissionError):
			self.ask()
		self.set_settings(custom_quote_requests=quote_requests.WHOLESALE)
		with self.assertRaises(frappe.PermissionError):
			self.ask()
		with self.assertRaises(frappe.PermissionError):
			self.ask(self.create_shopper())

	def test_a_shop_that_never_chose_lets_everybody_ask(self):
		self.set_settings(custom_quote_requests=None)
		self.assertEqual(self.ask().quotation_to, "Lead")

	def test_a_catalogue_takes_no_request(self):
		with patch.object(guest_gates, "get_buying_mode", return_value="catalogue"):
			with self.assertRaises(frappe.PermissionError):
				self.ask()

	def test_the_name_and_a_real_address_are_asked(self):
		for contact in ({"full_name": " "}, {"email": ""}, {"email": "lou"}):
			with self.subTest(contact=contact), self.assertRaises(frappe.ValidationError):
				self.ask(contact=contact)

	def test_only_what_the_shop_sells_is_quoted(self):
		offline = self.create_item(sale_rate=10.0)
		with self.assertRaisesRegex(frappe.ValidationError, "not for sale"):
			self.ask(lines=[{"item_code": offline, "qty": 1}])

	def test_the_buyer_gets_a_copy(self):
		quotation = self.ask()

		copy = next(mail for mail in self.mails if mail.email == "quote_requested")
		self.assertEqual(copy.to, [self.email])
		self.assertNotIn(quote_access.KEY_FIELD, frappe.as_json(copy.args))
		self.assertEqual(copy.args["quote"]["display_id"], quotation.name.replace("SAL-QTN-", "Q-"))
		html = notifications.render_customer_email(copy.email, copy.args | {"language": "en"})["html"]
		self.assertIn("We reply within one working day.", html)
		self.assertNotIn("/account/quotes", html, "a visitor has no page to follow a request on")

	def test_the_shop_is_told_by_its_bell_and_by_an_email_that_open_the_quote(self):
		self.merchant()
		frappe.set_user("Administrator")
		quotation = self.ask(note="Can you <b>engrave</b> it?")
		link = f"/commera/quotes/{quotation.name}"
		with (
			patch.object(late_payments, "get_store_owners", return_value=[self.staff]),
			patch("commera.b2b.visitor_request.read_contact_address", return_value="shop@example.com"),
			patch.object(EmailAccount, "find_outgoing", return_value=True),
			patch.object(frappe, "sendmail") as sendmail,
			patch("commera.shop_notices.enqueue_create_notification") as bell,
			self.browser(),
		):
			TELL_THE_SHOP(quotation)

		self.assertEqual(bell.call_args.args[0], [self.staff])
		self.assertIn(link, bell.call_args.args[1]["link"])
		message = sendmail.call_args.kwargs["message"]
		self.assertIn(link, message)
		self.assertIn("&lt; b&gt;engrave", message)

	def test_the_email_goes_to_the_address_of_the_contact_form_not_to_each_account_that_runs_the_shop(self):
		self.merchant()
		frappe.set_user("Administrator")
		quotation = self.ask()
		frappe.db.set_single_value("Commera Settings", shop_notices.NOTICES_FIELD, None)
		for contact, expected in (("shop@example.com", ["shop@example.com"]), (None, None), ("shop", None)):
			with (
				self.subTest(contact=contact),
				patch.object(late_payments, "get_store_owners", return_value=[self.staff]),
				patch("commera.b2b.visitor_request.read_contact_address", return_value=contact),
				patch.object(EmailAccount, "find_outgoing", return_value=True),
				patch.object(frappe, "sendmail") as sendmail,
				patch("commera.shop_notices.enqueue_create_notification") as bell,
				self.browser(),
			):
				TELL_THE_SHOP(quotation)
				# Without an address no e-mail leaves: the bell alone tells the shop.
				written = [call.kwargs["recipients"] for call in sendmail.call_args_list]
				self.assertEqual(written, [expected] if expected else [])
				self.assertEqual(bell.call_args.args[0], [self.staff])

	def test_a_shop_that_cannot_be_told_keeps_the_request(self):
		with patch.object(
			quote_requests, "tell_the_shop", side_effect=frappe.OutgoingEmailError("no server")
		):
			quotation = self.ask()

		self.assertEqual(quotation.commera_b2b_quote_status, "Requested")


class TestWhatIsWritten(QuoteRequestCase):
	def test_nothing_of_it_is_lost_nor_escaped_twice(self):
		"""Frappe takes « <lou@…> » for a tag: it drops it, and stores the rest escaped, which every page escapes again."""
		typed = "Mouth <= 12 cm & engraved. Ask Lou <lou@example.test>, she is <b>in charge</b>"
		asked = "Mouth <= 12 cm & engraved. Ask Lou < lou@example.test>, she is < b>in charge< /b>"
		answered = asked.replace("Mouth", "Neck")
		quotation = self.ask(note=typed)
		key = self.send(quotation, merchant_note=typed.replace("Mouth", "Neck"))

		self.merchant()
		self.assertEqual(admin_b2b.get_quote(quotation.name)["buyer_note"], asked)
		with self.browser():
			detail = quotes_api.get_quote(quotation.name, key)
		self.assertEqual((detail["buyer_note"], detail["merchant_note"]), (asked, answered))
		written = {mail.email: mail.args for mail in self.mails}
		self.assertEqual(written["quote_ready"]["merchant_note"], answered)

	def test_its_length_is_the_one_typed(self):
		typed = "<a" * 1000
		quotation = self.ask(note=typed)
		self.assertEqual(quotation.commera_b2b_buyer_note, "< a" * 1000)
		self.send(quotation, merchant_note=typed)
		with self.assertRaisesRegex(frappe.ValidationError, "2,000"):
			self.ask(note=typed + "x")

	def test_it_starts_at_the_price_of_the_page_with_the_offers_of_the_erp_taken_off(self):
		group = frappe.db.get_value("Item", self.item, "item_group")
		rule = {"doctype": "Pricing Rule", "apply_on": "Item Group", "item_groups": [{"item_group": group}]}
		rule |= {
			"selling": 1,
			"currency": frappe.db.get_value("Price List", self.sale_price_list, "currency"),
		}
		share = {"price_or_product_discount": "Price", "rate_or_discount": "Discount Percentage"}
		given = {"price_or_product_discount": "Product", "same_item": 1, "free_qty": 1, "min_qty": 1}
		# ERPNext keeps one rule of two that do not say they add up
		share |= {"apply_multiple_pricing_rules": 1, "priority": "1"}
		given |= {"apply_multiple_pricing_rules": 1, "priority": "2"}
		frappe.db.set_value("Pricing Rule", {"disable": 0}, "disable", 1)
		for title, values in (("ZZ share", {**share, "discount_percentage": 25}), ("ZZ given", given)):
			frappe.get_doc({**rule, "title": title, **values}).insert(ignore_permissions=True)
		bump_epochs("prices", "discounts", immediate=True)

		with self.browser():
			self.assertEqual(quote_request_page.describe_product(self.item, 1)["rate"], 18)
		quotation = self.ask()

		[row] = quotation.items
		self.assertEqual((row.price_list_rate, row.rate, row.amount), (24, 18, 216))
		# from then on the price is the merchant's: no rule changes it when they save
		self.assertEqual((quotation.order_type, quotation.ignore_pricing_rule), ("Sales", 1))
		self.assertEqual((row.pricing_rules or "", quotation.pricing_rules), ("", []))
		row.qty = 3
		quotation.save(ignore_permissions=True)
		self.assertEqual(quotation.items[0].rate, 18)

	def test_a_visitor_is_quoted_as_the_customer_the_shop_will_make_of_them(self):
		club = {"doctype": "Customer Group", "customer_group_name": "ZZ Club of the shop"}
		club = frappe.get_doc(club).insert(ignore_permissions=True).name
		self.take_off(applicable_for="Customer Group", customer_group=club)
		for group, rate in ((None, 24), (club, 18)):
			with patch.object(shop, "get_new_account_group", return_value=group):
				with self.browser():
					self.assertEqual(quote_request_page.describe_product(self.item, 1)["rate"], rate)
				[row] = self.ask().items
				self.assertEqual(row.rate, rate)

	def test_the_margin_of_a_rule_is_not_added_to_the_price_the_merchant_writes(self):
		margin = {"discount_percentage": 0, "margin_type": "Amount", "margin_rate_or_amount": 5}
		self.take_off(**margin)
		quotation = self.ask()
		self.assertEqual(quotation.items[0].rate, 29)
		self.send(quotation, rate=20)
		self.assertEqual((quotation.items[0].rate, quotation.items[0].amount), (20, 240))

	def take_off(self, **values):
		"""25 % off the product, or what `values` say."""
		rule = {
			"doctype": "Pricing Rule",
			"title": "ZZ offer",
			"selling": 1,
			"price_or_product_discount": "Price",
		}
		rule |= {"rate_or_discount": "Discount Percentage", "discount_percentage": 25}
		rule |= {"items": [{"item_code": self.item}], **values}
		rule["currency"] = frappe.db.get_value("Price List", self.sale_price_list, "currency")
		frappe.db.set_value("Pricing Rule", {"disable": 0}, "disable", 1)
		frappe.get_doc(rule).insert(ignore_permissions=True)
		bump_epochs("prices", "discounts", immediate=True)

	def test_a_refusal_says_why_as_it_was_typed(self):
		quotation = self.ask()
		key = self.send(quotation)
		with self.browser():
			b2b_api.decline_quote(quotation.name, "Lead time > 3 weeks <sorry>", key=key)
		said = frappe.get_all(
			"Comment", {"reference_name": quotation.name, "comment_type": "Comment"}, pluck="content"
		)
		self.assertTrue(any("&lt; sorry&gt;" in text for text in said), said)


class TestAPriceOnRequest(QuoteRequestCase):
	def setUp(self):
		super().setUp()
		shop_sheet.write_item(self.item, {"price_on_request": 1})

	def test_the_price_the_shop_hides_is_told_to_nobody(self):
		quotation = self.ask()

		self.assertEqual(flt(quotation.items[0].rate), 0)
		self.assertEqual(flt(quotation.items[0].price_list_rate), 0)
		mail = next(mail for mail in self.mails if mail.email == "quote_requested")
		self.assertNotIn("24.0", frappe.as_json(mail.args))

	def test_a_rule_of_the_erp_does_not_say_it_either(self):
		rule = {"doctype": "Pricing Rule", "title": "ZZ price", "selling": 1, "rate_or_discount": "Rate"}
		rule |= {"price_or_product_discount": "Price", "rate": 19, "items": [{"item_code": self.item}]}
		rule["currency"] = frappe.db.get_value("Price List", self.sale_price_list, "currency")
		frappe.get_doc(rule).insert(ignore_permissions=True)

		[row] = self.ask().items

		self.assertEqual((flt(row.price_list_rate), flt(row.rate)), (0, 0))

	def test_the_merchant_reads_that_a_price_is_missing(self):
		quotation = self.ask()
		self.merchant()

		row = next(
			row for row in admin_b2b.get_quotes(page_length=100)["quotes"] if row["name"] == quotation.name
		)

		self.assertTrue(row["needs_price"])
		self.assertTrue(admin_b2b.get_quote(quotation.name)["needs_price"])
		with self.assertRaisesRegex(frappe.ValidationError, "above zero"):
			admin_b2b.send_quote(quotation.name)

	def test_a_gift_card_asked_for_without_an_amount_is_the_merchants_to_price(self):
		"""Its page has no amount to send, whatever its price list holds."""
		card = self.create_item(sale_rate=30.0, is_stock_item=0)
		self.publish_variant(card)
		settings = frappe.get_single("Commera Gift Card Settings")
		settings.update({"gift_card_item": card, "amounts": "50, 100"})
		settings.save(ignore_permissions=True)

		[row] = self.ask(lines=[{"item_code": card, "qty": 1}]).items
		self.assertEqual((flt(row.price_list_rate), flt(row.rate)), (0, 0))

		attributes = {"gift_card_amount": 100}
		[row] = self.ask(lines=[{"item_code": card, "qty": 1, "attributes": attributes}]).items
		self.assertEqual(flt(row.rate), 100)

	def test_once_priced_it_is_a_quote_like_another(self):
		quotation = self.ask()

		self.send(quotation, rate=19)

		self.assertEqual(flt(quotation.items[0].rate), 19)
		self.assertEqual(flt(quotation.total), 19 * 12)


class TestThePrintedQuote(QuoteRequestCase):
	def download(self, quotation, key=None, **browser):
		"""The ERP prints for real; only the last step, the page turned into a PDF, is not the subject."""
		pages = []

		def to_pdf(html, *args, **kwargs):
			pages.append(html)
			return b"%PDF-1.4 zz"

		self.addCleanup(setattr, frappe.local, "response", frappe.local.response)
		frappe.local.response = frappe._dict()
		with (
			patch("frappe.utils.pdf.get_pdf", to_pdf),
			# ERPNext 16 prints a quotation by a format of the print builder, which draws the PDF itself.
			patch.object(frappe.get_meta("Quotation"), "default_print_format", None),
			patch.object(quote_print, "get_generators", return_value=["wkhtmltopdf"]),
			self.browser(**browser),
		):
			quotes_api.download_quote(quotation.name, key)
		return pages[0], frappe.local.response

	def test_the_link_downloads_what_was_sent(self):
		quotation = self.ask()
		key = self.send(quotation)

		page, response = self.download(quotation, key)

		self.assertIn(quotation.name, page)
		self.assertIn("252", page)
		self.assertEqual((response.type, response.filename), ("pdf", f"{quotation.name}.pdf"))
		self.assertFalse(frappe.local.flags.ignore_print_permissions)

	def test_the_address_of_the_link_does_not_steer_the_print(self):
		quotation = self.ask()
		key = self.send(quotation)
		seen = []
		with (
			patch("frappe.get_print", lambda *args, **kwargs: seen.append(dict(frappe.form_dict)) or b"%PDF"),
			self.browser(),
		):
			frappe.local.form_dict = given = frappe._dict(settings='{"allow_print_for_draft": 1}', key=key)
			quotes_api.download_quote(quotation.name, key)
			self.assertIs(frappe.local.form_dict, given)
		self.assertEqual(seen, [{}])

	def test_nobody_else_downloads_it(self):
		quotation = self.ask()
		key = self.send(quotation)
		for user, given in (("Guest", None), ("Guest", key[:-1]), (self.create_shopper(), None)):
			with self.subTest(user=user, key=given), self.assertRaises(frappe.PermissionError):
				self.download(quotation, given, user=user, jar={})

	def test_a_request_the_shop_has_not_answered_has_no_print(self):
		account = self.create_shopper()
		quotation = self.ask(account)
		with self.assertRaisesRegex(frappe.ValidationError, "not ready"):
			self.download(quotation, user=account)

	def test_a_generator_that_fails_leaves_its_place_to_the_other(self):
		quotation = self.ask()
		self.send(quotation)
		asked = []

		def print_it(*args, pdf_generator=None, **kwargs):
			asked.append(pdf_generator)
			if pdf_generator == "chrome":
				raise RuntimeError("no browser here")
			return b"%PDF-1.4 zz"

		with (
			patch.object(quote_print, "get_generators", return_value=["chrome", "wkhtmltopdf"]),
			patch.object(frappe, "get_print", print_it),
		):
			self.assertEqual(quote_print.get_quote_pdf(quotation), b"%PDF-1.4 zz")
		self.assertEqual(asked, ["chrome", "wkhtmltopdf"])


class TestWhereTheMerchantFindsThem(QuoteRequestCase):
	def shows(self, **settings):
		self.set_settings(**settings)
		return quote_settings.shows_quotes()

	def test_the_menu_has_them_as_soon_as_somebody_may_ask(self):
		with patch.object(quote_settings, "has_quotes", return_value=False):
			self.assertTrue(self.shows(custom_quote_requests=quote_requests.EVERYONE, b2b_enabled=0))
			self.assertFalse(self.shows(custom_quote_requests=quote_requests.WHOLESALE, b2b_enabled=0))
			self.assertTrue(self.shows(custom_quote_requests=quote_requests.WHOLESALE, b2b_enabled=1))
			self.assertFalse(self.shows(custom_quote_requests=quote_requests.NOBODY, b2b_enabled=1))

	def test_requests_already_received_stay_there(self):
		self.ask()
		self.assertTrue(self.shows(custom_quote_requests=quote_requests.NOBODY))


class TestAShopThatSellsOnQuotes(QuoteRequestCase):
	"""« Quote requests »: the cart stays, it is the request; nothing is paid with it."""

	def setUp(self):
		super().setUp()
		buying = patch.object(shop, "get_buying_mode", return_value=shop.QUOTE)
		buying.start()
		self.addCleanup(buying.stop)

	def call(self, method, user="Guest", **form):
		"""What the shop's door answers to this browser, then the method itself."""
		with self.browser(user):
			frappe.local.form_dict = frappe._dict(form)
			with patch.object(neo_storefront_access, "get_api_method", return_value=f"commera.{method}"):
				neo_storefront_access.guard_api_request()
			return frappe.get_attr(f"commera.{method}")(**form)

	def on_request(self):
		item = self.create_item(sale_rate=None, stock_qty=5.0)
		shop_sheet.write_item(item, {"price_on_request": 1})
		self.publish_variant(item)
		return item

	def test_the_cart_is_asked_for_and_emptied(self):
		"""More than the 50 in stock, and a product without a price."""
		asked = self.on_request()
		self.call("api.storefront.cart.add_lines", lines=[{"item_code": self.item, "qty": 80}])
		cart = self.call("api.storefront.cart.add_lines", lines=[{"item_code": asked, "qty": 1}])
		self.assertEqual({line["item_code"]: line.get("on_request") for line in cart["lines"]}[asked], True)

		quotation = self.ask(lines=None)

		rates = {row.item_code: (row.qty, row.rate) for row in quotation.items}
		self.assertEqual(rates, {self.item: (80, 24), asked: (1, 0)})
		self.assertEqual(quotation.get(quote_party.SOURCE_FIELD), "Cart")
		self.assertFalse((self.call("api.storefront.cart.get_cart") or {}).get("lines"))
		counted = {"quotation": quotation.name, "checked_out": 1}
		self.assertTrue(
			frappe.db.exists("Commera Cart Record", counted), "the report of the carts leads to it"
		)

	def test_nothing_is_paid_there(self):
		self.call("api.storefront.cart.add_lines", lines=[{"item_code": self.item, "qty": 1}])
		for method in ("api.storefront.cart.get_checkout_url", "api.storefront.checkout.get"):
			with self.subTest(method=method), self.assertRaises(frappe.PermissionError):
				self.call(method)

	def test_without_quotes_the_cart_closes(self):
		self.set_settings(custom_quote_requests=quote_requests.NOBODY)
		with self.assertRaises(frappe.PermissionError):
			self.call("api.storefront.cart.add_lines", lines=[{"item_code": self.item, "qty": 1}])

	def test_the_quote_itself_is_paid_there(self):
		quotation = self.ask()
		key = self.send(quotation)
		self.assertTrue(
			self.call("api.storefront.quotes.get_quote", quote_name=quotation.name, key=key)["can_pay"]
		)
		confirm = "commera.api.storefront.browser_checkout.confirm_payment"
		with self.browser(), patch.object(neo_storefront_access, "get_api_method", return_value=confirm):
			frappe.local.form_dict = frappe._dict(reference_id=quotation.name)
			neo_storefront_access.guard_api_request()
			frappe.local.form_dict = frappe._dict(reference_id="another")
			self.assertRaises(frappe.PermissionError, neo_storefront_access.guard_api_request)


class TestTheFile(QuoteRequestCase):
	def test_it_is_private_and_on_the_quote(self):
		quotation = self.ask(attachment=("logo.pdf", make_pdf()))

		file = frappe.get_doc(
			"File", {"attached_to_doctype": "Quotation", "attached_to_name": quotation.name}
		)
		self.assertTrue(file.is_private)
		self.assertEqual(file.file_name, "logo.pdf")
		self.merchant()
		shown = admin_b2b.get_quote(quotation.name)["attachments"]
		self.assertEqual([row["name"] for row in shown], ["logo.pdf"])
		self.assertTrue(file.is_downloadable(), "the merchant could not open it")

	def test_a_pdf_cut_short_or_with_a_script_is_refused(self):
		for name, content in (("cut", b"%PDF-1.4 zz"), ("script", make_pdf(script="app.alert(1)"))):
			with self.subTest(name=name), self.assertRaisesRegex(frappe.ValidationError, "file"):
				self.ask(attachment=("logo.pdf", content))

	def test_a_page_a_script_or_a_drawing_with_code_is_refused(self):
		for name in ("page.html", "logo.svg", "run.js", "noextension"):
			with self.subTest(name=name), self.assertRaisesRegex(frappe.ValidationError, "file"):
				self.ask(attachment=(name, b"<script>1</script>"))

	def test_a_file_named_like_a_picture_must_be_one(self):
		with self.assertRaisesRegex(frappe.ValidationError, "file"):
			self.ask(attachment=("logo.png", b"<html><script>1</script></html>"))

	def test_a_file_too_large_is_refused(self):
		with patch.object(quote_requests, "MAX_FILE_BYTES", 10):
			with self.assertRaisesRegex(frappe.ValidationError, "file"):
				self.ask(attachment=("logo.pdf", b"%PDF-1.4 zz zz zz"))


class TestTheLinkOfTheEmail(QuoteRequestCase):
	def test_no_key_leaves_before_the_merchant_answers(self):
		self.assertFalse(self.ask().get(quote_access.KEY_FIELD))

	def test_the_email_carries_the_link_that_opens_the_quote(self):
		quotation = self.ask()
		key = self.send(quotation)

		mail = next(mail for mail in self.mails if mail.email == "quote_ready")
		self.assertEqual(mail.to, [self.email])
		self.assertIn(f"key={key}", mail.args["quote_url"])
		with self.browser():
			detail = quotes_api.get_quote(quotation.name, key)
		self.assertEqual(detail["status"], "Quoted")
		self.assertTrue(detail["can_pay"])
		html = notifications.render_customer_email(mail.email, mail.args | {"language": "en"})["html"]
		self.assertIn(key, html)
		self.assertIn("12 \u00d7", html)

	def test_the_reminder_leads_to_it_too(self):
		quotation = self.ask()
		self.assertIn("no longer open", get_reminder_block_reason(quotation))
		key = self.send(quotation)

		self.assertIsNone(get_reminder_block_reason(quotation))
		_template, args = render_quote_reminder(quotation, {"subject": "zz"}, {}, {})
		self.assertIn(f"key={key}", args["args"]["button_url"])
		self.set_settings(custom_quote_requests=quote_requests.NOBODY)
		self.assertIn("turned off", get_reminder_block_reason(quotation))

	def test_nothing_else_opens_it(self):
		quotation = self.ask()
		key = self.send(quotation)
		stranger = self.create_shopper()

		for user, given in (
			("Guest", None),
			("Guest", ""),
			("Guest", key[:-1] + ("0" if key[-1] != "0" else "1")),
			(stranger, None),
		):
			with (
				self.subTest(user=user, given=given),
				self.browser(user, {}),
				self.assertRaises(frappe.PermissionError),
			):
				quotes_api.get_quote(quotation.name, given)

	def test_it_stops_some_days_after_the_quote_expired(self):
		quotation = self.ask()
		key = self.send(quotation)
		self.set_settings(guest_order_link_days=5)
		for days_ago, opens in ((3, True), (6, False)):
			quotation.db_set("valid_till", add_days(nowdate(), -days_ago))
			with self.subTest(days_ago=days_ago), self.browser(jar={}):
				self.assertEqual(quote_access.opens_with(quotation, key), opens)

	def test_a_quote_past_its_date_is_read_and_not_paid(self):
		quotation = self.ask()
		key = self.send(quotation)
		quotation.db_set("valid_till", add_days(nowdate(), -1))
		with self.browser():
			self.assertFalse(quotes_api.get_quote(quotation.name, key)["can_pay"])
			with self.assertRaisesRegex(frappe.ValidationError, "expired"):
				quotes_api.accept_quote(quotation.name, key)

	def test_the_old_link_leads_to_the_new_version(self):
		quotation = self.ask()
		old_key = self.send(quotation)
		self.merchant()
		revised = admin_b2b.revise_quote(quotation.name)["name"]
		with self.browser():
			waiting = quotes_api.get_quote(quotation.name, old_key)["latest_quote"]
		self.assertFalse(waiting["ready"])
		self.assertFalse(waiting.get("link"))

		new_key = self.send(frappe.get_doc("Quotation", revised), rate=20)

		self.assertNotEqual(new_key, old_key)
		with self.browser():
			latest = quotes_api.get_quote(quotation.name, old_key)["latest_quote"]
			self.assertIn(f"key={new_key}", latest["link"])
			with self.assertRaises(frappe.PermissionError):
				quotes_api.get_quote(revised, old_key)

	def test_an_account_made_with_the_address_finds_the_quote(self):
		quotation = self.ask()
		self.send(quotation)
		account = self.create_shopper()
		frappe.db.set_value("User", account, "email", self.email)

		with self.browser(account, {}):
			self.assertEqual([row["name"] for row in list_buyer_quotes()["quotes"]], [quotation.name])
			self.assertTrue(quotes_api.get_quote(quotation.name)["can_pay"])

	def test_it_is_declined_by_the_link(self):
		quotation = self.ask()
		key = self.send(quotation)
		with self.browser(jar={}), self.assertRaises(frappe.PermissionError):
			b2b_api.decline_quote(quotation.name, "Too expensive")
		with self.browser():
			b2b_api.decline_quote(quotation.name, "Too expensive", key=key)
		self.assertEqual(
			frappe.db.get_value("Quotation", quotation.name, "commera_b2b_quote_status"), "Declined"
		)


class TestALeadBecomesACustomer(QuoteRequestCase):
	def accept(self, quotation, key, user="Guest"):
		with self.browser(user):
			answer = quotes_api.accept_quote(quotation.name, key)
		quotation.reload()
		return answer

	def test_when_the_quote_is_accepted(self):
		quotation = self.ask(contact={"phone": "+41 79 000 00 00"})
		lead = quotation.party_name
		key = self.send(quotation)
		self.assertFalse(frappe.db.exists("Customer", {"lead_name": lead}))

		self.accept(quotation, key)

		self.assertEqual(quotation.quotation_to, "Customer")
		customer = frappe.get_doc("Customer", quotation.party_name)
		self.assertEqual((customer.customer_name, customer.lead_name), ("Auberge Exemple", lead))
		self.assertEqual(customer.customer_type, "Company")
		self.assertTrue(customer.customer_group)
		self.assertEqual(frappe.db.get_value("Lead", lead, "status"), "Converted")
		self.assertEqual(quotation.get(quote_party.LEAD_FIELD), lead)
		self.assertTrue(
			frappe.get_doc("Contact", quotation.contact_person).has_link("Customer", customer.name)
		)
		self.assertEqual(frappe.db.get_value("Contact", quotation.contact_person, "email_id"), self.email)

	def test_accepting_twice_makes_one_customer(self):
		quotation = self.ask()
		key = self.send(quotation)
		self.accept(quotation, key)
		first = quotation.party_name
		self.accept(quotation, key)

		self.assertEqual(quotation.party_name, first)
		self.assertEqual(frappe.db.count("Customer", {"customer_name": "Auberge Exemple", "name": first}), 1)

	def test_a_second_quote_goes_to_the_same_customer(self):
		first, second = self.ask(), self.ask()
		first_key, second_key = self.send(first), self.send(second)
		self.accept(first, first_key)
		self.accept(second, second_key)

		self.assertEqual(second.party_name, first.party_name)

	def test_a_customer_who_has_the_address_already_is_not_made_again(self):
		account = self.create_shopper()
		customer = _create_party_for_user(account).name
		quotation = self.ask(contact={"email": account})
		key = self.send(quotation)

		self.accept(quotation, key)

		self.assertEqual(quotation.party_name, customer)

	def test_their_saved_addresses_stay_out_of_sight(self):
		account = self.create_shopper()
		customer = _create_party_for_user(account).name
		saved = self.make_address(customer, "Home", "7 Secret Road", billing=True, shipping=True)
		quotation = self.ask(contact={"email": account})
		key = self.send(quotation)

		answer = self.accept(quotation, key)

		self.assertNotIn("Secret", frappe.as_json(answer))
		self.assertTrue(answer["checkout"]["needs_address"])
		self.assertFalse(answer["checkout"]["saved_addresses"])
		with self.browser(), self.assertRaises(frappe.PermissionError):
			b2b_api.start_quote_payment(
				quotation.name, COD_PAYMENT_MODE, billing_address=saved, shipping_address=saved, key=key
			)

	def test_signed_in_with_the_address_it_is_their_own_customer(self):
		quotation = self.ask()
		key = self.send(quotation)
		account = self.create_shopper()
		frappe.db.set_value("User", account, "email", self.email)

		self.accept(quotation, key, account)

		frappe.set_user(account)
		self.assertEqual(quotation.party_name, get_party().name)

	def test_nothing_is_accepted_without_the_key(self):
		quotation = self.ask()
		self.send(quotation)
		with self.browser(), self.assertRaises(frappe.PermissionError):
			quotes_api.accept_quote(quotation.name, "x" * 32)
		self.assertEqual(frappe.db.get_value("Quotation", quotation.name, "quotation_to"), "Lead")


class TestTheCrm(QuoteRequestCase):
	"""With Frappe CRM the person is a lead there too; without it, ERPNext's lead is the one the merchant opens."""

	def test_without_the_crm_the_merchant_opens_the_lead_of_the_erp(self):
		with patch.object(quote_party, "crm_installed", return_value=False):
			quotation = self.ask()
			self.merchant()
			unread = admin_b2b.get_quote(quotation.name)["buyer"]["lead"]
			self.give_role("Sales User")
			lead = admin_b2b.get_quote(quotation.name)["buyer"]["lead"]

		self.assertEqual(lead["title"], "Lou Berger, Auberge Exemple")
		self.assertEqual(lead["link"], f"/app/lead/{quotation.party_name}")
		self.assertEqual(unread, {**lead, "link": None}, "a link to a page that refuses them")

	def test_with_the_crm_the_merchant_opens_its_lead(self):
		if "crm" not in frappe.get_installed_apps():
			self.skipTest("Frappe CRM is not installed here")
		quotation = self.ask()
		again = self.ask()
		name = quotation.get(quote_party.CRM_LEAD_FIELD)

		self.assertEqual(
			frappe.db.get_value("CRM Lead", name, ["email", "organization"]), (self.email, "Auberge Exemple")
		)
		self.assertEqual(again.get(quote_party.CRM_LEAD_FIELD), name)
		self.merchant()
		self.give_role("Sales Manager")
		self.assertEqual(admin_b2b.get_quote(quotation.name)["buyer"]["lead"]["link"], f"/crm/leads/{name}")

	def test_a_crm_that_refuses_never_costs_the_request(self):
		with (
			patch.object(quote_party, "crm_installed", return_value=True),
			patch.object(quote_party, "make_crm_lead", side_effect=frappe.ValidationError("no")),
		):
			quotation = self.ask()

		self.assertEqual(quotation.quotation_to, "Lead")
		self.assertFalse(quotation.get(quote_party.CRM_LEAD_FIELD))


class TestAQuotePaidByItsLink(QuoteRequestCase):
	def setUp(self):
		super().setUp()
		StubStripeClient.reset()
		configure_stripe_gateway()
		if not frappe.db.exists("Mode of Payment", GATEWAY):
			cash = frappe.get_cached_value("Company", self.company, "default_cash_account")
			frappe.get_doc(
				{
					"doctype": "Mode of Payment",
					"mode_of_payment": GATEWAY,
					"enabled": 1,
					"type": "Bank",
					"accounts": [{"company": self.company, "default_account": cash}],
				}
			).insert(ignore_permissions=True)
		self.quotation = self.ask()
		self.key = self.send(self.quotation, shipping_charge=18)
		with self.browser():
			quotes_api.accept_quote(self.quotation.name, self.key)
			self.checkout = quotes_api.set_quote_address(self.quotation.name, ADDRESS, key=self.key)[
				"checkout"
			]
		self.quotation.reload()

	def start(self, mode, jar=None, **values):
		with self.browser(jar=jar):
			return b2b_api.start_quote_payment(self.quotation.name, mode, key=self.key, **values)

	def test_the_address_typed_is_the_customers_and_on_the_quote(self):
		address = frappe.get_doc("Address", self.quotation.shipping_address_name)
		self.assertTrue(address.has_link("Customer", self.quotation.party_name))
		self.assertEqual(self.quotation.customer_address, address.name)
		self.assertFalse(self.checkout["needs_address"])

	def test_a_mistyped_address_is_typed_again(self):
		with self.browser():
			quotes_api.set_quote_address(
				self.quotation.name, ADDRESS | {"address_line1": "14 Model Street"}, key=self.key
			)
		self.quotation.reload()
		self.assertIn("14 Model Street", self.quotation.shipping_address)

	def test_one_typed_again_stays_where_the_office_tied_it_to_somebody_else(self):
		typed, theirs = self.quotation.shipping_address_name, frappe.db.get_value("Company", {}, "name")
		row = {"doctype": "Dynamic Link", "parenttype": "Address", "parentfield": "links", "parent": typed}
		frappe.get_doc({**row, "link_doctype": "Company", "link_name": theirs, "idx": 2}).db_insert()
		with self.browser():
			quotes_api.set_quote_address(
				self.quotation.name, ADDRESS | {"address_line1": "14 Model Street"}, key=self.key
			)
		self.quotation.reload()
		self.assertNotEqual(self.quotation.shipping_address_name, typed)
		self.assertTrue(frappe.db.exists("Address", typed))

	def test_paid_by_card_it_is_an_order_of_the_new_customer(self):
		expected = 21 * 12 + 18
		started = self.start(GATEWAY, expected_total=expected)
		request = frappe.get_doc("Gateway Payment Request", started["reference_id"])
		self.assertEqual(flt(request.amount), expected)
		self.assertEqual(request.customer_email, self.email)

		request.status = "Paid"
		request.save(ignore_permissions=True)

		self.quotation.reload()
		order = frappe.get_doc("Sales Order", self.quotation.commera_b2b_sales_order)
		self.assertEqual(order.customer, self.quotation.party_name)
		self.assertEqual(flt(order.grand_total), expected)
		self.assertEqual(order.contact_email, self.email)
		self.assertFalse(order.commera_is_wholesale)
		self.assertEqual(self.quotation.commera_b2b_quote_status, "Accepted")
		with self.browser():
			answer = resolve_checkout_payment(request.name)
		self.assertEqual((answer["status"], answer["order_name"]), ("Paid", order.name))
		self.assertIn("key=", answer["order_link"])

	def test_the_confirmation_answers_the_browser_that_paid_alone(self):
		started = self.start(GATEWAY)
		for user in ("Guest", self.create_shopper()):
			with self.subTest(user=user), self.browser(user, {}), self.assertRaises(frappe.PermissionError):
				resolve_checkout_payment(started["reference_id"])

	def test_paid_on_delivery(self):
		self.start(COD_PAYMENT_MODE)
		with self.browser():
			answer = resolve_checkout_payment(self.quotation.name, COD_PAYMENT_MODE)
		order = frappe.get_doc("Sales Order", answer["order_name"])
		self.assertEqual((order.customer, flt(order.grand_total)), (self.quotation.party_name, 21 * 12 + 18))

	def test_a_link_never_buys_on_an_invoice(self):
		self.assertNotIn(ACCOUNT, [row["id"] for row in self.checkout["payment_methods"]])

	def test_a_total_that_moved_is_refused(self):
		with self.assertRaisesRegex(frappe.ValidationError, "quote total"):
			self.start(GATEWAY, expected_total=1)

	def test_without_the_key_nothing_is_paid(self):
		with self.browser(jar={}), self.assertRaises(frappe.PermissionError):
			b2b_api.start_quote_payment(self.quotation.name, GATEWAY)

	def test_the_shop_sold_the_last_ones_meanwhile_the_offer_stands(self):
		frappe.db.set_value("Bin", {"item_code": self.item, "warehouse": self.warehouse}, "actual_qty", 0)
		self.assertTrue(self.start(GATEWAY)["order_url"])

	def test_the_account_made_afterwards_finds_the_order(self):
		self.start(COD_PAYMENT_MODE)
		with self.browser():
			answer = resolve_checkout_payment(self.quotation.name, COD_PAYMENT_MODE)
		account = self.create_shopper()
		frappe.db.set_value("User", account, "email", self.email)
		from commera.orders.access import OWNER_ACCESS, get_order_access

		with self.browser(account, {}):
			self.assertEqual(get_order_access(answer["order_name"]), OWNER_ACCESS)
