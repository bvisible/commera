# //// Neoffice — added file (no upstream equivalent)

# A product nobody can take home today: what its page says of the delay, the button that asks for an e-mail when it is
# back, and the e-mail itself.

from contextlib import contextmanager
from unittest.mock import patch
from urllib.parse import quote

import frappe
from erpnext.stock.utils import get_or_make_bin
from frappe.tests import UnitTestCase
from frappe.utils import add_days, getdate

from commera.checkout import jobs
from commera.emails import back_in_stock
from commera.sdk import back_in_stock as requests_for_stock
from commera.sdk import catalog
from commera.tests.test_order_access import make_website_user
from commera.tests.test_webshop_storefront_pages import render_section
from commera.tests.webshop_catalog_support import IsolatedOnboarding
from commera.webshop_catalog import restock
from commera.webshop_catalog.product_page import describe_product_page, get_stock_line

SETTINGS = {"show_notify": 1, "stock_display": "in_stock"}
SOLD_OUT = {"price": 28, "available": False, "quantity_available": 0}


class TestDelay(UnitTestCase):
	def setUp(self):
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		frappe.local.lang = "en"

	def test_a_sold_out_size_says_when_it_is_expected(self):
		supply = {"expected": getdate("2027-01-15")}

		with patch.object(restock, "getdate", return_value=getdate("2026-12-22")):
			line = get_stock_line(SOLD_OUT, {}, supply=supply)
			hidden = get_stock_line(SOLD_OUT, {"stock_display": "nothing"}, supply=supply)

		self.assertEqual(line["text"], "Sold out, expected back on January 15")
		self.assertEqual((line["short"], line["tone"]), ("Sold out", "gray"))
		self.assertEqual(hidden["text"], "Sold out")

	def test_a_day_is_written_as_the_reader_does(self):
		with patch.object(restock, "getdate", return_value=getdate("2026-12-22")):
			for language, near, far in (
				("en", "January 15", "January 15, 2028"),
				("fr", "15 janvier", "15 janvier 2028"),
				("de", "15. Januar", "15. Januar 2028"),
			):
				frappe.local.lang = language
				self.assertEqual(restock.write_day(getdate("2027-01-15")), near)
				self.assertEqual(restock.write_day(getdate("2028-01-15")), far)

	def test_what_is_ordered_from_the_supplier_says_how_long_it_takes(self):
		size = {"price": 28, "available": True, "backorder": True, "quantity_available": None}

		for days, text in (
			(8, "On order, ships within 8 days"),
			(1, "On order, ships within 1 day"),
			(None, "On backorder: it ships when it is back in stock."),
		):
			line = get_stock_line(size, {}, supply={"days": days})
			self.assertEqual((line["text"], line["short"], line["tone"]), (text, "On backorder", "amber"))


class SoldOutCase(IsolatedOnboarding):
	"""`self.first` is sold out, `self.second` is in stock; both are sizes of one published page."""

	def setUp(self):
		super().setUp()
		frappe.local.lang = "en"
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.db.set_value("Style Attribute Variant", self.variant.name, "is_published", 1)
		self.first, self.second = self.size_item_codes
		for item_code, quantity in ((self.first, 0), (self.second, 5)):
			self.set_price(item_code, 28)
			self.put_in_stock(item_code, quantity)

	def put_in_stock(self, item_code, quantity):
		get_or_make_bin(item_code, self.warehouse)
		filters = {"item_code": item_code, "warehouse": self.warehouse}
		frappe.db.set_value("Bin", filters, "actual_qty", quantity)

	def get_product(self, **values):
		return {**catalog.get_product(self.variant.route), **values}

	def take_no_request(self):
		"""A shop that closed its quotes: its page gives the shop's own details instead (b2b/quote_requests.py)."""
		frappe.db.set_single_value("Commera Settings", "custom_quote_requests", "Nobody")
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def describe(self, product=None, **settings):
		return describe_product_page(product or self.get_product(), {**SETTINGS, **settings})

	def get_asked(self, product=None, **settings):
		sizes = self.describe(product, **settings)["sizes"]
		return [code for code, size in sizes.items() if size["notify"]]

	def order_from_supplier(self, item_code, day, **values):
		"""One line of a purchase order, as the page reads it."""
		order = frappe.new_doc("Purchase Order")
		status = {"status": values.pop("status", "To Receive"), "docstatus": values.pop("docstatus", 1)}
		order.update({"transaction_date": getdate(), **status})
		order.name = frappe.generate_hash(length=12)
		order.db_insert()
		line = frappe.new_doc("Purchase Order Item")
		line.update({"item_code": item_code, "warehouse": self.warehouse, "qty": 5, "schedule_date": day})
		line.update({"parent": order.name, "parenttype": "Purchase Order", "parentfield": "items", **values})
		line.db_insert()


