# //// Neoffice — added file (no upstream equivalent)
"""A buyer asks to send something back: their own order only, while the store takes requests, and nothing moves in the
books before the goods do. Every act is made by the account that makes it."""

import base64
import json
import re
from html import unescape
from io import BytesIO
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, now_datetime
from PIL import Image

from commera import shop_notices
from commera.api.storefront import orders as shop_orders
from commera.orders import return_requests
from commera.orders.access import set_order_access_key
from commera.orders.return_requests import (
	ACCEPTED,
	CANCELLED,
	DOCTYPE,
	RECEIVED,
	REFUSED,
	REQUESTED,
	answer_request,
	estimate_refund,
	read_requests,
)
from commera.orders.shopper_view.order_detail import build_order_detail_view
from commera.platform.compat import make_delivery_note_return
from commera.shop_themes.theme_resolver import load_page_controller
from commera.tests.test_account_menu import render_starter_page
from commera.tests.test_account_papers import bill, join_portal, pay, ship
from commera.tests.test_admin_orders import ITEM_RATE, make_test_sales_order
from commera.tests.test_order_access import make_staff_user, make_website_user

REASONS = ("Damaged on arrival", "Wrong size")


def make_photo(size=(40, 30), kind="JPEG", **options):
	out = BytesIO()
	Image.new("RGB", size, (120, 90, 60)).save(out, kind, **options)
	return f"data:image/{kind.lower()};base64,{base64.b64encode(out.getvalue()).decode()}"


def keep_in_stock(order, warehouse="Stores - LSD"):
	"""The order's article is kept in stock, with enough pieces to deliver it."""
	from erpnext.stock.doctype.stock_entry.stock_entry_utils import make_stock_entry

	for row in order.items:
		frappe.db.set_value("Item", row.item_code, "is_stock_item", 1)
		frappe.clear_document_cache("Item", row.item_code)
		make_stock_entry(
			item_code=row.item_code, to_warehouse=warehouse, qty=10, rate=40, company=order.company
		)
		row.db_set("warehouse", warehouse)


class ReturnCase(IntegrationTestCase):
	"""An order of two pieces, delivered yesterday in one parcel, in a store that takes goods back for 30 days."""

	def setUp(self):
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.set_user, "Administrator")
		self.enterContext(patch.object(shop_notices, "enqueue_create_notification"))
		self.mails = self.enterContext(patch("commera.emails.notifications.send_order_email"))
		self.set_store(return_period=30, custom_online_returns_off=0)
		self.set_reasons(REASONS)
		self.shopper, self.other = make_website_user(), make_website_user()
		self.order = make_test_sales_order("Shopping Cart")
		self.order.db_set("owner", self.shopper)
		self.item_code = self.order.items[0].item_code
		self.note = self.deliver(self.order)

	def set_store(self, **values):
		for field, value in values.items():
			frappe.db.set_single_value("Commera Settings", field, value)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def set_reasons(self, labels):
		frappe.db.delete("Return Reason", {"parent": "Commera Settings"})
		self.reasons = []
		for index, label in enumerate(labels, start=1):
			row = frappe.get_doc(
				{
					"doctype": "Return Reason",
					"parent": "Commera Settings",
					"parenttype": "Commera Settings",
					"parentfield": "reason_for_return",
					"display_name": label,
					"idx": index,
				}
			)
			row.db_insert()
			self.reasons.append(row.name)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def deliver(self, order, qty=None):
		return ship(
			order,
			qty,
			custom_fulfilment_status="Delivered",
			custom_delivered_at=add_days(now_datetime(), -1),
		)

	def ask(self, qty=1, user=None, order=None, **more):
		frappe.set_user(user or self.shopper)
		items = [{"item_code": self.item_code, "qty": qty, "reason": (self.reasons or [""])[0]}]
		return shop_orders.request_return((order or self.order).name, items, **more)

	def get_request(self):
		[name] = frappe.get_all(DOCTYPE, {"sales_order": self.order.name}, pluck="name")
		return frappe.get_doc(DOCTYPE, name)

	def view(self, user=None):
		frappe.set_user(user or self.shopper)
		return build_order_detail_view(self.order.name)

	def bring_back(self, qty=1):
		"""The goods are at the shop: the office's return note, as the ERP makes it."""
		frappe.set_user("Administrator")
		note = make_delivery_note_return(self.note.name)
		note.items[0].qty = -qty
		note.insert(ignore_permissions=True)
		note.submit()
		return note

	def render(self, user=None):
		frappe.set_user(user or self.shopper)
		frappe.local.form_dict = frappe._dict(order_id=self.order.name)
		self.addCleanup(setattr, frappe.local, "form_dict", frappe._dict())
		return render_starter_page("account/orders/detail")


