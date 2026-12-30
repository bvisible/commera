# //// Neoffice — added file (no upstream equivalent)
"""What the after-sales page of the account says of the shop, read by its buyer, by another one and by a visitor."""

import frappe
from frappe.utils import add_days, getdate, now_datetime

from commera.orders.return_doors import get_returns, is_offered
from commera.orders.return_requests import answer_request
from commera.sdk import STORE_ORDER_TYPE
from commera.tests.test_account_papers import bill
from commera.tests.test_admin_orders import make_test_sales_order
from commera.tests.test_return_requests import REASONS, ReturnCase


class TestTheDoors(ReturnCase):
	def setUp(self):
		super().setUp()
		self.order.db_set("order_type", STORE_ORDER_TYPE)

	def read(self, user=None):
		frappe.set_user(user or self.shopper)
		return get_returns()

	def test_it_counts_what_may_still_come_back_and_until_when(self):
		returnable = self.read()["returnable"]
		self.assertEqual(
			(returnable["count"], returnable["until"]), (2, getdate(add_days(now_datetime(), 29)))
		)
		[order] = returnable["orders"]
		self.assertEqual((order["name"], order["until"]), (self.order.name, returnable["until"]))
		self.assertIn(f"order_id={self.order.name}&return=1", returnable["url"])
		[item] = order["items"]
		self.assertIn(f"&return=1&item={self.item_code}", item["url"])

	def test_the_order_whose_delay_ends_first_comes_first(self):
		second = make_test_sales_order("Shopping Cart")
		second.db_set({"owner": self.shopper, "order_type": STORE_ORDER_TYPE})
		self.deliver(second).db_set("custom_delivered_at", add_days(now_datetime(), -10))
		returnable = self.read()["returnable"]
		self.assertEqual([order["name"] for order in returnable["orders"]], [second.name, self.order.name])
		self.assertEqual((returnable["count"], returnable["until"]), (4, returnable["orders"][0]["until"]))
		self.assertIsNone(returnable["url"], "the buyer says which one")

	def test_a_request_is_followed_there_until_it_is_over(self):
		self.ask()
		[request] = self.read()["requests"]
		self.assertEqual((request["state"]["tone"], request["meta_short"]), ("amber", self.order.name))
		self.assertIn(REASONS[0], request["meta"])
		self.assertIn(self.order.name, request["url"])
		frappe.set_user("Administrator")
		bill(self.order)
		answer_request(self.get_request().name, True)
		self.assertEqual(self.read()["requests"][0]["state"]["tone"], "blue")

	def test_nobody_reads_the_orders_of_another(self):
		self.ask()
		self.assertEqual(self.read(self.other), {"returnable": None, "requests": []})
		self.assertIsNone(self.read("Guest"))

	def test_a_shop_that_takes_nothing_back_has_no_door_there(self):
		frappe.set_user(self.shopper)
		self.assertTrue(is_offered())
		self.ask()
		frappe.set_user("Administrator")
		self.set_store(custom_online_returns_off=1)
		self.assertEqual(len(self.read()["requests"]), 1, "what was asked is still followed")
		self.assertIsNone(self.read()["returnable"])
		self.assertIsNone(self.read(self.other))
		self.assertFalse(is_offered())

	def test_a_visitor_is_offered_nothing(self):
		frappe.set_user("Guest")
		self.assertFalse(is_offered())
