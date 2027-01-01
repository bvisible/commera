# //// Neoffice — added file (no upstream equivalent)
"""What the money of a quote holds to: the address and the VAT it was made for, who finishes a payment, the prices a shop
hides. Played by the visitor who holds the link, the customer signed in, their colleague, and the merchant."""

import re
from unittest.mock import patch

import frappe
from frappe.utils import add_to_date, flt

from commera import guest_gates
from commera.api.admin import b2b as admin_b2b
from commera.api.storefront import quotes as quotes_api
from commera.api.storefront import wholesale as b2b_api
from commera.b2b import quote_print
from commera.b2b.quotes import list_buyer_quotes
from commera.checkout.addresses import get_guest_party
from commera.checkout.cod import COD_PAYMENT_MODE
from commera.checkout.payments import resolve_checkout_payment
from commera.customers.party import _create_party_for_user
from commera.emails import notifications
from commera.sdk import account as account_sdk
from commera.tests import test_cart_tax_rules, test_market_taxes
from commera.tests.test_quote_pages import QUOTE_PAGE, PageCase
from commera.tests.test_quote_requests import ADDRESS, QuoteRequestCase
from commera.webshop_catalog import shop_sheet

ABROAD = "Egypt"


class QuoteMoneyCase(QuoteRequestCase):
	def read(self, quotation, key=None, user="Guest"):
		with self.browser(user):
			return quotes_api.get_quote(quotation.name, key)

	def accept(self, quotation, key=None, user="Guest"):
		with self.browser(user):
			answer = quotes_api.accept_quote(quotation.name, key)
		quotation.reload()
		return answer

	def type_address(self, quotation, key, user="Guest", **values):
		with self.browser(user):
			answer = quotes_api.set_quote_address(quotation.name, ADDRESS | values, key=key)
		quotation.reload()
		return answer

	def pay_on_delivery(self, quotation, key=None, user="Guest", **values):
		with self.browser(user):
			b2b_api.start_quote_payment(quotation.name, COD_PAYMENT_MODE, key=key, **values)
		with self.browser(user):
			answer = resolve_checkout_payment(quotation.name, COD_PAYMENT_MODE)
		return frappe.get_doc("Sales Order", answer["order_name"])

	def ordered_before(self, country=ADDRESS["country"]) -> tuple[str, str]:
		"""They ordered once without an account: (that customer, the address of that order)."""
		customer, _contact = get_guest_party(self.email)
		address = self.make_address(customer, "Lou", "1 Earlier Road", billing=True, shipping=True)
		frappe.db.set_value("Address", address, "country", country)
		return customer, address

	def make_account(self) -> str:
		account = self.create_shopper()
		frappe.db.set_value("User", account, "email", self.email)
		return account