class TestWhoMayAsk(ReturnCase):
	def test_the_buyer_asks_and_nothing_moves_in_the_books(self):
		options = self.ask(qty=1, word="The handle is <b>cracked</b>.")

		request = self.get_request()
		self.assertEqual((request.status, request.owner), (REQUESTED, self.shopper))
		self.assertEqual(request.word, "The handle is cracked.")
		self.assertEqual(
			[(row.item_code, row.qty, row.reason) for row in request.items], [(self.item_code, 1, REASONS[0])]
		)
		self.assertEqual(request.amount, ITEM_RATE)
		self.assertFalse(frappe.db.exists("Delivery Note", {"return_against": self.note.name}))
		self.assertEqual(options["pending_items"], [self.item_code])

	def test_an_item_waits_for_its_answer_before_another_request(self):
		self.ask(qty=1)

		with self.assertRaises(frappe.ValidationError):
			self.ask(qty=1)
		view = self.view()
		self.assertFalse(view["can_return"])
		self.assertTrue(view["return_waits"], "the other piece can be asked once this one is settled")
		self.assertIn("You can ask for the rest once this request is settled.", self.render())

		self.set_store(custom_online_returns_off=1)
		self.assertFalse(self.view()["return_waits"], "the store takes no request any more")

	def test_the_draft_note_of_an_accepted_request_hides_nothing(self):
		self.ask(qty=1)
		frappe.set_user("Administrator")
		draft = make_delivery_note_return(self.note.name)
		draft.items[0].qty = -1
		draft.insert(ignore_permissions=True)
		self.assertTrue(self.view()["return_waits"])

	def test_nothing_is_left_to_ask_once_all_of_it_is_asked(self):
		self.assertFalse(self.view()["return_waits"])
		self.ask(qty=2)
		self.assertFalse(self.view()["return_waits"])

	def test_another_account_asks_reads_and_cancels_nothing(self):
		self.ask(photos=[make_photo()])
		request = self.get_request()
		photo = frappe.get_doc("File", {"attached_to_doctype": DOCTYPE, "attached_to_name": request.name})

		frappe.set_user(self.other)
		for act in (
			lambda: self.ask(user=self.other),
			lambda: shop_orders.get_return_options(self.order.name),
			lambda: shop_orders.cancel_return_request(self.order.name, request.name),
			lambda: request.check_permission("read"),
			lambda: frappe.client.get(DOCTYPE, request.name),
		):
			with self.assertRaises((frappe.PermissionError, frappe.DoesNotExistError)):
				act()
		self.assertFalse(frappe.has_permission("File", "read", photo, user=self.other))
		self.assertFalse(frappe.get_list(DOCTYPE) if frappe.has_permission(DOCTYPE) else [])
		frappe.set_user("Administrator")
		self.assertEqual(self.get_request().status, REQUESTED)

	def test_a_request_is_not_cancelled_through_another_order(self):
		"""Their own order's name with somebody else's request."""
		self.ask()
		frappe.set_user("Administrator")
		theirs = make_test_sales_order("Shopping Cart")
		theirs.db_set("owner", self.other)

		frappe.set_user(self.other)
		with self.assertRaises(frappe.DoesNotExistError):
			shop_orders.cancel_return_request(theirs.name, self.get_request().name)

	def test_a_visitor_and_the_customers_other_account_do_not_ask(self):
		"""The office's customer reads the order in their account; the return is asked by whoever placed it."""
		frappe.set_user("Guest")
		with self.assertRaises((frappe.PermissionError, frappe.DoesNotExistError)):
			self.ask(user="Guest")
		frappe.set_user("Administrator")
		join_portal(self.order.customer, self.other)
		with self.assertRaises((frappe.PermissionError, frappe.DoesNotExistError)):
			self.ask(user=self.other)
		self.assertFalse(self.view(self.other)["can_return"])

	def test_a_store_that_has_not_chosen_a_delay_offers_nothing(self):
		self.set_store(return_period=0)

		self.assertFalse(self.view()["can_return"])
		with self.assertRaises(frappe.ValidationError):
			self.ask()

	def test_a_store_that_turned_the_button_off_offers_nothing(self):
		self.assertTrue(self.view()["can_return"])
		self.set_store(custom_online_returns_off=1)

		self.assertFalse(self.view()["can_return"])
		with self.assertRaises(frappe.ValidationError):
			self.ask()
		self.assertFalse(frappe.db.exists(DOCTYPE, {"sales_order": self.order.name}))

	def test_a_parcel_past_its_delay_is_refused(self):
		self.note.db_set("custom_delivered_at", add_days(now_datetime(), -40))

		with self.assertRaises(frappe.ValidationError):
			self.ask()

	def test_each_item_says_why_when_the_store_asks(self):
		frappe.set_user(self.shopper)
		items = [{"item_code": self.item_code, "qty": 1, "reason": "Because"}]
		with self.assertRaises(frappe.ValidationError):
			shop_orders.request_return(self.order.name, items)
		self.set_reasons(())
		shop_orders.request_return(self.order.name, [{"item_code": self.item_code, "qty": 1}])
		self.assertIsNone(self.get_request().items[0].reason)

	def test_a_copied_theme_still_sends_a_comment_per_item(self):
		frappe.set_user(self.shopper)
		items = [{"item_code": self.item_code, "qty": 1, "reason": self.reasons[1], "comment": " It leaks "}]
		shop_orders.request_return(self.order.name, json.dumps(items))

		self.assertEqual(self.get_request().word, "It leaks")