class TestReturnDate(SoldOutCase):
	def get_date(self):
		return restock.get_return_dates([self.first]).get(self.first)

	def test_it_is_the_first_delivery_a_supplier_owes(self):
		near, far = add_days(getdate(), 10), add_days(getdate(), 40)
		self.order_from_supplier(self.first, far)
		self.order_from_supplier(self.first, near)

		self.assertEqual(self.get_date(), near)

	def test_the_day_the_supplier_confirmed_wins(self):
		confirmed = add_days(getdate(), 20)
		self.order_from_supplier(self.first, add_days(getdate(), 10), expected_delivery_date=confirmed)

		self.assertEqual(self.get_date(), confirmed)

	def test_what_will_not_reach_the_shelf_gives_no_date(self):
		day = add_days(getdate(), 10)
		elsewhere = frappe.db.get_value("Warehouse", {"is_group": 0, "name": ("!=", self.warehouse)}, "name")
		self.order_from_supplier(self.first, add_days(getdate(), -1))
		self.order_from_supplier(self.first, day, docstatus=0)
		self.order_from_supplier(self.first, day, status="Closed")
		self.order_from_supplier(self.first, day, received_qty=5)
		self.order_from_supplier(self.first, day, warehouse=elsewhere)
		self.order_from_supplier(self.first, day, delivered_by_supplier=1)

		self.assertIsNone(self.get_date())

	def test_the_page_reads_it_for_the_sold_out_size_alone(self):
		for item_code in self.size_item_codes:
			self.order_from_supplier(item_code, add_days(getdate(), 10))

		sizes = self.describe()["sizes"]

		self.assertIn("expected back on", sizes[self.first]["stock"]["text"])
		self.assertEqual(sizes[self.second]["stock"]["text"], "In stock")

	def test_the_lead_time_of_the_item_is_the_delay_of_its_order(self):
		frappe.db.set_value("Item", self.first, "lead_time_days", 8)
		product = self.get_product()
		size = next(size for size in product["variants"] if size["id"] == self.first)
		size.update({"available": True, "backorder": True, "quantity_available": None})

		shown = self.describe(product)["sizes"][self.first]

		self.assertEqual(shown["stock"]["text"], "On order, ships within 8 days")
		self.assertTrue(shown["to_order"])
		self.assertFalse(shown["notify"])


class TestSupplierStock(SoldOutCase):
	def test_goods_taken_from_a_supplier_say_their_delay(self):
		product = self.get_product()
		size = next(size for size in product["variants"] if size["id"] == self.second)
		source = {"available": True, "quantity_available": 9, "delivery_days": 8}
		size["sources"] = [
			{**source, "warehouse": "Store", "from_supplier": False},
			{**source, "warehouse": "Supplier", "from_supplier": True},
			{**source, "warehouse": "Empty", "from_supplier": True, "available": False},
		]

		lines = self.describe(product)["sources"]

		self.assertEqual(lines[f"{self.second}|Store"]["text"], "In stock")
		self.assertEqual(lines[f"{self.second}|Supplier"]["text"], "On order, ships within 8 days")
		self.assertEqual(lines[f"{self.second}|Empty"]["text"], "Sold out")


class TestWhoIsOfferedAnEmail(SoldOutCase):
	def test_the_sold_out_size_alone(self):
		self.assertEqual(self.get_asked(), [self.first])

	def test_nothing_is_promised_that_would_not_be_sent(self):
		self.assertEqual(self.get_asked(show_notify=0), [])
		with patch("commera.emails.notifications.is_customer_email_enabled", return_value=False):
			self.assertEqual(self.get_asked(), [])

	def test_nor_on_a_page_where_nothing_is_bought(self):
		for flag in ("price_on_request", "prices_hidden", "quote_mode", "sign_in_to_order"):
			self.assertEqual(self.get_asked(self.get_product(**{flag: True})), [], flag)

	def test_nor_for_a_size_without_a_price(self):
		product = self.get_product()
		for size in product["variants"]:
			size["price"] = None

		self.assertEqual(self.get_asked(product), [])

	def test_the_page_knows_who_already_asked(self):
		frappe.set_user(make_website_user())
		self.assertFalse(self.describe()["sizes"][self.first]["awaited"])

		requests_for_stock.notify_when_in_stock(self.first)

		self.assertTrue(self.describe()["sizes"][self.first]["awaited"])
		frappe.set_user("Guest")
		self.assertFalse(self.describe()["sizes"][self.first]["awaited"])


