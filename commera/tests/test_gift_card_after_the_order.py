# //// Neoffice — added file (no upstream equivalent). What the buyer of a gift card finds once it is paid.
"""The cards of an order with their codes, for who may read them; the sheet to print, by its own address; the e-mail."""

from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import frappe
from erpnext.selling.doctype.sales_order.sales_order import make_sales_invoice
from frappe.utils.data import add_days, flt, today

from commera import storefront_access
from commera.api.admin import customer_emails
from commera.commera_loyalty import account, emails
from commera.commera_loyalty.sales import VALUE
from commera.notifications import render_customer_email
from commera.order_access import set_order_access_key
from commera.sdk.account import get_order
from commera.tests import test_payment_hooks as hooks
from commera.tests.test_gift_card_account import render_account_page
from commera.tests.test_gift_card_sales import CARD_ITEM, GiftCardSaleCase
from commera.tests.test_offline_payments import make_staff

SHEET = "pages/account/orders/gift_card.html"


class TestTheCardsOfAnOrder(GiftCardSaleCase):
	def setUp(self):
		super().setUp()
		self.buyer = f"zz_buyer_{frappe.generate_hash(length=8)}@example.com"
		frappe.set_user("Administrator")

	def order(self, *amounts):
		row = {"item_code": CARD_ITEM, "qty": 1, "delivery_date": add_days(today(), 1)}
		order = frappe.get_doc(
			{
				"doctype": "Sales Order",
				"company": hooks.COMPANY,
				"customer": self.customer,
				"order_type": "Shopping Cart",
				"contact_email": self.buyer,
				"items": [
					{**row, "rate": a, "custom_line_attributes": frappe.as_json({"gift_card_amount": str(a)})}
					for a in amounts
				],
			}
		)
		frappe.set_user(make_staff())
		order.insert()
		order.submit()
		frappe.set_user("Administrator")
		set_order_access_key(order)
		return order

	def pay_order(self, order, *others):
		"""The shop bills its order, others on the same invoice, and records the money."""
		frappe.set_user(make_staff())
		invoice = make_sales_invoice(order.name)
		for other in others:
			make_sales_invoice(other.name, invoice)
		invoice.insert()
		invoice.submit()
		self.pay(invoice)
		frappe.set_user("Administrator")
		return invoice

	def read(self, order, user="Guest", key=True):
		frappe.set_user(user)
		try:
			return get_order(order.name, order.custom_order_access_key if key else None)
		finally:
			frappe.set_user("Administrator")

	def print_page(self, **asked):
		frappe.set_user("Guest")
		try:
			return render_account_page(SHEET, "/account/orders/gift-card", **asked)
		finally:
			frappe.set_user("Administrator")

	def test_the_order_waits_for_its_cards_then_shows_each_one(self):
		order = self.order(50, 100)
		waiting = self.read(order)
		self.assertEqual((waiting["gift_cards"], waiting["gift_cards_due"]), ([], True))
		self.pay_order(order)
		paid = self.read(order)
		codes = frappe.get_all("Coupon Code", {"customer": self.customer}, pluck="coupon_code")
		self.assertEqual({card["code"] for card in paid["gift_cards"]}, set(codes))
		self.assertEqual(len(codes), 2)
		self.assertFalse(paid["gift_cards_due"])
		self.assertIn(self.buyer, paid["gift_cards"][0]["about"])

	def test_nobody_reads_the_codes_without_the_right_to_the_order(self):
		order = self.order(50)
		self.pay_order(order)
		with self.assertRaises(frappe.PermissionError):
			self.read(order, key=False)
		with (
			patch("commera.sdk.account.get_order_access", return_value="limited"),
			patch("commera.sdk.account.LIMITED_ACCESS", "limited"),
			patch("commera.sdk.account.validate_document_access"),
		):
			old_link = self.read(order)
		self.assertEqual(old_link["gift_cards"], [])

	def test_the_shops_staff_opens_the_order_without_the_codes(self):
		order = self.order(50)
		self.pay_order(order)
		staff = make_staff()
		frappe.db.set_value("Sales Order", order.name, "owner", "Guest")  # placed in the shop
		self.assertEqual(self.read(order, user=staff, key=False)["gift_cards"], [])
		frappe.db.set_value("Sales Order", order.name, "owner", staff)
		typed = self.read(order, user=staff, key=False)
		self.assertEqual((typed["gift_cards"], typed["loyalty"]), ([], None))

	def test_one_invoice_for_two_orders_gives_each_its_own_card(self):
		first, second = self.order(50), self.order(100)
		self.pay_order(first, second)
		worths = [
			[frappe.db.get_value("Coupon Code", name, VALUE) for name in account.get_sold_cards(order.name)]
			for order in (first, second)
		]
		self.assertEqual(worths, [[50], [100]])

	def test_the_line_of_an_order_says_what_the_card_holds(self):
		order = self.order(100)
		self.pay_order(order)
		card = frappe.db.get_value("Coupon Code", {"customer": self.customer}, VALUE)
		self.assertEqual(self.read(order)["items"][0]["gift_card_worth"], card)

	def test_an_order_without_a_card_says_nothing_about_cards(self):
		with patch.object(account, "get_sold_cards", return_value=[]):
			self.assertEqual(account.get_order_cards("SO-ZZ"), [])
		self.assertFalse(
			account.is_waiting_for_cards({"items": [{}], "is_cancelled": False, "name": "SO-ZZ"})
		)

	def test_the_sheet_opens_by_its_own_address_and_no_other(self):
		order = self.order(50, 100)
		self.pay_order(order)
		cards = self.read(order)["gift_cards"]
		asked = {name: value[0] for name, value in parse_qs(urlsplit(cards[0]["print_url"]).query).items()}
		self.assertNotIn(cards[0]["code"], cards[0]["print_url"])
		self.assertNotIn(order.custom_order_access_key, cards[0]["print_url"], "the order stays closed")
		html = self.print_page(**asked)
		self.assertIn(cards[0]["code"], html)
		self.assertNotIn(cards[1]["code"], html)
		other = parse_qs(urlsplit(cards[1]["print_url"]).query)["card"][0]
		for changed in ({"card": other}, {"signature": ""}, {"card": ""}, {"card": "0"}):
			with self.subTest(changed=changed):
				page = self.print_page(**{**asked, **changed})
				self.assertNotIn('class="sheet"', page)
				self.assertFalse([card["code"] for card in cards if card["code"] in page])

	def test_a_shop_for_signed_in_customers_opens_the_sheet_and_nothing_else_of_an_order(self):
		with (
			patch.object(storefront_access, "get_closure", return_value="login"),
			patch.object(storefront_access, "is_storefront_hidden", return_value=True),
			patch.object(storefront_access, "get_request_path", return_value=None),
		):
			for path, closed in (
				("account/orders/gift-card", False),
				("en/account/orders/gift-card", False),
				("account/orders/detail", True),
			):
				with self.subTest(path=path):
					self.assertEqual(storefront_access.PrivateStorefrontPage(path).can_render(), closed)

	def test_a_card_taken_back_leaves_the_order_and_the_others_keep_their_address(self):
		order = self.order(50, 100)
		self.pay_order(order)
		first, second = self.read(order)["gift_cards"]
		name = frappe.db.get_value("Coupon Code", {"coupon_code": first["code"]})
		with patch.object(account, "is_taken_back", side_effect=lambda card: card == name):
			left = account.get_order_cards(order.name)
			asked = parse_qs(urlsplit(first["print_url"]).query)
			self.assertIsNone(account.get_card_to_print(asked["card"][0], asked["signature"][0]))
		self.assertEqual([card["print_url"] for card in left], [second["print_url"]])

	def test_the_buyer_gets_one_email_for_each_card(self):
		order = self.order(50, 100)
		invoice = self.pay_order(order)
		with patch("frappe.sendmail") as sendmail:
			emails.send_card_codes(invoice.name, account.get_sold_cards(order.name))
		self.assertEqual(sendmail.call_count, 2)
		sent = sendmail.call_args_list[0].kwargs
		self.assertEqual(sent["recipients"], [self.buyer])
		self.assertEqual([part["filename"] for part in sent["inline_images"]], [emails.PICTURE])
		self.assertTrue(sent["inline_images"][0]["filecontent"].startswith(b"\x89PNG"))
		link = sent["args"]["print_url"]
		self.assertTrue(link.startswith("http"))
		self.assertNotIn(order.custom_order_access_key, link, "he sends this e-mail on")

	def test_the_email_goes_without_its_picture_when_it_cannot_be_drawn(self):
		order = self.order(50)
		invoice = self.pay_order(order)
		with (
			patch("commera.commera_loyalty.card_image.get_card_png", side_effect=OSError("no font")),
			patch("frappe.log_error") as log_error,
			patch("frappe.sendmail") as sendmail,
		):
			emails.send_card_codes(invoice.name, account.get_sold_cards(order.name))
		self.assertEqual(sendmail.call_count, 1)
		self.assertFalse(sendmail.call_args.kwargs["inline_images"])
		self.assertTrue(log_error.called)

	def test_the_merchant_reads_both_emails_before_a_card_is_sold(self):
		for email in customer_emails.GIFT_CARD_EMAILS:
			html = render_customer_email(
				email, {**customer_emails.SAMPLE_EMAIL_ARGS[email](), "language": "en"}
			)
			with self.subTest(email=email):
				self.assertIn("50.00" if email == emails.CARD_EMAIL else "20.00", html["html"])
				self.assertNotIn("embed=", html["html"])
				self.assertNotIn("{", html["subject"])

	def test_the_card_that_paid_says_what_is_left_on_it(self):
		from commera.commera_loyalty.cart import CARD, TAKEN
		from commera.tests.test_gift_cards import make_card

		order = self.order(50)
		card = make_card(70, valid_upto=add_days(today(), 30))
		self.assertIsNone(account.get_left_on_card(order.name))
		order.db_set({CARD: card.name, TAKEN: 30})
		left = account.get_left_on_card(order.name)
		self.assertIn("70.00", left["left"])
		self.assertTrue(left["until"])
		frappe.db.set_value("Coupon Code", card.name, "gift_card_amount", 0)
		left = account.get_left_on_card(order.name)
		self.assertEqual((left["left"], left["until"]), (None, None))

	def test_a_card_sold_without_vat_says_what_it_paid_of_the_order(self):
		from commera.commera_loyalty.cart import ADDED, CARD, TAKEN
		from commera.tests.test_gift_cards import make_card

		order, card = self.order(50), make_card(70)
		order.db_set({CARD: card.name, TAKEN: 30, ADDED: 0})
		paid = account.get_left_on_card(order.name)["paid"]
		self.assertEqual(
			(paid["amount"], paid["rest"]), (30, flt(order.rounded_total or order.grand_total) - 30)
		)
		self.assertIn(card.code[-4:], paid["label"])
		self.assertNotIn(card.code, paid["label"])
		self.assertFalse(self.read(order)["deductions"])
		# A card that is a discount is in the price already: it is a line above the total, never a payment.
		order.db_set(ADDED, 30)
		self.assertIsNone(account.get_left_on_card(order.name)["paid"])
		(row,) = self.read(order)["deductions"]
		self.assertEqual((row["kind"], flt(row["amount"])), ("gift_card", 30))