class TestThePhotos(ReturnCase):
	def test_a_photo_is_drawn_again_private_and_the_buyers(self):
		exif = Image.Exif()
		exif[0x010E] = "ZZ-SECRET-PLACE"
		self.ask(photos=[make_photo((3000, 1500), exif=exif)])

		photo = frappe.get_doc(
			"File", {"attached_to_doctype": DOCTYPE, "attached_to_name": self.get_request().name}
		)
		content = photo.get_content()
		self.assertEqual((photo.is_private, photo.owner), (1, self.shopper))
		self.assertNotIn(b"ZZ-SECRET-PLACE", content)
		with Image.open(BytesIO(content)) as picture:
			self.assertEqual((picture.format, picture.size), ("JPEG", (1600, 800)))

	def test_what_is_not_a_photo_is_refused_and_nothing_is_asked(self):
		script = "data:image/svg+xml;base64," + base64.b64encode(b"<svg onload='x()'/>").decode()
		for photos in (
			[script],
			["data:image/png;base64,AAAA"],
			["https://example.com/a.jpg"],
			[make_photo()] * 5,
		):
			with self.subTest(photos=photos[0][:30], count=len(photos)):
				with self.assertRaises(frappe.ValidationError):
					self.ask(photos=photos)
		self.assertFalse(frappe.db.exists(DOCTYPE, {"sales_order": self.order.name}))


