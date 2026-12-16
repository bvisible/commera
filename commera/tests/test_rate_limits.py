import frappe
from frappe.tests import IntegrationTestCase
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from commera.api.cart import get_detail_for_cart_items, validate_cart_stock
from commera.api.order_link import send_order_link
from commera.api.reviews import submit_review  # //// Neoffice


class TestRateLimits(IntegrationTestCase):
	def setUp(self):
		frappe.local.request = Request(EnvironBuilder(path="/api/v2/method/commera").get_environ())
		self.addCleanup(delattr, frappe.local, "request")
		frappe.local.request_ip = f"10.{frappe.generate_hash(length=6)}"
		self.addCleanup(delattr, frappe.local, "request_ip")
		self.addCleanup(frappe.cache.delete_keys, f"rl:*{frappe.local.request_ip}*")
		frappe.set_user("Guest")
		self.addCleanup(frappe.set_user, "Administrator")

	def call(self, method, **kwargs):
		frappe.form_dict.clear()
		frappe.form_dict.update(kwargs)
		return method(**kwargs)

	# //// Neoffice — /api/v2 sends no `cmd`: Frappe 15 counted every method of the shop on one counter.
	def test_each_method_has_its_own_counter(self):
		for _attempt in range(10):
			self.call(get_detail_for_cart_items, items=[])

		self.call(send_order_link, order_number="SAL-ORD-ZZ-NONE", email="zz@example.com")

	# //// Neoffice — the case seen on screen: a customer who had browsed was refused their review (ten an hour).
	def test_a_shopper_who_browsed_can_still_send_a_review(self):
		for _attempt in range(10):
			self.call(get_detail_for_cart_items, items=[])
		frappe.set_user("zz-shopper@example.com")

		# The method answers for itself: this product does not exist, and no limit refused the call first.
		with self.assertRaisesRegex(frappe.ValidationError, frappe._("Product not found")):
			self.call(submit_review, variant="ZZ-NONE", rating=5)

	def test_a_limited_method_refuses_past_its_limit(self):
		order_lookup = {"order_number": "SAL-ORD-ZZ-NONE", "email": "zz@example.com"}
		for _attempt in range(10):
			self.call(send_order_link, **order_lookup)

		with self.assertRaises(frappe.RateLimitExceededError):
			self.call(send_order_link, **order_lookup)

	def test_the_stock_and_price_checks_of_a_guest_cart_are_limited(self):
		for method in (get_detail_for_cart_items, validate_cart_stock):
			frappe.local.request_ip = f"10.{frappe.generate_hash(length=6)}"
			with self.subTest(method=method.__name__):
				for _attempt in range(300):
					self.call(method, items=[])

				with self.assertRaises(frappe.RateLimitExceededError):
					self.call(method, items=[])