class TestSoldOutHtml(SoldOutCase):
	def render(self, product=None, blocks=(), **settings):
		settings = {**SETTINGS, "show_quantity": 1, **settings}
		return render_section(product or self.get_product(), blocks, **settings)

	def test_a_product_wholly_sold_out_offers_the_email_before_the_script_runs(self):
		self.put_in_stock(self.second, 0)

		html = self.render()

		self.assertEqual(html.count("Tell me when it is back"), 2)  # the page and the bar of a phone
		self.assertRegex(html, r'x-show="size\?\.notify" @click="notify_me\(\)"')
		self.assertRegex(html, r'x-ref="add_button" x-show="!closed" style="display: none"')

	def test_a_sold_out_size_can_be_chosen_to_ask_for_it(self):
		offered, closed = self.render(), self.render(show_notify=0)

		self.assertRegex(offered, r'data-sold-out aria-description="Sold out" :aria-pressed')
		self.assertNotIn("data-sold-out", closed)
		self.assertRegex(closed, r"\]\)\" disabled :aria-pressed")
		self.assertNotIn("notify_me()", closed)

	def test_who_needs_several_of_a_sold_out_size_asks_for_a_quote(self):
		asked = "For a quantity or a precise date."
		self.put_in_stock(self.second, 0)
		offered = self.render(offer_quote_sold_out=1)
		self.assertIn(asked, offered)
		self.assertIn(f"/cart/quote?item={quote(self.first)}&amp;sold_out=1", offered)

		self.assertNotIn(asked, self.render(offer_quote_sold_out=0))
		self.take_no_request()
		self.assertNotIn(asked, self.render(offer_quote_sold_out=1))

	def test_a_product_ordered_from_the_supplier_says_so_on_its_button(self):
		product = self.get_product()
		for size in product["variants"]:
			size.update({"available": True, "backorder": True, "quantity_available": None})

		html = self.render(product)

		self.assertRegex(html, r'to_order && !added">Order</span>')
		self.assertRegex(html, r'!to_order && !added" style="display: none">Add to cart</span>')
		self.assertRegex(self.render(), r'!to_order && !added">Add to cart</span>')

	def test_the_delay_of_the_shop_is_said_only_of_what_it_holds(self):
		frappe.db.set_single_value("Commera Settings", "custom_delivery_delay", "2 to 4 working days")
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		held = {"available": True, "backorder": False, "quantity_available": 5}
		ordered = {"available": True, "backorder": True, "quantity_available": None}
		sold_out = {"available": False, "backorder": False, "quantity_available": 0}

		for stock, is_said in ((held, True), (ordered, False), (sold_out, False)):
			with self.subTest(stock):
				product = self.get_product(selected_variant_id=self.first)
				for size in product["variants"]:
					size.update(stock)

				html = self.render(product)

				line = html[: html.index("Delivered to you in 2 to 4 working days")].rpartition("<li")[2]
				# It follows the size and the stock the shopper picks, and is right before the script runs.
				self.assertIn('x-show="!to_order && ', line)
				self.assertEqual("display: none" not in line, is_said)

	def test_who_asks_for_a_price_reads_when_the_shop_answers(self):
		self.take_no_request()
		contact = {"email": "shop@example.test", "phone": None}
		product = self.get_product(price_on_request=True, contact=contact)

		self.assertIn(
			"We reply within one working day.",
			self.render(product, price_request_note="We reply within one working day."),
		)
		written = self.render(product, price_request_note="<b>Tomorrow</b>")
		self.assertIn("&lt;b&gt;Tomorrow&lt;/b&gt;", written)
		silent = self.get_product(price_on_request=True, contact={"email": None, "phone": "+41 21 000 00 00"})
		self.assertNotIn("Tomorrow", self.render(silent, price_request_note="Tomorrow"))

	def test_a_shop_without_contact_details_still_says_to_ask_it(self):
		self.take_no_request()
		sentence = "Contact us for a price or an order."
		nobody = {"email": None, "phone": None}

		for flag in ("price_on_request", "quote_mode"):
			with self.subTest(flag=flag):
				self.assertIn(sentence, self.render(self.get_product(**{flag: True}, contact=nobody)))
				reached = {**nobody, "phone": "+41 21 000 00 00"}
				self.assertNotIn(sentence, self.render(self.get_product(**{flag: True}, contact=reached)))


class TestTheLinkOfTheEmail(UnitTestCase):
	def test_it_opens_on_the_size_that_is_back(self):
		self.assertEqual(restock.get_path("carafe", ["A-1", "A 2"], "A 2"), "/products/carafe?variant=A+2")
		self.assertEqual(restock.get_path("mug", ["MUG"], "MUG"), "/products/mug")

	def test_the_line_a_mailbox_shows_first_does_not_take_the_words_of_a_returned_article(self):
		words = {
			"{0} is back.": "{0} was returned.",
			"{0} is back.:A product available again": "{0} is available again.",
		}
		product = frappe._dict(item_name="Mug")
		with patch("frappe.translate.get_all_translations", return_value=words):
			mail = frappe.render_template(
				"commera/templates/emails/commera_back_in_stock.html",
				{"product": product, "language": "en", "brand": frappe._dict(), "product_url": "/mug"},
			)

		self.assertIn("Mug is available again.", mail)