class TestTheSteps(ReturnCase):
	def card(self):
		[card] = self.view()["returns"]
		return card

	def steps(self):
		return [(step["label"], step["state"]) for step in self.card()["steps"]]

	def answer(self, accepted, word=None):
		frappe.set_user("Administrator")
		merchant = make_staff_user("Commera Admin")
		frappe.set_user(merchant)
		return answer_request(self.get_request().name, accepted, word)

	def test_a_store_that_takes_nothing_back_over_the_counter_never_says_bring(self):
		self.ask()
		self.assertIn(("You bring or send the item back", "to_come"), self.steps())
		self.set_store(custom_no_return_in_store=1)
		self.assertIn(("You send the item back", "to_come"), self.steps())

	def test_the_page_follows_the_request_to_the_money(self):
		invoice = bill(self.order)
		pay(invoice)
		self.ask()
		card = self.card()
		self.assertEqual((card["state"]["key"], card["can_cancel"]), ("requested", True))
		self.assertEqual([state for _label, state in self.steps()], ["done", "current", "to_come", "to_come"])

		self.answer(True)
		self.assertEqual(self.card()["state"]["key"], "accepted")
		self.assertEqual([state for _label, state in self.steps()], ["done", "done", "current", "to_come"])

		self.bring_back()
		card = self.card()
		self.assertEqual((card["state"]["key"], card["can_cancel"]), ("received", False))
		self.assertEqual([state for _label, state in self.steps()], ["done", "done", "done", "current"])
		credit_note = self.get_request().credit_note
		self.assertEqual(card["credit_note"]["name"], credit_note)

		frappe.set_user("Administrator")
		pay(frappe.get_doc("Sales Invoice", credit_note))
		card = self.card()
		self.assertEqual(card["state"]["key"], "refunded")
		self.assertEqual({step["state"] for step in card["steps"]}, {"done"})

	def test_money_the_store_keeps_as_credit_is_said_so(self):
		pay(bill(self.order))
		self.ask()
		self.bring_back()
		self.assertEqual(self.steps()[-1][1], "current")

		with patch.object(return_requests, "read_kept_credit", side_effect=set):
			label, state = self.steps()[-1]
		self.assertEqual(state, "done")
		self.assertIn("kept as credit for you", label)

	def test_what_comes_off_an_unpaid_invoice_is_never_said_refunded(self):
		bill(self.order)
		self.ask()
		self.bring_back()

		card = self.card()
		self.assertEqual(card["state"]["key"], "received")
		self.assertNotIn("refunded", card["steps"][-1]["label"])

	def test_a_refusal_ends_the_walk_with_the_stores_words(self):
		self.ask()
		self.answer(False, "It was <i>worn</i>.")

		card = self.card()
		self.assertEqual((card["state"]["key"], card["answer"]), ("refused", "It was worn."))
		self.assertEqual(len(card["steps"]), 2)
		self.assertTrue(self.view()["can_return"])
		with self.assertRaises(frappe.ValidationError):
			self.answer(True)

	def test_the_buyer_changes_their_mind_until_the_goods_are_back(self):
		self.ask(qty=2)
		request = self.get_request().name
		self.assertFalse(self.view()["can_return"])

		shop_orders.cancel_return_request(self.order.name, request)
		self.assertEqual(self.get_request().status, CANCELLED)
		self.assertTrue(self.view()["can_return"])
		self.assertEqual(self.view()["returns"], [])

		frappe.db.set_value(DOCTYPE, request, "status", RECEIVED)
		frappe.set_user(self.shopper)
		with self.assertRaises(frappe.ValidationError):
			shop_orders.cancel_return_request(self.order.name, request)

	def test_a_return_note_undone_waits_for_the_goods_again(self):
		self.ask()
		self.answer(True)
		note = self.bring_back()
		self.assertEqual(self.get_request().status, RECEIVED)

		note.cancel()
		request = self.get_request()
		self.assertEqual((request.status, request.return_delivery_note), (ACCEPTED, None))

	def test_an_ordinary_return_note_touches_no_request(self):
		"""A return made by the office with no request asked, and one of another parcel."""
		self.ask()
		self.answer(False)
		self.bring_back()

		self.assertEqual(self.get_request().status, REFUSED)

	def make_priced_order(self, items, taxes=(), currency="CHF"):
		"""An order as the ERP keeps it: `items` are (name, qty, rate, its own tax rates)."""
		return SimpleNamespace(
			items=[
				frappe._dict(name=name, qty=qty, rate=rate, amount=qty * rate, item_tax_rate=json.dumps(own))
				for name, qty, rate, own in items
			],
			total=sum(qty * rate for _name, qty, rate, _own in items),
			taxes=[
				frappe._dict(
					description=account,
					account_head=account,
					charge_type="On Net Total",
					rate=rate,
					tax_amount=amount,
				)
				for account, rate, amount in taxes
			],
			shipping_rule=None,
			currency=currency,
			precision=lambda _field: 2,
			is_rounded_total_disabled=lambda: False,
		)

	def test_what_a_refund_gives_back_counts_the_discount(self):
		order = self.make_priced_order([("a", 2, 100.0, {})])
		with patch.object(return_requests, "get_order_discount_rows", return_value=[{"amount": 20.0}]):
			self.assertEqual(estimate_refund(order, [{"so_detail": "a", "qty": 1}]), 90.0)

	def test_what_a_refund_gives_back_is_the_credit_note_to_come(self):
		"""Each article gives back its own tax, never the order's average, and the sum is rounded as the ERP rounds it."""
		frappe.db.set_value("Currency", "CHF", "smallest_currency_fraction_value", 0.05)
		order = self.make_priced_order(
			[
				("a", 2, 40.0, {"VAT 8.1%": 8.1, "VAT 2.6%": 0}),
				("b", 1, 20.0, {"VAT 8.1%": 0, "VAT 2.6%": 2.6}),
			],
			[("VAT 8.1%", 8.1, 6.48), ("VAT 2.6%", 2.6, 0.52)],
		)
		with patch.object(return_requests, "get_order_discount_rows", return_value=[]):
			self.assertEqual(estimate_refund(order, [{"so_detail": "a", "qty": 1}]), 43.25)
			self.assertEqual(estimate_refund(order, [{"so_detail": "b", "qty": 1}]), 20.5)
			order.is_rounded_total_disabled = lambda: True
			self.assertEqual(estimate_refund(order, [{"so_detail": "b", "qty": 1}]), 20.52)


