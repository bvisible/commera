# //// Neoffice — added file (no upstream equivalent)

# What a product card says and offers beyond its price: its state, its mark, and what one click on it does. A visitor
# reads every card here.

from unittest.mock import patch

import frappe

from commera import guest_gates, shop
from commera.sdk import catalog
from commera.tests.test_order_access import make_website_user
from commera.tests.test_sold_out_page import SoldOutCase
from commera.tests.test_used_unit_page import UsedUnitCase
from commera.tests.test_webshop_content import CONTENT_PARTS
from commera.webshop_catalog import card_marks, sources, stock
from commera.webshop_catalog.fields import install_fields

SETTINGS = {"stock_display": "in_stock", "low_stock": 3, "show_reference": True, "show_notify": True}
MARKS = "commera.webshop_catalog.card_marks"


class CardCase(SoldOutCase):
	"""`self.first` is sold out and `self.second` holds five pieces: two sizes of one published page."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		install_fields("price_on_request", "backorder", *CONTENT_PARTS)
		frappe.db.commit()

	def setUp(self):
		super().setUp()
		self.settings = dict(SETTINGS)
		self.enterContext(patch(f"{MARKS}.get_main_settings", lambda: self.settings))

	def keep_one_size(self, item_code=None):
		filters = {"parent": self.variant.name, "item_code": ("!=", item_code or self.second)}
		frappe.db.delete("Color Size Item", filters)
		frappe.clear_document_cache("Style Attribute Variant", self.variant.name)

	def get_card(self):
		frappe.set_user("Guest")
		try:
			return catalog.get_product_cards_for([self.variant.name])[0]
		finally:
			frappe.set_user("Administrator")

	def get_line(self):
		line = self.get_card().get("stock_line")
		return line and (line["text"], line["tone"])


class TestWhatAClickDoes(CardCase):
	def test_a_product_of_one_size_is_added_as_it_is(self):
		self.keep_one_size()
		card = self.get_card()

		self.assertEqual((card["action"], card["item_code"], card["size_count"]), ("add", self.second, 1))

	def test_several_sizes_open_a_choice_even_when_a_single_one_is_left(self):
		card = self.get_card()

		self.assertEqual((card["action"], card["size_count"]), ("choose", 2))

	def test_what_is_chosen_is_called_a_size_only_when_it_is_one(self):
		self.assertNotIn("choice", self.get_card())
		attribute = {"doctype": "Item Attribute", "attribute_name": "ZZ Length"}
		values = [{"attribute_value": value, "abbr": value} for value in ("1 m", "2 m")]
		frappe.get_doc({**attribute, "item_attribute_values": values}).insert()
		self.variant.reload()
		for item_code, value in zip(self.size_item_codes, ("1 m", "2 m"), strict=True):
			row = {"item_code": item_code, "attribute": "ZZ Length", "value": value, "position": 1}
			self.variant.append("option_values", row)
		self.variant.save()

		self.assertEqual(self.get_card()["choice"], "option")

	def test_a_sold_out_product_offers_the_email_the_page_offers(self):
		self.put_in_stock(self.second, 0)
		self.assertEqual(self.get_card()["action"], "notify")

		self.settings["show_notify"] = False
		self.assertNotIn("action", self.get_card())
		self.settings["show_notify"] = True
		with patch("commera.notifications.is_customer_email_enabled", return_value=False):
			self.assertNotIn("action", self.get_card())

	def test_a_price_on_request_is_asked_for(self):
		for item_code in self.size_item_codes:
			frappe.db.delete("Item Price", {"item_code": item_code})
			frappe.db.set_value("Item", item_code, "custom_price_on_request", 1)

		self.assertEqual(self.get_card()["action"], "ask")

	def test_what_the_market_does_not_sell_has_no_button(self):
		frappe.db.delete("Item Price", {"item_code": ("in", self.size_item_codes)})
		card = self.get_card()

		self.assertNotIn("action", card)
		self.assertNotIn("stock_line", card)

	def test_a_shop_that_sells_nothing_to_this_reader_has_no_cart_on_its_cards(self):
		for gate in ("hides_prices", "takes_no_order"):
			with self.subTest(gate), patch.object(guest_gates, gate, return_value=True):
				self.assertNotIn("action", self.get_card())
		with patch.object(shop, "refuses_visitor_orders", return_value=True):
			self.assertNotIn("action", self.get_card())

	def test_a_gift_card_is_bought_on_its_page_where_its_amount_is_chosen(self):
		self.keep_one_size()
		with patch(f"{MARKS}.get_card_items", return_value={self.second}):
			self.assertNotIn("action", self.get_card())


class TestTheState(CardCase):
	def test_it_adds_up_what_the_sizes_hold(self):
		self.assertEqual(self.get_line(), ("In stock", "green"))
		self.put_in_stock(self.first, 1)
		self.put_in_stock(self.second, 1)
		self.assertEqual(self.get_line(), ("Only 2 pieces left", "amber"))

	def test_it_follows_the_choices_of_the_product_page(self):
		self.settings.update(stock_display="exact_quantity")
		self.assertEqual(self.get_line(), ("In stock: 5 pieces", "green"))
		self.settings.update(stock_display="in_stock", low_stock=5)
		self.assertEqual(self.get_line(), ("Only 5 pieces left", "amber"))
		self.settings.update(stock_display="nothing")
		self.assertIsNone(self.get_line())

	def test_a_sold_out_product_says_so_whatever_the_choice(self):
		self.put_in_stock(self.second, 0)
		self.settings.update(stock_display="nothing")

		self.assertEqual(self.get_line(), ("Sold out", "gray"))

	def test_nothing_is_claimed_where_nothing_counts_the_stock(self):
		frappe.db.set_value("Item", self.second, "is_stock_item", 0)

		self.assertIsNone(self.get_line())

	def test_what_is_ordered_gives_its_delay_in_a_few_words(self):
		self.put_in_stock(self.second, 0)
		frappe.db.set_value("Item", self.second, "custom_on_backorder", 1)
		for days, text in ((10, "On order, 10 days"), (1, "On order, 1 day"), (0, "On backorder")):
			with self.subTest(days):
				frappe.db.set_value("Item", self.second, "lead_time_days", days)
				self.assertEqual(self.get_line(), (text, "amber"))

	def test_what_is_on_the_shelf_is_said_before_what_can_be_ordered(self):
		frappe.db.set_value("Item", self.first, {"custom_on_backorder": 1, "lead_time_days": 10})

		self.assertEqual(self.get_line(), ("In stock", "green"))

	def test_goods_that_only_the_supplier_holds_are_on_order(self):
		self.keep_one_size()
		held = {
			"Store": frappe._dict(warehouse="Store", stock_qty=0, is_supplier_source=0, lead_days=0),
			"Supplier": frappe._dict(warehouse="Supplier", stock_qty=9, is_supplier_source=1, lead_days=8),
		}
		with (
			patch.object(sources, "get_engine", return_value=object()),
			patch.object(sources, "get_items_with_sources", side_effect=set),
			patch.object(sources, "get_item_sources", side_effect=lambda code: list(held.values())),
		):
			self.assertEqual(self.get_line(), ("On order, 8 days", "amber"))
			held["Store"].stock_qty = 2
			self.assertEqual(self.get_line(), ("Only 2 pieces left", "amber"))

	def test_who_asks_for_a_price_reads_when_the_shop_answers(self):
		frappe.db.set_value("Item", self.second, "custom_price_on_request", 1)
		self.keep_one_size()
		frappe.db.delete("Item Price", {"item_code": self.second})
		self.settings["price_request_note"] = "We reply within one working day."
		with patch(f"{MARKS}.get_contact", return_value={"email": "shop@example.test"}):
			self.assertEqual(self.get_line(), ("Reply within one working day", "green"))
			self.settings["price_request_note"] = "Tomorrow at the latest"
			self.assertEqual(self.get_line(), ("Tomorrow at the latest", "green"))
		with patch(f"{MARKS}.get_contact", return_value={"email": None}):
			self.assertIsNone(self.get_line())


class TestWhatTheCardShows(CardCase):
	def test_the_reference_is_the_one_a_buyer_can_quote(self):
		self.assertEqual(self.get_card()["reference"], self.item_template)
		self.keep_one_size()
		self.assertEqual(self.get_card()["reference"], self.second)
		self.settings["show_reference"] = False
		self.assertNotIn("reference", self.get_card())

	def test_a_film_is_announced_when_the_page_plays_one(self):
		item = frappe.get_doc("Item", self.item_template)
		item.append(
			"custom_product_blocks", {"block_type": "Tab", "title": "Care", "content": "<p>Wash cold</p>"}
		)
		item.append("custom_product_blocks", {"block_type": "Video", "title": "No address"})
		item.save()
		self.assertNotIn("has_video", self.get_card())

		item.append("custom_product_blocks", {"block_type": "Video", "url": "https://youtu.be/dQw4w9WgXcQ"})
		item.save()
		self.assertTrue(self.get_card()["has_video"])

	def test_the_short_text_of_the_page_comes_before_the_description_of_the_item(self):
		template = {"description": "<p>Blown&nbsp;glass</p><p>One litre</p>"}
		frappe.db.set_value("Item", self.item_template, template)
		self.assertEqual(self.get_card()["summary"], "Blown glass One litre")

		frappe.db.set_value("Item", self.item_template, "custom_short_description", "Glass & <b>cork</b>")
		self.assertEqual(self.get_card()["summary"], "Glass & cork")

	def test_a_description_that_repeats_the_name_is_left_out_and_a_long_one_is_cut(self):
		title = self.get_card()["title"]
		frappe.db.set_value("Item", self.item_template, "description", f"<div>{title}</div>")
		self.assertNotIn("summary", self.get_card())

		frappe.db.set_value("Item", self.item_template, "description", "word " * 100)
		summary = self.get_card()["summary"]
		self.assertLessEqual(len(summary), card_marks.SUMMARY_LENGTH)
		self.assertTrue(summary.endswith("word…"))


class TestTheReader(CardCase):
	def get_reader(self, user):
		frappe.set_user(user)
		try:
			frappe.local.request_cache.clear()
			return card_marks.get_card_reader()
		finally:
			frappe.set_user("Administrator")
			frappe.local.request_cache.clear()

	def test_a_shopper_finds_his_own_marks_and_a_visitor_none(self):
		shopper, other = make_website_user(), make_website_user()
		frappe.get_doc(doctype="Commera Wishlist Item", user=shopper, product=self.variant.name).insert()
		for item, notified in ((self.first, 0), (self.second, 1)):
			row = {"doctype": "OOS Notify Subscription", "user": shopper, "item": item, "notified": notified}
			frappe.get_doc(row).insert(ignore_permissions=True)

		self.assertEqual(self.get_reader(shopper), {"saved": {self.variant.name}, "awaited": {self.first}})
		for user in (other, "Guest"):
			with self.subTest(user):
				self.assertEqual(self.get_reader(user), {"saved": set(), "awaited": set()})


class TestTheCostOfAList(CardCase):
	def list_queries(self, cards):
		queries = []
		read = frappe.db.sql
		with patch.object(
			frappe.db, "sql", lambda *args, **kwargs: queries.append(args[0]) or read(*args, **kwargs)
		):
			catalog.get_product_cards([dict(card) for card in cards])
		return queries

	def test_a_card_more_costs_no_query_more(self):
		"""Unpriced products too: each of them once asked whether it is on request."""
		pages = [self.variant.name]
		for _ in range(3):
			template = self.make_item_template()
			page = self.make_style_attribute_variant({"S": self.make_size_item("S", template)}, template)
			frappe.db.set_value("Style Attribute Variant", page.name, "is_published", 1)
			pages.append(page.name)
		cards = catalog.get_product_list(product_list=pages, page_length=len(pages))
		self.assertEqual(len(cards), len(pages))
		cards.sort(key=lambda card: card["name"] != self.variant.name)
		self.list_queries(cards)  # what is kept for the request is read once

		# Two of them, the priced one first: the unpriced ones are asked about together, in one query.
		many, few = self.list_queries(cards), self.list_queries(cards[:2])
		self.assertEqual(len(many), len(few), "\n".join(map(str, many)))


class TestAUsedUnit(UsedUnitCase):
	def setUp(self):
		super().setUp()
		frappe.local.lang = "en"
		self.settings = dict(SETTINGS)
		self.enterContext(patch(f"{MARKS}.get_main_settings", lambda: self.settings))

	def get_card(self):
		page = frappe.db.get_value("Color Size Item", {"item_code": self.unit}, "parent")
		return catalog.get_product_cards_for([page])[0]

	def test_its_card_gives_its_state_and_how_many_are_left(self):
		card = self.get_card()

		self.assertEqual(card["condition"], "Second-hand")
		self.assertEqual(card["stock_line"], {"text": "Very Good, 1 piece", "tone": "green"})
		self.settings["stock_display"] = "nothing"
		self.assertEqual(self.get_card()["stock_line"]["text"], "Very Good")

	def test_a_unit_gone_says_sold_and_promises_no_email(self):
		self.put_in_stock(self.unit, 0)
		with patch(f"{MARKS}.get_sold_items", return_value={self.unit}):
			card = self.get_card()

		self.assertEqual(card["stock_line"], {"text": "Sold", "tone": "gray"})
		self.assertNotIn("action", card)


class TestTheStockOfASource(CardCase):
	def test_the_sources_already_read_for_the_total_say_where_the_goods_are(self):
		"""Reading them again would cost nine queries per product."""
		asked = []
		found = [
			frappe._dict(warehouse="Store", stock_qty=0, is_supplier_source=0, lead_days=0),
			frappe._dict(warehouse="Supplier", stock_qty=9, is_supplier_source=1, lead_days=8),
		]
		stocks = {"A": {"stock_qty": 0, "in_stock": 0, "unlimited": 0}}
		with (
			patch.object(sources, "get_engine", return_value=object()),
			patch.object(sources, "get_items_with_sources", side_effect=set),
			patch.object(sources, "get_item_sources", side_effect=lambda code: asked.append(code) or found),
		):
			stock.count_every_source(stocks)

		self.assertEqual(asked, ["A"])
		self.assertEqual((stocks["A"]["stock_qty"], stocks["A"]["in_stock"]), (9, 1))
		self.assertEqual(stocks["A"]["source"], {"quantity": 9, "from_supplier": True, "days": 8})