class TestTheEmail(SoldOutCase):
	def setUp(self):
		super().setUp()
		self.shopper = make_website_user()
		self.sent = []
		patcher = patch("commera.emails.back_in_stock.send_customer_email", side_effect=self.keep)
		patcher.start()
		self.addCleanup(patcher.stop)

	def keep(self, email, recipients, args, **options):
		self.sent.append(frappe._dict(args, recipients=recipients))

	def ask(self, item_code=None):
		with as_user(self.shopper):
			requests_for_stock.notify_when_in_stock(item_code or self.first)

	def test_it_leaves_once_when_the_product_can_be_ordered(self):
		self.ask()
		back_in_stock.notify_users_if_item_in_stock(self.first)
		self.assertEqual(self.sent, [], "a voucher that leaves the shelf empty announces nothing")

		self.put_in_stock(self.first, 3)
		back_in_stock.notify_users_if_item_in_stock(self.first)
		back_in_stock.notify_users_if_item_in_stock(self.first)

		self.assertEqual([mail.recipients for mail in self.sent], [[self.shopper]])
		self.assertEqual(self.sent[0]["product"]["price"], 28)

	def test_a_bundle_whose_parts_are_back_is_found_within_the_hour(self):
		part, bundle = self.make_plain_item(), self.make_plain_item()
		frappe.db.set_value("Item", bundle, "is_stock_item", 0)
		page = self.make_style_attribute_variant({"One Size": bundle}, bundle)
		frappe.db.set_value("Style Attribute Variant", page.name, "is_published", 1)
		self.set_price(bundle, 49)
		pack = frappe.new_doc("Product Bundle")
		pack.new_item_code = bundle
		pack.append("items", {"item_code": part, "qty": 2})
		pack.insert()
		self.put_in_stock(part, 1)
		self.ask(bundle)

		restock.notify_waiting_shoppers()
		self.assertEqual(self.sent, [])
		self.put_in_stock(part, 2)
		restock.notify_waiting_shoppers()

		self.assertEqual([mail.recipients for mail in self.sent], [[self.shopper]])

	def test_a_merchant_who_turned_it_off_sends_none(self):
		self.ask()
		self.put_in_stock(self.first, 3)
		with patch("commera.emails.notifications.is_customer_email_enabled", return_value=False):
			restock.notify_waiting_shoppers()

		self.assertEqual(self.sent, [])

	def test_it_leads_to_the_shop_the_shopper_asked_in(self):
		with patch("commera.shop.get_shop", return_value="Second shop"):
			self.ask()
		self.put_in_stock(self.first, 3)

		with patch("commera.shop.get_origin", side_effect=lambda stamp: f"https://{stamp.lower()[:6]}.test"):
			back_in_stock.notify_users_if_item_in_stock(self.first)

		self.assertTrue(self.sent[0].product_url.startswith("https://second.test/"))
		path = f"/products/{self.variant.route}?variant={self.first}"
		self.assertTrue(self.sent[0].product_url.endswith(path), self.sent[0].product_url)

	def test_who_pays_another_price_does_not_read_the_public_one(self):
		self.ask()
		self.put_in_stock(self.first, 3)
		with patch("commera.webshop_catalog.restock.pays_the_public_price", return_value=False):
			back_in_stock.notify_users_if_item_in_stock(self.first)

		self.assertIsNone(self.sent[0]["product"]["price"])
		self.assertIsNone(self.sent[0]["product"]["was_price"])

	def test_a_shop_or_a_customer_with_a_list_of_prices_is_another_price(self):
		self.assertTrue(restock.pays_the_public_price(self.shopper, None))
		with patch("commera.shop.get_price_list_of", return_value=self.sale_price_list):
			self.assertFalse(restock.pays_the_public_price(self.shopper, "Second shop"))

		customer = frappe.new_doc("Customer")
		customer.customer_name = "ZZ Reseller"
		customer.default_price_list = self.sale_price_list
		customer.insert(ignore_permissions=True)
		with patch(
			"commera.customers.party.get_existing_party_ref", return_value=("Customer", customer.name, None)
		):
			self.assertFalse(restock.pays_the_public_price(self.shopper, None))

	def test_a_product_this_shop_does_not_sell_cannot_be_asked_for(self):
		with patch("commera.shop.get_unsold_items", return_value={self.first}):
			with self.assertRaises(frappe.ValidationError):
				self.ask()


@contextmanager
def as_user(user):
	frappe.set_user(user)
	try:
		yield
	finally:
		frappe.set_user("Administrator")
