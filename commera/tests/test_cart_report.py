# //// Neoffice — added file (no upstream equivalent)
"""Each cart is counted once, on the day it was started, and says whether it became an order (analytics/carts.py)."""

from unittest.mock import patch

import frappe
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.utils.data import add_days, getdate, now_datetime

from commera import closure, refunds
from commera.analytics import carts
from commera.api.admin.neo_carts import get_cart
from commera.api.admin.orders import get_orders
from commera.api.admin.shop_reports import get_cart_report
from commera.checkout import jobs
from commera.commera.doctype.commera_cart.commera_cart import (
	ABANDONED_GUEST_CART_DAYS,
	clear_ordered_cart,
	delete_abandoned_guest_carts,
	get_session_cart,
	keep_guest_cart,
)
from commera.orders.status import update_sales_order_ecommerce_status
from commera.platform.compat import make_sales_invoice
from commera.platform.roles import COMMERA_ADMIN, COMMERA_USER
from commera.sdk import cart as cart_sdk
from commera.tests import test_server_cart as server_carts
from commera.tests.shop_support import TRADE_SHOP, use_shop
from commera.tests.test_discount_codes import CAP_RATE, SHIRT_RATE, DiscountCodeTestCase

MERCHANT = "cart-report-merchant@example.com"


class TestCartReport(DiscountCodeTestCase):
	set_sale_price_list = server_carts.TestServerCart.set_sale_price_list
	create_shopper = server_carts.TestServerCart.create_shopper
	use_guest_cart = server_carts.TestServerCart.use_guest_cart

	def setUp(self):
		super().setUp()
		sale_price_list = frappe.db.get_single_value("Commera Settings", "sale_price_list")
		self.addCleanup(self.set_sale_price_list, sale_price_list)
		self.set_sale_price_list(self.price_list)
		server_carts.list_items(self.shirt, self.cap)
		self.shopper = self.create_shopper()
		self.read_only_the_carts_of_this_test()
		frappe.set_user(self.shopper)

	def read_only_the_carts_of_this_test(self):
		"""The site may hold real carts, and it holds those of the test before."""
		frappe.db.delete(carts.RECORD)
		others = [*frappe.get_all("Quotation", {"order_type": "Shopping Cart"}, pluck="name"), ""]
		get_query = carts.FormerCarts.get_query
		only_new = patch.object(
			carts.FormerCarts,
			"get_query",
			lambda source: get_query(source).where(source.quotation.name.notin(others)),
		)
		self.enterContext(only_new)

	def create_price_list(self, name: str) -> str:
		values = {"price_list_name": name, "currency": self.currency, "selling": 1, "enabled": 1}
		return frappe.get_doc({"doctype": "Price List", **values}).insert(ignore_permissions=True).name

	def add(self, item_code: str, qty: int = 1, **line):
		return cart_sdk.add_lines([{"item_code": item_code, "qty": qty, **line}])

	def read(self, start=None, end=None, shop=None) -> dict:
		report = carts.get_cart_report(start or getdate(), end or getdate(), shop)
		totals = {"ordered": 0, "left": 0, "ordered_amount": 0.0, "left_amount": 0.0}
		for day in report["days"].values():
			for key in totals:
				totals[key] += day[key]
		return {**totals, "biggest": report["biggest"]}

	def counts(self, **kwargs) -> tuple:
		report = self.read(**kwargs)
		return report["ordered"], report["left"]

	def order_the_cart(self, lines: dict, *, submit=True, **quoted):
		"""What the checkout does once the payment is in: the quotation, its order, then the cart is cleared."""
		shopper = frappe.session.user
		frappe.set_user("Administrator")
		quotation = quoted.get("quotation") or self.create_quotation(lines, **quoted)
		order = self.place_order(quotation)
		if submit:
			order.submit()
		clear_ordered_cart(quotation, shopper)
		frappe.set_user(shopper)
		return quotation, order

	def test_a_cart_counts_once_however_often_the_shopper_comes_back(self):
		self.add(self.shirt)
		self.add(self.shirt)
		self.add(self.cap)

		report = self.read()

		self.assertEqual((report["ordered"], report["left"]), (0, 1))
		self.assertEqual(report["left_amount"], 2 * SHIRT_RATE + CAP_RATE)

	def test_a_cart_the_shopper_emptied_is_not_counted(self):
		line = self.add(self.shirt)["lines"][0]

		cart_sdk.remove_lines([line["line_id"]])

		self.assertEqual(self.counts(), (0, 0))

	def test_an_order_closes_the_cart_and_the_next_one_is_another(self):
		self.add(self.shirt)
		quotation, _order = self.order_the_cart({self.shirt: 1})
		self.assertEqual(self.counts(), (1, 0))

		self.add(self.cap)

		report = self.read()
		self.assertEqual((report["ordered"], report["left"]), (1, 1))
		self.assertEqual(report["ordered_amount"], quotation.base_total)
		self.assertEqual(report["left_amount"], CAP_RATE)

	def test_a_quote_the_merchant_revised_counts_at_its_last_prices(self):
		self.add(self.shirt)
		quotation, _order = self.order_the_cart({self.shirt: 1})
		frappe.db.set_value("Quotation", quotation.name, "base_total", 600)

		self.assertEqual(self.read()["ordered_amount"], 600)

	def test_an_order_stands_even_if_its_cart_cannot_be_recorded(self):
		self.add(self.shirt)
		with patch.object(carts, "change", side_effect=RuntimeError("no table")):
			quotation, _order = self.order_the_cart({self.shirt: 1})

		self.assertTrue(frappe.db.exists("Sales Order Item", {"prevdoc_docname": quotation.name}))
		self.assertFalse(get_session_cart().lines)

	def test_a_deadlock_is_left_to_whoever_plays_the_request_again(self):
		"""It has undone the whole transaction: carrying on would answer that a lost cart was saved."""
		with patch.object(carts, "write", side_effect=frappe.QueryDeadlockError):
			with self.assertRaises(frappe.QueryDeadlockError):
				self.add(self.shirt)

	def test_a_cart_filled_before_the_records_counts_when_it_is_ordered(self):
		self.add(self.shirt)
		frappe.db.delete(carts.RECORD)
		self.use_guest_cart()
		self.add(self.cap)
		frappe.set_user(self.shopper)

		quotation, _order = self.order_the_cart({self.shirt: 1})

		report = self.read()
		self.assertEqual((report["ordered"], report["left"]), (1, 1))
		self.assertEqual(report["ordered_amount"], quotation.base_total)

	def test_a_checkout_begun_before_the_records_is_one_cart_with_the_record_it_got_since(self):
		frappe.set_user("Administrator")
		quotation = self.create_quotation({self.shirt: 1})
		quotation.db_set({"commera_market": "primary", "creation": add_days(now_datetime(), -1)})
		frappe.set_user(self.shopper)
		self.add(self.shirt)
		self.assertEqual(self.counts(), (0, 1))
		self.assertIsNone(carts.get_former_cart(quotation.name))

		self.order_the_cart({self.shirt: 1}, quotation=quotation)

		self.assertEqual(self.counts(), (1, 0))

	def test_an_order_still_in_draft_is_an_order(self):
		"""Cash on delivery: the order stays a draft until the merchant confirms it, and its quotation says « Open »."""
		self.add(self.shirt)

		self.order_the_cart({self.shirt: 1}, submit=False)

		self.assertEqual(self.counts(), (1, 0))

	def test_an_order_cancelled_since_did_not_convert_the_cart(self):
		self.add(self.shirt)
		_quotation, order = self.order_the_cart({self.shirt: 1})

		frappe.set_user("Administrator")
		order.reload()
		order.cancel()

		self.assertEqual(self.counts(), (0, 1))

	def test_an_order_credited_since_did_not_convert_the_cart(self):  # role-check: ok the order is the decor
		"""Every order paid online is invoiced at once: cancelled, it stays submitted, and its quotation « Ordered »."""
		self.add(self.shirt)
		_quotation, order = self.order_the_cart({self.shirt: 1})
		self.assertEqual(self.counts(), (1, 0))

		frappe.set_user("Administrator")
		invoice = make_sales_invoice(order.name, ignore_permissions=True)
		invoice.insert(ignore_permissions=True)
		invoice.submit()
		refunds.credit_the_rest(order.name)
		refunds.close_order(order)
		update_sales_order_ecommerce_status(order.name)

		self.assertEqual(
			frappe.db.get_value("Sales Order", order.name, ["docstatus", "status"]), (1, "Closed")
		)
		self.assertEqual(self.counts(), (0, 1))

	def test_a_discount_changes_the_amount_of_no_cart_ordered_or_left(self):
		frappe.set_user("Administrator")
		code = self.create_code(percentage=50, item_codes=(self.shirt,))
		frappe.set_user(self.shopper)
		self.add(self.shirt)

		quotation, _order = self.order_the_cart({self.shirt: 1}, codes=[code])

		self.assertEqual(quotation.base_total, SHIRT_RATE / 2)
		self.assertEqual(self.read()["ordered_amount"], SHIRT_RATE)

	def test_what_was_not_ticked_waits_without_making_a_second_cart(self):
		self.add(self.shirt)
		self.add(self.cap, selected=0)

		self.order_the_cart({self.shirt: 1})

		self.assertEqual([row.item_code for row in get_session_cart().lines], [self.cap])
		self.assertEqual(self.counts(), (1, 0))

	def test_a_visitor_s_cart_still_counts_once_deleted(self):
		self.use_guest_cart()
		self.add(self.shirt)
		old = add_days(now_datetime(), -ABANDONED_GUEST_CART_DAYS - 1)
		cart = get_session_cart().name
		frappe.db.set_value("Commera Cart", cart, "modified", old, update_modified=False)

		with patch.object(frappe.db, "commit"):
			delete_abandoned_guest_carts()

		self.assertFalse(frappe.db.exists("Commera Cart", cart))
		self.assertEqual(self.counts(), (0, 1))

	def test_signing_in_does_not_make_a_second_cart(self):
		self.use_guest_cart()
		self.add(self.shirt)

		frappe.set_user(self.shopper)
		keep_guest_cart()

		[row] = self.read()["biggest"]
		self.assertEqual(self.counts(), (0, 1))
		self.assertEqual(row["buyer"], "ZZ Cart")

	def test_two_carts_joined_at_sign_in_are_one_started_with_the_older(self):
		token = frappe.generate_hash(length=32)
		self.use_guest_cart(token)
		self.add(self.shirt)
		yesterday = add_days(now_datetime(), -1)
		frappe.db.set_value(carts.RECORD, {"checked_out": 0}, "started_on", yesterday)
		frappe.set_user(self.shopper)
		self.add(self.cap)
		self.use_guest_cart(token)

		frappe.set_user(self.shopper)
		keep_guest_cart()

		self.assertEqual(self.counts(), (0, 0))
		report = self.read(start=getdate(yesterday))
		self.assertEqual((report["left"], report["left_amount"]), (1, SHIRT_RATE + CAP_RATE))

	def make_former_cart(self, day, **values):
		quotation = self.create_quotation({self.shirt: 1})
		frappe.db.set_value("Quotation", quotation.name, {"transaction_date": day, **values})
		return quotation

	def test_the_former_carts_count_beside_the_records(self):  # role-check: ok quotations are the decor
		"""Commera writes a quotation at the checkout too: from the first record on, only the records are read."""
		frappe.set_user("Administrator")
		day = getdate("2031-03-10")
		for offset, ordered in ((-2, False), (-2, True), (0, False)):
			quotation = self.create_quotation({self.shirt: 1})
			if ordered:
				self.place_order(quotation)
			frappe.db.set_value("Quotation", quotation.name, "transaction_date", add_days(day, offset))
		self.assertEqual(self.counts(start=add_days(day, -5), end=day), (1, 2))

		frappe.set_user(self.shopper)
		self.add(self.cap)
		frappe.set_user("Administrator")
		self.make_former_cart(day, docstatus=1, status="Open")

		self.assertEqual(self.counts(start=add_days(day, -5), end=day), (1, 2))
		self.assertEqual(self.read()["left_amount"], CAP_RATE)

	def test_the_former_drafts_a_job_deleted_still_count(self):  # role-check: ok a job is Administrator
		frappe.set_user("Administrator")
		day = getdate("2031-03-10")
		quotation = self.make_former_cart(day, owner=self.shopper, creation="2001-01-01 10:00:00")
		before = self.read(start=day, end=day)
		self.assertEqual((before["left"], before["left_amount"]), (1, quotation.base_total))

		# The clone holds real drafts: only the one of the test is old enough.
		with patch.object(jobs, "add_to_date", return_value="2001-01-02 00:00:00"):
			jobs.delete_old_draft_quotations()

		self.assertFalse(frappe.db.exists("Quotation", quotation.name))
		after = self.read(start=day, end=day)
		self.assertEqual(after["biggest"][0].pop("buyer"), "ZZ Cart")
		before["biggest"][0].pop("buyer")
		self.assertEqual(after, before)

	def test_a_draft_of_commera_leaves_no_second_cart(self):  # role-check: ok the draft is the decor
		self.add(self.shirt)
		frappe.set_user("Administrator")
		draft = self.create_quotation({self.shirt: 1})

		self.assertIsNone(carts.get_former_cart(draft.name))

	def test_the_biggest_carts_left_say_who_what_and_how_much(self):
		self.add(self.shirt, 3)
		self.add(self.cap)
		self.use_guest_cart()
		self.add(self.cap, 2)

		biggest = self.read()["biggest"]

		self.assertEqual([row["amount"] for row in biggest], [3 * SHIRT_RATE + CAP_RATE, 2 * CAP_RATE])
		self.assertEqual([row["buyer"] for row in biggest], ["ZZ Cart", None])
		self.assertEqual(
			biggest[0]["items"], [{"title": self.shirt, "qty": 3.0}, {"title": self.cap, "qty": 1.0}]
		)
		self.assertEqual(biggest[0]["more"], 0)

	def test_a_shop_reads_its_own_carts(self):
		self.add(self.shirt)
		with patch("commera.shop.refuse_unsold"):
			use_shop(self)
			self.add(self.cap)

			self.assertEqual(self.counts(), (0, 2))
			self.assertEqual(self.read(shop=TRADE_SHOP)["left_amount"], CAP_RATE)

	def test_an_account_that_is_deleted_leaves_its_cart_without_a_name(self):
		self.add(self.shirt)

		frappe.set_user("Administrator")
		frappe.db.delete("Commera Cart", {"user": self.shopper})
		frappe.delete_doc("User", self.shopper, ignore_permissions=True)

		self.assertEqual(frappe.get_all(carts.RECORD, pluck="user"), [None])
		self.assertEqual(self.counts(), (0, 1))

	def test_only_the_buyer_field_names_the_shopper(self):
		"""The fields every document has would name them for ever: an account that is deleted empties `user` alone."""
		self.add(self.shirt)
		self.order_the_cart({self.shirt: 1})
		self.add(self.cap)

		writers = frappe.get_all(carts.RECORD, fields=["owner", "modified_by"], as_list=True)

		self.assertEqual([set(row) for row in writers], [{"Administrator"}] * 2)

	def test_a_cart_forgets_its_buyer_after_a_while_and_still_counts(self):
		self.add(self.shirt)
		old = add_days(now_datetime(), -carts.BUYER_KEPT_DAYS - 1)
		frappe.db.set_value(carts.RECORD, {"checked_out": 0}, "last_activity_on", old)
		self.use_guest_cart()
		self.add(self.cap)
		frappe.db.set_value(carts.RECORD, {"amount": CAP_RATE}, "user", self.shopper)

		carts.forget_old_buyers()

		self.assertEqual([row["buyer"] for row in self.read()["biggest"]], [None, "ZZ Cart"])

	def test_a_visitor_s_record_follows_a_cart_that_had_none(self):
		self.use_guest_cart()
		self.add(self.shirt)

		carts.join(get_session_cart().name, "ACCOUNT-CART")

		self.assertEqual(frappe.get_all(carts.RECORD, pluck="name"), ["ACCOUNT-CART"])

	def test_a_cart_in_a_currency_without_a_rate_counts_without_an_amount(self):
		self.addCleanup(carts.get_rate_to_store_currency.clear_cache)
		self.assertEqual(carts.get_rate_to_store_currency(carts.get_store_currency()), 1.0)
		with patch("erpnext.setup.utils.get_exchange_rate", return_value=0.0) as asked:
			self.assertEqual(carts.get_rate_to_store_currency("XTS"), 0.0)
			self.assertEqual(carts.get_rate_to_store_currency("XTS"), 0.0)
		self.assertEqual(asked.call_count, 1, "a shopper waits for the rate at each click")

	def test_a_cart_in_another_currency_counts_in_the_one_of_the_store(self):
		with patch.object(carts, "get_rate_to_store_currency", return_value=0.5):
			self.add(self.shirt)

		self.assertEqual(self.read()["left_amount"], SHIRT_RATE / 2)

	def test_a_cart_is_priced_in_its_own_shop_and_not_in_the_one_of_the_request(self):
		"""A password sign-in joins the carts before the request knows its shop."""
		self.set_price(self.shirt, self.create_price_list("ZZ Trade Prices"), 60)
		line = frappe._dict(item_code=self.shirt, qty=1)
		lists = {TRADE_SHOP: "ZZ Trade Prices"}
		with patch("commera.shop.get_price_list_of", side_effect=lists.get):
			self.assertEqual(carts.get_goods_amount([line], TRADE_SHOP), 60)
			self.assertEqual(carts.get_goods_amount([line], ""), SHIRT_RATE)

	def test_a_record_that_fails_never_costs_the_shopper_their_cart(self):
		with patch.object(carts, "get_goods_amount", side_effect=lambda lines: frappe.throw("No price")):
			self.add(self.shirt)

		self.assertNotIn("No price", str(frappe.local.message_log))
		self.assertEqual([row.item_code for row in get_session_cart().lines], [self.shirt])
		self.assertEqual(self.counts(), (0, 0))

	def test_the_merchant_reads_the_report_and_a_shopper_does_not(self):
		self.add(self.shirt)
		with self.assertRaises(frappe.PermissionError):
			get_cart_report(days=7)

		frappe.set_user("Administrator")
		create_user(MERCHANT, COMMERA_ADMIN)
		frappe.set_user(MERCHANT)
		report = get_cart_report(days=7)

		self.assertEqual(report["created"], {"count": 1, "amount": SHIRT_RATE})
		self.assertEqual(report["left"], {"count": 1, "amount": SHIRT_RATE})
		self.assertEqual(report["ordered"], {"count": 0, "amount": 0.0})
		self.assertEqual([row["left"] for row in report["series"]], [0] * 6 + [1])

	# The tab « Carts » of the orders, where the merchant reads them one by one (api/admin/neo_carts.py).

	def act_as_the_merchant(self) -> None:
		frappe.set_user("Administrator")
		create_user(MERCHANT, COMMERA_ADMIN)
		frappe.set_user(MERCHANT)

	def begin_the_checkout(self, **values) -> str:
		"""The checkout this request's shopper left, as the page leaves it (abandoned_checkout/tracker.py)."""
		cart, shopper = get_session_cart().name, frappe.session.user
		frappe.set_user("Administrator")
		row = {
			"doctype": "Commera Abandoned Checkout",
			"cart": cart,
			"email": "essais+cart@neoemail.ch",
			"customer_name": "ZZ Visitor",
			"status": "Abandoned",
			"recovery_email_status": "Not Sent",
			"recovery_token": frappe.generate_hash(length=20),
			"last_activity_at": now_datetime(),
			**values,
		}
		checkout = frappe.get_doc(row).insert(ignore_permissions=True, ignore_mandatory=True)
		frappe.set_user(shopper)
		return checkout.name

	def read_the_tab(self, **asked) -> dict:
		self.act_as_the_merchant()
		return get_orders(status="carts", **asked)

	def test_the_tab_lists_the_carts_nobody_ordered_the_last_touched_first(self):
		self.add(self.shirt)
		self.order_the_cart({self.shirt: 1})
		self.add(self.shirt, 2)
		frappe.db.set_value(
			carts.RECORD, {"checked_out": 0}, "last_activity_on", add_days(now_datetime(), -1)
		)
		self.use_guest_cart()
		self.add(self.cap)

		page = self.read_the_tab()

		self.assertEqual([row["buyer"] for row in page["carts"]], [None, "ZZ Cart"])
		self.assertEqual([row["amount"] for row in page["carts"]], [CAP_RATE, 2 * SHIRT_RATE])
		self.assertEqual((page["total"], page["orders"]), (2, []))
		self.assertIn("to_ship", page["tab_counts"])
		self.assertEqual(len(get_orders(status="carts", page_length=1, start=1)["carts"]), 1)
		self.assertEqual(
			[row["buyer"] for row in get_orders(status="carts", search="zz ca")["carts"]], ["ZZ Cart"]
		)

	def test_a_visitor_is_known_by_the_checkout_they_left(self):
		self.use_guest_cart()
		self.add(self.shirt)
		checkout = self.begin_the_checkout()

		[row] = self.read_the_tab()["carts"]

		self.assertEqual((row["buyer"], row["email"]), ("ZZ Visitor", "essais+cart@neoemail.ch"))
		self.assertEqual((row["reminder"]["checkout"], row["reminder"]["can_send"]), (checkout, True))

	def test_a_reminder_is_offered_once_and_not_while_the_shop_is_closed(self):
		self.use_guest_cart()
		self.add(self.shirt)
		checkout = self.begin_the_checkout()
		self.act_as_the_merchant()

		def can_send() -> bool:
			return get_orders(status="carts")["carts"][0]["reminder"]["can_send"]

		closed = frappe._dict(by=closure.EVERY_SHOP, message="", ends=None)
		with patch.object(closure, "find", return_value=closed):
			self.assertFalse(can_send(), "its link leads to a closed shop")
		self.assertTrue(can_send())
		for values in ({"recovery_email_status": "Sent"}, {"status": "In Progress"}):
			before = frappe.db.get_value("Commera Abandoned Checkout", checkout, list(values), as_dict=True)
			frappe.db.set_value("Commera Abandoned Checkout", checkout, values)
			self.assertFalse(can_send(), values)
			frappe.db.set_value("Commera Abandoned Checkout", checkout, before)

	def test_the_window_holds_every_article_and_says_when_the_cart_is_gone(self):
		for item_code in (self.shirt, self.cap):
			self.add(item_code)
		key = get_session_cart().name
		self.act_as_the_merchant()

		cart = get_cart(key)

		self.assertEqual({row["title"] for row in cart["articles"]}, {self.shirt, self.cap})
		self.assertEqual(cart["amount"], SHIRT_RATE + CAP_RATE)
		frappe.db.delete(carts.RECORD, {"name": key})
		with self.assertRaises(frappe.DoesNotExistError):
			get_cart(key)

	def test_a_draft_quotation_of_the_former_shop_is_a_cart_too(
		self,
	):  # role-check: ok the draft is the decor
		frappe.set_user("Administrator")
		quotation = self.create_quotation({self.shirt: 1})

		[row] = self.read_the_tab()["carts"]

		self.assertEqual((row["key"], row["amount"]), (quotation.name, SHIRT_RATE))
		self.assertEqual(get_cart(quotation.name)["articles"], [{"title": self.shirt, "qty": 1.0}])

	def test_whoever_ships_the_orders_does_not_read_the_carts(self):
		self.add(self.shirt)
		frappe.set_user("Administrator")
		create_user("cart-shipper@example.com", COMMERA_USER, "Sales User")
		frappe.set_user("cart-shipper@example.com")

		self.assertNotIn("carts", get_orders(status="to_ship"), "the orders stay theirs")
		with self.assertRaises(frappe.PermissionError):
			get_orders(status="carts")