class TestTheAddressAQuoteWasMadeFor(QuoteMoneyCase):  # role-check: ok self.browser() is the buyer
	def test_a_quote_without_vat_for_abroad_is_not_moved_home(self):
		self.account = test_market_taxes.make_tax_account(self.company)
		home = test_market_taxes.MarketTaxTestCase.make_template(self, 15)
		abroad = test_market_taxes.MarketTaxTestCase.make_template(self, 0)
		make_tax_rule = test_cart_tax_rules.TestCartTaxRules.make_tax_rule
		make_tax_rule(self, home)
		make_tax_rule(self, abroad, shipping_country=ABROAD)
		_customer, address = self.ordered_before(ABROAD)
		quotation = self.ask()
		self.assertEqual(quotation.shipping_address_name, address)
		key = self.send(quotation)
		self.assertEqual(flt(quotation.total_taxes_and_charges), 0)

		answer = self.type_address(quotation, key)

		self.assertTrue(answer["checkout"]["asked_address"])
		self.assertEqual(quotation.shipping_address_name, address)

	def test_accepted_from_their_account_it_keeps_its_address_and_is_paid(self):
		account = self.make_account()
		customer = _create_party_for_user(account).name
		earlier, address = self.ordered_before()
		quotation = self.ask()
		self.assertNotEqual(earlier, customer)
		self.assertEqual((quotation.party_name, quotation.shipping_address_name), (earlier, address))
		self.send(quotation)

		checkout = self.accept(quotation, user=account)["checkout"]

		self.assertFalse(checkout.get("address_error"))
		self.assertFalse(checkout["needs_address"])
		order = self.pay_on_delivery(quotation, user=account)
		self.assertEqual((order.customer, order.shipping_address), (customer, quotation.shipping_address))
		self.assertIn("1 Earlier Road", order.shipping_address)

	def test_an_address_that_no_longer_serves_is_typed_again(self):
		_customer, address = self.ordered_before()
		quotation = self.ask()
		key = self.send(quotation)
		frappe.db.set_value("Address", address, "disabled", 1)

		checkout = self.read(quotation, key)["checkout"]

		self.assertFalse(checkout.get("address_error"))
		self.assertTrue(checkout["needs_address"] and checkout["types_address"])
		self.assertTrue(checkout["payment_methods"])
		self.type_address(quotation, key)
		order = self.pay_on_delivery(quotation, key)
		self.assertIn(ADDRESS["address_line1"], order.shipping_address)

	def test_the_address_of_an_earlier_order_may_be_changed_from_the_account(self):
		self.ordered_before()
		quotation = self.ask()
		self.send(quotation)
		account = self.make_account()

		self.assertTrue(self.accept(quotation, user=account)["checkout"]["types_address"])
		self.type_address(quotation, None, account)

		self.assertIn(ADDRESS["address_line1"], quotation.shipping_address)

	def test_a_corrected_address_leaves_the_book_but_never_one_they_saved(self):
		account = self.create_shopper()
		_create_party_for_user(account)
		quotation = self.ask(contact={"email": account})
		quotation.db_set("creation", add_to_date(None, hours=-1), update_modified=False)
		key = self.send(quotation)
		self.accept(quotation, key)
		self.type_address(quotation, key, address_line1="1 Mistyped Road")
		mistyped = quotation.shipping_address_name
		with self.browser(account):
			saved = account_sdk.save_address(ADDRESS | {"address_title": "Lou Berger"})["name"]
		self.type_address(quotation, key)
		self.assertFalse(frappe.db.exists("Address", mistyped))
		self.assertEqual(quotation.shipping_address_name, saved)

		self.type_address(quotation, key, address_line1="14 Model Street")

		self.assertTrue(frappe.db.exists("Address", saved))


class TestWhoFinishesAPayment(QuoteMoneyCase):  # role-check: ok self.browser() is the buyer
	def test_a_colleague_of_the_customer_pays_and_reads_the_order(self):
		buyer, colleague = self.create_shopper(), self.create_shopper()
		quotation = self.ask(buyer)
		customer = frappe.get_doc("Customer", quotation.party_name)
		customer.append("portal_users", {"user": colleague})
		customer.save()
		address = self.make_address(customer.name, "Dock", "2 Dock Road", billing=True, shipping=True)
		self.send(quotation)

		order = self.pay_on_delivery(
			quotation, user=colleague, billing_address=address, shipping_address=address
		)

		self.assertEqual(order.customer, customer.name)
		with self.browser(self.create_shopper(), {}), self.assertRaises(frappe.PermissionError):
			resolve_checkout_payment(quotation.name, COD_PAYMENT_MODE)