class TestTheOrderPage(ReturnCase):
	def test_a_cash_on_delivery_order_sent_back_asks_for_nothing_more(self):
		self.order.db_set("custom_ecommerce_payment_mode", "COD")
		view, asks = self.view(), "Pay when your package arrives"
		view["payment_summary"]["state_key"] = "cod"
		starter = frappe.get_app_path("commera", "themes", "commera_standard")
		page = load_page_controller([starter], "pages/account/orders/detail.html")
		for due, shown in ((ITEM_RATE, True), (0.0, False)):
			view["payment_summary"]["cod_due_amount"] = due
			with patch.object(page, "build_order_detail_view", return_value=view):
				self.assertEqual(asks in self.render(), shown, due)

	def test_an_order_refunded_opens_in_the_language_of_the_buyer(self):
		"""The day of the refund, already written for the page, was read back as a date: « 25 décembre 2026 » is none."""
		invoice = bill(self.order)
		pay(invoice)
		self.ask(qty=2)
		self.bring_back(qty=2)
		frappe.set_user("Administrator")
		pay(frappe.get_doc("Sales Invoice", self.get_request().credit_note))
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		for language in ("en", "fr"):
			frappe.local.lang = language
			view = self.view()
			self.assertEqual(view["payment_summary"]["state_key"], "refunded", language)
			self.assertTrue(view["stepper"][-1]["date"], language)
			self.assertIn(view["stepper"][-1]["date"], self.render(), language)

	def test_the_page_offers_the_return_until_the_last_day(self):
		view = self.view()
		self.assertIn(str(add_days(now_datetime(), 29).year), view["return_label"])

		html = self.render()
		self.assertIn("data-return-drawer", html)
		self.assertIn("data-order-return", html)

	def test_the_drawer_reads_all_the_shop_works_out_for_it(self):
		"""The coin the refund is rounded to stayed on the server: the drawer said 64.86 for a credit note of 64.85."""
		html = self.render()
		[given] = re.findall(r"x-data='order_detail\((.*?)\)'", html)
		drawer = json.loads(unescape(given))["returns"]
		frappe.set_user(self.shopper)
		told = return_requests.describe_options(self.order.name, [self.item_code])
		for key in ("refund_method", "exchange", "refunds", "coin"):
			self.assertEqual(drawer.get(key), told[key], key)

	def test_a_store_without_returns_draws_no_button(self):
		self.set_store(custom_online_returns_off=1)

		html = self.render()
		self.assertNotIn("data-return-drawer", html)
		self.assertNotIn("data-order-return", html)

	def test_the_request_shows_its_card_and_what_the_buyer_typed_stays_text(self):
		self.ask()
		self.get_request().db_set("answer", "<script>x()</script>")

		html = self.render()
		self.assertIn(f'data-return-card="{self.get_request().name}"', html)
		self.assertNotIn("Return requested", html, "the card says it, and what it becomes")
		self.assertNotIn("<script>x()</script>", html)

	def test_one_parcel_tells_where_the_order_is(self):
		view = self.view()
		self.assertTrue(view["parcel_tells"])
		self.assertEqual([step["done"] for step in view["packages"][0]["steps"]], [True] * 4)
		self.assertGreater(view["payment_summary"]["cod_due_amount"], 0)
		html = self.render()
		self.assertIn("data-order-parcel", html)
		self.assertEqual(html.count("Pay on delivery"), 1)

	def test_the_pdfs_of_the_order_are_the_accounts_own(self):
		invoice = bill(self.order)

		urls = [paper["url"] for paper in self.view()["papers"]]
		self.assertEqual(len(urls), 2)
		self.assertIn(invoice.name, urls[0])
		self.assertIn(self.note.name, urls[1])
		self.assertIn(urls[0].replace("&", "&amp;"), self.render())

	def test_a_guest_with_the_orders_link_gets_neither_pdf_nor_return(self):
		bill(self.order)
		key = set_order_access_key(self.order)
		frappe.set_user("Guest")
		view = build_order_detail_view(self.order.name, key)

		self.assertEqual((view["papers"], view["returns"], view["buy_again"]), ([], [], None))


