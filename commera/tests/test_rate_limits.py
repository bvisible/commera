import frappe
import frappe.rate_limiter  # //// Neoffice
from frappe.tests import IntegrationTestCase
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from commera import frappe15  # //// Neoffice
from commera.api.storefront.browser_cart import get_detail_for_cart_items, validate_cart_stock
from commera.api.storefront.orders import send_order_link
from commera.api.storefront.reviews import submit_review  # //// Neoffice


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

	# //// Neoffice — the Suite app adds `user_based` to Frappe 15's decorator before Commera loads. Commera took
	# that for Frappe 16 and left every method of the shop on one counter.
	def test_another_apps_graft_does_not_leave_the_shop_on_one_counter(self):
		shared = []

		def graft(key=None, limit=5, seconds=60, methods="ALL", ip_based=True, user_based=False):
			def decorator(fn):
				def wrapper(*args, **kwargs):
					shared.append(fn)
					if len(shared) > limit:
						raise frappe.RateLimitExceededError
					return fn(*args, **kwargs)

				return wrapper

			return decorator

		self.addCleanup(setattr, frappe.rate_limiter, "rate_limit", frappe.rate_limiter.rate_limit)
		frappe.rate_limiter.rate_limit = graft
		frappe15._rate_limit()
		browse, review = (self.limited(name) for name in ("browse", "review"))

		browse()
		browse()
		review()

		with self.assertRaises(frappe.RateLimitExceededError):
			browse()

	# //// Neoffice — Frappe 15.132 gives its own decorator `user_based`, not `endpoint`. Commera took it for Frappe 16,
	# `referral_links` could no longer be read, and with it no page of the site was drawn.
	def test_a_frappe_15_that_knows_user_based_still_takes_a_named_counter(self):
		def frappe_15_132(key=None, limit=5, seconds=60, methods="ALL", ip_based=True, user_based=False):
			return lambda fn: fn

		frappe_15_132.__module__ = "frappe.rate_limiter"
		self.addCleanup(setattr, frappe.rate_limiter, "rate_limit", frappe.rate_limiter.rate_limit)
		frappe.rate_limiter.rate_limit = frappe_15_132
		frappe15._rate_limit()
		counter = f"zz-{frappe.generate_hash(length=6)}"
		tries = [
			frappe.rate_limiter.rate_limit(limit=2, seconds=60, endpoint=counter)(lambda: "answered")
			for _method in range(2)
		]

		self.assertEqual([tries[0](), tries[1]()], ["answered", "answered"])

		with self.assertRaises(frappe.RateLimitExceededError):
			tries[0]()

	def limited(self, name):
		def method():
			return name

		method.__module__ = "commera.tests.test_rate_limits"
		method.__qualname__ = f"{name}_{frappe.generate_hash(length=6)}"
		return frappe.rate_limiter.rate_limit(limit=2, seconds=60)(method)

	def test_a_limited_method_refuses_past_its_limit(self):
		order_lookup = {"order_number": "SAL-ORD-ZZ-NONE", "email": "zz@example.com"}
		for _attempt in range(10):
			self.call(send_order_link, **order_lookup)

		with self.assertRaises(frappe.RateLimitExceededError):
			self.call(send_order_link, **order_lookup)

	# //// Neoffice — ours: the guest stock and price checks are rate limited (upstream: no limit).
	def test_the_stock_and_price_checks_of_a_guest_cart_are_limited(self):
		for method in (get_detail_for_cart_items, validate_cart_stock):
			frappe.local.request_ip = f"10.{frappe.generate_hash(length=6)}"
			with self.subTest(method=method.__name__):
				for _attempt in range(300):
					self.call(method, items=[])

				with self.assertRaises(frappe.RateLimitExceededError):
					self.call(method, items=[])