class TestThePricesAShopHides(QuoteMoneyCase):  # role-check: ok self.browser() is the buyer
	def setUp(self):
		super().setUp()
		self.hide(guest_gates.PRICES_NOBODY)

	def hide(self, who):
		self.set_settings(**{guest_gates.PRICES_SHOWN: who})
		guest_gates.reset()

	def print_page(self, quotation) -> str:
		pages = []
		with (
			patch(
				"frappe.utils.pdf.get_pdf", lambda html, *args, **kwargs: pages.append(html) or b"%PDF-1.4"
			),
			# ERPNext 16 prints a quotation by a format of the print builder, which draws the PDF itself.
			patch.object(frappe.get_meta("Quotation"), "default_print_format", None),
			patch.object(quote_print, "get_generators", return_value=["wkhtmltopdf"]),
		):
			quote_print.get_quote_pdf(quotation)
		return pages[0]

	def test_the_answer_tells_the_price_given_and_not_the_one_hidden(self):
		quotation = self.ask()
		self.send(quotation)  # 12 at 21, where the shop's own price is 24

		mail = next(mail for mail in self.mails if mail.email == "quote_ready")
		self.assertFalse(mail.args["order"]["line_items"][0]["was_amount"])
		html = notifications.render_customer_email(mail.email, mail.args | {"language": "en"})["html"]
		page = self.print_page(quotation)
		# what is read, not where a link goes: its key is drawn at random, and one of them held a « 288 »
		html, page = (re.sub(r'(?:href|src)="[^"]*"', "", text) for text in (html, page))
		for text, hidden in ((html, "288"), (page, "24.0"), (page, "288"), (page, "3.00")):
			with self.subTest(hidden=hidden):
				self.assertNotIn(hidden, text)
		self.assertIn("252", page)

	def test_the_order_made_from_it_does_not_tell_it_either(self):
		quotation = self.ask()
		key = self.send(quotation)
		self.type_address(quotation, key)

		order = self.pay_on_delivery(quotation, key)

		self.assertEqual((flt(order.items[0].rate), flt(order.items[0].price_list_rate)), (21, 21))
		self.assertEqual(flt(order.items[0].discount_amount), 0)

	def test_a_shop_that_tells_its_prices_shows_what_is_saved(self):
		self.hide(guest_gates.PRICES_EVERYONE)
		quotation = self.ask()
		self.send(quotation)
		self.assertEqual(flt(quotation.items[0].price_list_rate), 24)

	def test_signed_in_customers_who_read_the_prices_read_the_saving(self):
		self.hide(guest_gates.PRICES_SIGNED_IN)
		quotation = self.ask(self.create_shopper())
		self.send(quotation)
		self.assertEqual(flt(quotation.items[0].price_list_rate), 24)

	def test_the_list_of_the_account_names_no_total_before_the_answer(self):
		account = self.create_shopper()
		quotation = self.ask(account)
		with self.browser(account):
			(row,) = list_buyer_quotes()["quotes"]
		self.assertEqual((row["needs_price"], row["grand_total"]), (True, 0))
		self.send(quotation)
		with self.browser(account):
			(row,) = list_buyer_quotes()["quotes"]
		self.assertEqual((row["needs_price"], row["grand_total"]), (False, 252))


class TestWhatTheMerchantHasNotSentYet(QuoteMoneyCase):
	def read_both(self, account, quotation):
		detail = self.read(quotation, user=account)
		with self.browser(account):
			row = next(row for row in list_buyer_quotes()["quotes"] if row["name"] == quotation.name)
		return detail, row

	def test_prices_and_a_word_saved_for_later_stay_in_the_shop(self):
		account = self.create_shopper()
		quotation = self.ask(account)
		detail, row = self.read_both(account, quotation)
		self.assertEqual((detail["grand_total"], row["grand_total"]), (288, 288))  # as the shop shows it

		self.merchant()
		line = {"name": quotation.items[0].name, "qty": 12, "rate": 13}
		draft = admin_b2b.save_quote_pricing(quotation.name, items=[line], merchant_note="Ask the boss")
		self.assertEqual((draft["grand_total"], draft["merchant_note"]), (156, "Ask the boss"))

		detail, row = self.read_both(account, quotation)
		self.assertNotIn("156.0", frappe.as_json(detail))
		self.assertEqual((detail["merchant_note"], detail["needs_price"]), ("", True))
		self.assertEqual((row["grand_total"], row["needs_price"]), (0, True))

	def test_a_new_version_in_the_making_tells_nothing(self):
		account = self.create_shopper()
		quotation = self.ask(account)
		self.send(quotation)
		self.merchant()
		revised = frappe.get_doc("Quotation", admin_b2b.revise_quote(quotation.name)["name"])

		detail, row = self.read_both(account, revised)

		self.assertIsNone(detail["revision"])
		self.assertEqual((detail["grand_total"], row["grand_total"]), (0, 0))
		self.send(revised, rate=20)
		detail, _row = self.read_both(account, revised)
		self.assertEqual((detail["revision"]["old_total"], detail["grand_total"]), (252, 240))