class TestBuyAgain(ReturnCase):
	def lines(self, listed, stocks=None, unavailable=(), unticked=()):
		stock = {"stock_qty": 1} if stocks is None else stocks
		frappe.set_user(self.shopper)
		with (
			patch("commera.buy_again.get_listed_items", return_value=set(listed)),
			patch("commera.buy_again.MarketPrices") as prices,
			patch(
				"commera.buy_again.get_available_stocks",
				side_effect=lambda codes, _w: {c: stock for c in codes},
			),
			patch("commera.buy_again.get_item_sources", return_value=[]),
			patch("commera.buy_again.get_variants_off_sale", return_value=set(unticked)),
		):
			prices.current.return_value.get_unavailable.return_value = set(unavailable)
			return build_order_detail_view(self.order.name)["buy_again"]

	def test_what_is_still_sold_goes_back_to_the_cart_up_to_the_stock(self):
		self.assertEqual(
			self.lines([self.item_code]), {"lines": [{"item_code": self.item_code, "qty": 1}], "left_out": []}
		)
		self.assertEqual(self.lines([self.item_code], {"unlimited": True})["lines"][0]["qty"], 2)

	def test_what_is_no_longer_sold_is_said(self):
		for asked in (
			{"listed": []},
			{"listed": [self.item_code], "stocks": {"stock_qty": 0}},
			{"listed": [self.item_code], "unavailable": [self.item_code]},
			{"listed": [self.item_code], "unticked": [self.item_code]},
		):
			with self.subTest(**asked):
				result = self.lines(**asked)
				self.assertEqual(result["lines"], [])
				self.assertEqual(len(result["left_out"]), 1)