class TestAnOrderNumber(QuoteMoneyCase):  # role-check: ok self.browser() is the buyer
	def test_a_person_is_not_asked_for_one_and_the_one_they_give_is_on_the_order(self):
		self.set_settings(b2b_require_po_number=1)
		first, second = self.ask(), self.ask()
		for quotation, given in ((first, None), (second, "REF-7")):
			key = self.send(quotation)
			self.type_address(quotation, key)
			with self.subTest(given=given):
				self.assertFalse(self.read(quotation, key)["require_po"])
				order = self.pay_on_delivery(quotation, key, po_no=given)
				self.assertEqual(order.po_no or None, given)


class TestAPriceNobodyGave(QuoteMoneyCase):
	def test_a_line_on_request_left_at_nothing_is_not_sold(self):
		shop_sheet.write_item(self.item, {"price_on_request": 1})
		quotation = self.ask()
		with patch(
			"commera.b2b.neo_quotes.validate_quote_prices"
		):  # sent from the desk, which asks for no price
			key = self.send(quotation, rate=0)

		with self.assertRaisesRegex(frappe.ValidationError, "price"):
			self.accept(quotation, key)
		self.assertEqual(quotation.quotation_to, "Lead")

	def test_nor_a_gift_card_without_its_amount(self):
		frappe.db.set_single_value("Commera Gift Card Settings", "gift_card_item", self.item)
		quotation = self.ask()
		with patch("commera.b2b.neo_quotes.validate_quote_prices"):  # sent from the desk
			key = self.send(quotation, rate=0)

		with self.assertRaisesRegex(frappe.ValidationError, "price"):
			self.accept(quotation, key)


class TestWhatIsAskedFor(QuoteMoneyCase):
	def test_a_line_that_is_no_line_and_a_quantity_out_of_reason_are_refused_in_words(self):
		for lines in (
			["x"],
			[None],
			[{"item_code": self.item, "qty": 10**9}],
			[{"item_code": self.item, "qty": "x"}],
		):
			with self.subTest(lines=lines), self.assertRaises(frappe.ValidationError):
				self.ask(lines=lines)
		self.assertEqual(flt(self.ask(lines=[{"item_code": self.item, "qty": 5000}]).items[0].qty), 5000)

	def test_a_number_that_exists_answers_like_one_that_does_not(self):
		quotation = self.ask()
		self.send(quotation)
		stranger = self.create_shopper()
		with self.browser(stranger):
			_create_party_for_user(stranger)
		for name in (quotation.name, "SAL-QTN-0000-00000"):
			with self.subTest(name=name), self.browser(stranger), self.assertRaises(frappe.PermissionError):
				quotes_api.get_quote(name)


class TestTheKeyInTheAddress(PageCase):
	def test_no_tracker_reads_the_address_that_opens_a_quote(self):
		settings = frappe.get_doc("Analytics Settings")
		settings.update({"enable_ga4": 1, "ga4_measurement_id": "G-ABCDE12345"}).save()
		self.addCleanup(frappe.clear_document_cache, "Analytics Settings", "Analytics Settings")
		account = self.create_shopper()
		theirs, visitors = self.ask(account), self.ask()
		self.send(theirs)
		key = self.send(visitors)

		by_link = self.read(QUOTE_PAGE, id=visitors.name, key=key)
		signed_in = self.read(QUOTE_PAGE, account, id=theirs.name)

		self.assertIn("G-ABCDE12345", signed_in)
		self.assertNotIn("G-ABCDE12345", by_link)
		self.assertIn('<meta name="referrer" content="strict-origin">', by_link)
