# //// Neoffice — added file (no upstream equivalent): what neo_sign_in_link.py keeps, and what it leaves alone
"""A visitor fills a cart, comes in by a link and finds it on the next page. Played by real requests, each on a connection of
its own, through Frappe's own link and its own password form: these tests commit, and take away what they made."""

import threading
from unittest.mock import patch

import frappe
from frappe.auth import LoginManager
from frappe.integrations.doctype.webhook import _add_webhook_to_queue
from frappe.tests.test_api import ThreadWithReturnValue, make_request
from frappe.utils import cint, get_test_client
from frappe.utils.password import update_password
from frappe.www.login import _generate_temporary_login_link

from commera.commera_ecommerce.doctype.commera_cart import commera_cart
from commera.guest import GUEST_CART_COOKIE, get_guest_cart_key
from commera.sdk import cart as cart_sdk
from commera.tests import test_server_cart as server_carts
from commera.tests.test_discount_codes import SHIRT_RATE, DiscountCodeTestCase

RESELLER_PRICES = "ZZ Sign In Link Prices"
RESELLER_RATE = 50.0
CART, RECORD = "Commera Cart", "Commera Cart Record"
SIGN_IN_COUNTER = "rl:frappe.www.login.login_via_key"
NOT_KEPT = "Cart of a sign-in by a link not kept"


def ask(method: str, path: str, **options):
	answer = get_test_client(use_cookies=False).open(path, method=method, **options)
	if answer.status_code >= 400:
		# Frappe 15 leaves the transaction of a GET that failed to the end of its connection, which the server closes
		frappe.db.close()
	return answer


def delete(doctype: str, *names: str | None):
	"""These records and no other: a filter left empty by a test that made nothing would take those of the site."""
	for name in filter(None, names):
		frappe.delete_doc(doctype, name, force=True, ignore_permissions=True, delete_permanently=True)
		subject = f"{frappe._(doctype)} {name}"
		frappe.db.delete(
			"Comment", {"reference_doctype": doctype, "comment_type": "Deleted", "subject": subject}
		)


class TestASignInByALinkKeepsTheCart(DiscountCodeTestCase):
	set_sale_price_list = server_carts.TestServerCart.set_sale_price_list
	create_shopper = server_carts.TestServerCart.create_shopper
	use_guest_cart = server_carts.TestServerCart.use_guest_cart

	@classmethod
	def setUpClass(cls):
		known = set(frappe.get_all("Price List", pluck="name"))
		super().setUpClass()
		values = {"price_list_name": RESELLER_PRICES, "currency": cls.currency, "selling": 1, "enabled": 1}
		if RESELLER_PRICES not in known:
			frappe.get_doc({"doctype": "Price List", **values}).insert(ignore_permissions=True)
		cls.addClassCleanup(cls.forget_the_price_lists, {cls.price_list, RESELLER_PRICES} - known)
		frappe.db.commit()  # nosemgrep: frappe-manual-commit  # a deadlock in one test must not undo it for the others

	@classmethod
	def forget_the_price_lists(cls, made: set[str]):
		frappe.set_user("Administrator")
		delete("Price List", *made)
		frappe.db.commit()  # nosemgrep: frappe-manual-commit

	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		super().setUp()
		self.discount, self.password = None, frappe.generate_hash(length=24)
		# ERPNext ties a buyer to the customer of their contact
		settings = {
			"Portal Settings": ("default_role", "Customer"),
			"Commera Settings": ("sale_price_list", self.price_list),
		}
		for doctype, (field, value) in settings.items():
			self.addCleanup(self.restore, doctype, field, frappe.db.get_single_value(doctype, field))
			self.set_setting(doctype, field, value)
		server_carts.list_items(self.shirt, self.cap)
		self.set_price(self.shirt, RESELLER_PRICES, RESELLER_RATE)
		self.shopper = self.create_shopper()
		update_password(self.shopper, self.password)
		self.addCleanup(self.purge)
		self.commit()

	def set_setting(self, doctype: str, field: str, value: str | None):
		frappe.db.set_single_value(doctype, field, value)
		frappe.clear_document_cache(doctype, doctype)

	def restore(self, doctype: str, field: str, value: str | None):
		frappe.db.rollback()
		self.set_setting(doctype, field, value)
		self.commit()

	def commit(self):
		frappe.set_user("Administrator")
		frappe.db.commit()  # nosemgrep: frappe-manual-commit  # the requests have a connection of their own

	def purge(self):
		frappe.db.rollback()
		frappe.set_user("Administrator")
		self.empty_the_carts()
		contacts = frappe.get_all("Contact Email", filters={"email_id": self.shopper}, pluck="parent")
		links = {"parenttype": "Contact", "parent": ("in", contacts), "link_doctype": "Customer"}
		customers = {
			self.customer.name,
			*frappe.get_all("Portal User", {"user": self.shopper}, pluck="parent"),
		}
		if contacts:
			customers.update(frappe.get_all("Dynamic Link", filters=links, pluck="link_name"))
		for customer in customers:
			frappe.db.set_value("Customer", customer, "customer_primary_contact", None)
		delete("Contact", *contacts)
		delete("Customer", *customers)
		delete("User", self.shopper)
		if self.discount:
			delete(
				"Coupon Code", *frappe.get_all("Coupon Code", {"pricing_rule": self.discount}, pluck="name")
			)
			delete("Pricing Rule", self.discount)
		for item in (self.shirt, self.cap):
			frappe.db.delete("Color Size Item", {"item_code": item})
			frappe.db.delete("Style Attribute Variant", {"item_style": item})
			frappe.db.delete("Bin", {"item_code": item})
			delete("Item", item)
		frappe.db.delete("Activity Log", {"user": self.shopper})
		self.commit()

	def empty_the_carts(self):
		for item in (self.shirt, self.cap):
			for cart in frappe.get_all("Commera Cart Line", filters={"item_code": item}, pluck="parent"):
				frappe.db.delete("Commera Cart Line", {"parent": cart})
				frappe.db.delete(CART, {"name": cart})
			frappe.db.delete(RECORD, {"contents": ("like", f"%{item}%")})

	# The visitor, the shopper, and the two doors.

	def create_code_once(self) -> str:
		"""10 off the whole cart. Its discount is taken away with the rest."""
		code = self.create_code(amount=10)
		self.discount = frappe.db.get_value("Coupon Code", {"coupon_code": code}, "pricing_rule")
		return code

	def fill(self, *lines: dict, code: str | None = None):
		cart_sdk.add_lines(list(lines))
		if code:
			cart_sdk.add_discount_code(code)
		self.commit()

	def a_visitor_fills_a_cart(self, *lines: dict, code: str | None = None) -> str:
		"""The token their browser keeps, whose key names the cart until they sign in."""
		token = frappe.generate_hash(length=32)
		self.use_guest_cart(token)
		self.key = get_guest_cart_key()
		self.fill(*lines, code=code)
		return token

	def the_shopper_has_a_cart(self, *lines: dict):
		frappe.set_user(self.shopper)
		self.fill(*lines)

	def come_in_by_a_link(self, token: str, status: int = 302, link: str | None = None):
		frappe.cache.delete_keys(SIGN_IN_COUNTER)
		link = link or _generate_temporary_login_link(self.shopper, 10)
		return self.request("GET", self.link_path(link), token, status)

	def link_path(self, link: str) -> str:
		return link[link.index("/api/") :]

	def come_in_by_a_password(self, token: str):
		return self.request(
			"POST", "/api/method/login", token, 200, data={"usr": self.shopper, "pwd": self.password}
		)

	def request(self, method: str, path: str, token: str, status: int, **options):
		options["headers"] = {"Cookie": f"{GUEST_CART_COOKIE}={token}"}
		answer = make_request(target=ask, args=(method, path), kwargs=options)
		self.assertEqual(answer.status_code, status, answer.get_data(as_text=True)[:500])
		return answer

	# What the requests have left.

	def read_cart(self, **filters) -> dict | None:
		frappe.db.rollback()
		if not (name := frappe.db.get_value(CART, filters)):
			return None
		cart = frappe.get_doc(CART, name)
		lines = [
			(row.item_code, cint(row.qty), cint(row.selected), row.attributes or "") for row in cart.lines
		]
		return {
			"lines": sorted(lines),
			"codes": cart.discount_codes or "",
			"attributes": cart.attributes or "",
		}

	def visitor_s(self) -> dict | None:
		return self.read_cart(cart_key=self.key)

	def shopper_s(self) -> dict | None:
		return self.read_cart(user=self.shopper)

	def records(self) -> list:
		return frappe.get_all(
			RECORD, filters={"contents": ("like", f"%{self.shirt}%")}, fields=["user", "amount"]
		)

	def refusals(self) -> list:
		return frappe.get_all(
			"Error Log", filters={"method": ("like", "Could not keep the guest cart%")}, pluck="name"
		)

	def shirts(self, qty: int, **line) -> dict:
		return {"item_code": self.shirt, "qty": qty, **line}

	def caps(self, qty: int, **line) -> dict:
		return {"item_code": self.cap, "qty": qty, **line}

	def test_the_cart_arrives_whole(self):
		token = self.a_visitor_fills_a_cart(
			self.shirts(2, attributes={"engraving": "Lou"}),
			self.shirts(1),
			self.caps(3, selected=0),
			code=self.create_code_once(),
		)
		filled = self.visitor_s()
		self.assertEqual(len(filled["lines"]), 3)
		self.assertTrue(filled["codes"])

		self.come_in_by_a_link(token)

		self.assertEqual(self.shopper_s(), filled)
		self.assertIsNone(self.visitor_s(), "one cart, and it is the shopper's")
		self.assertEqual([row.user for row in self.records()], [self.shopper])

	def test_a_shopper_who_had_a_cart_gets_what_a_password_gives_them(self):
		"""6 shirts and 6 more are the 10 there are; a cap is ticked as soon as one of the two carts ticks it."""
		code, results = self.create_code_once(), []
		for come_in in (self.come_in_by_a_password, self.come_in_by_a_link):
			self.empty_the_carts()
			self.the_shopper_has_a_cart(self.shirts(6), self.caps(1))
			token = self.a_visitor_fills_a_cart(
				self.shirts(6),
				self.shirts(1, attributes={"engraving": "Lou"}),
				self.caps(2, selected=0),
				code=code,
			)
			come_in(token)
			results.append((self.shopper_s(), self.visitor_s(), self.records()))

		by_password, by_link = results
		self.assertEqual(by_link, by_password)
		cart, visitor_s, records = by_link
		self.assertIsNone(visitor_s)
		self.assertEqual(len(records), 1)
		self.assertEqual(sum(qty for item, qty, *_rest in cart["lines"] if item == self.shirt), 10)
		self.assertIn((self.cap, 3, 1, ""), cart["lines"])
		self.assertEqual(cart["codes"], code)

	def the_office_writes_them_on_a_contact(self) -> str:
		customer = self.customer
		customer.default_price_list = RESELLER_PRICES
		customer.flags.ignore_mandatory = True
		customer.save(ignore_permissions=True)
		contact = frappe.get_doc({"doctype": "Contact", "first_name": "ZZ Cart"})
		contact.append("email_ids", {"email_id": self.shopper, "is_primary": 1})
		contact.append("links", {"link_doctype": "Customer", "link_name": customer.name})
		contact.insert(ignore_permissions=True)
		# The theme opens the portal by itself when the office writes the contact
		frappe.db.delete("Portal User", {"user": self.shopper})
		frappe.clear_document_cache("Customer", customer.name)
		self.commit()
		return customer.name

	def is_a_buyer_of(self, customer: str) -> bool:
		return bool(frappe.db.exists("Portal User", {"parent": customer, "user": self.shopper}))

	def test_a_buyer_gets_their_customer_and_their_cart(self):
		"""ERPNext keeps the customer after the same rollback, by a commit of its own: neither loses the other's."""
		customer = self.the_office_writes_them_on_a_contact()
		token = self.a_visitor_fills_a_cart(self.shirts(2))
		self.assertEqual([row.amount for row in self.records()], [2 * SHIRT_RATE])

		self.come_in_by_a_link(token)

		self.assertEqual(self.shopper_s()["lines"], [(self.shirt, 2, 1, "")])
		self.assertTrue(self.is_a_buyer_of(customer))
		self.assertEqual([row.amount for row in self.records()], [2 * RESELLER_RATE], "at their own prices")

	def test_a_buyer_taken_off_gets_their_cart_and_nothing_of_the_customer(self):
		customer = self.the_office_writes_them_on_a_contact()
		if "neoffice_theme" in frappe.get_installed_apps():
			for users in ([{"user": self.shopper}], []):  # the theme writes who was taken off, and holds it
				doc = frappe.get_doc("Customer", customer)
				doc.set("portal_users", users)
				doc.save(ignore_permissions=True)
		else:  # ERPNext alone does not know who was: it ties whoever a contact names
			self.set_setting("Portal Settings", "default_role", None)
		self.commit()
		results = []
		for come_in in (self.come_in_by_a_password, self.come_in_by_a_link):
			self.empty_the_carts()
			come_in(self.a_visitor_fills_a_cart(self.shirts(2)))
			results.append((self.shopper_s(), self.records()))
			self.assertFalse(self.is_a_buyer_of(customer))

		by_password, by_link = results
		self.assertEqual(by_link, by_password)
		self.assertEqual(by_link[0]["lines"], [(self.shirt, 2, 1, "")])
		self.assertEqual([row.amount for row in by_link[1]], [2 * SHIRT_RATE], "the prices of everybody")

	def test_the_same_link_and_the_next_one_add_nothing(self):
		token = self.a_visitor_fills_a_cart(self.shirts(2))
		link = _generate_temporary_login_link(self.shopper, 10)
		self.come_in_by_a_link(token, link=link)
		cart = self.shopper_s()
		self.assertEqual(cart["lines"], [(self.shirt, 2, 1, "")])

		self.come_in_by_a_link(token, status=403, link=link)
		self.assertEqual(self.shopper_s(), cart)
		self.come_in_by_a_link(token)
		self.assertEqual(self.shopper_s(), cart)

	def test_two_openings_at_the_same_time_do_not_double_the_lines(self):
		"""The other one has read the visitor's cart, and moves it once this one has."""
		self.addCleanup(self.forget_the_refusals, self.refusals())
		for had_a_cart in (False, True):
			with self.subTest(had_a_cart=had_a_cart):
				self.empty_the_carts()
				if had_a_cart:
					self.the_shopper_has_a_cart(self.shirts(1))
				token = self.a_visitor_fills_a_cart(self.shirts(2))
				frappe.set_user(self.shopper)
				self.assertTrue(
					frappe.db.get_value(CART, {"cart_key": self.key})
				)  # read here, from now on, as it is

				self.come_in_by_a_link(token)
				commera_cart.adopt_guest_cart(self.key)
				self.commit()

				self.assertEqual(self.shopper_s()["lines"], [(self.shirt, 3 if had_a_cart else 2, 1, "")])
				self.assertIsNone(self.visitor_s())

	def test_two_links_opened_at_the_same_time_do_not_double_the_lines(self):
		"""Both requests are rolled back, then both move the cart: the one that comes second finds it moved."""
		self.addCleanup(self.forget_the_refusals, self.refusals())
		adopt, both, calls = (
			commera_cart.adopt_guest_cart,
			threading.Barrier(2, timeout=30),
			threading.local(),
		)

		def wait_for_the_other(cart_key):
			calls.count = getattr(calls, "count", 0) + 1
			if calls.count == 2:  # the first one is that of the sign-in, which Frappe rolls back
				both.wait()
			return adopt(cart_key)

		for had_a_cart in (False, True):
			with self.subTest(had_a_cart=had_a_cart):
				self.empty_the_carts()
				if had_a_cart:
					self.the_shopper_has_a_cart(self.shirts(1))
				token = self.a_visitor_fills_a_cart(self.shirts(2))
				options = {"headers": {"Cookie": f"{GUEST_CART_COOKIE}={token}"}}
				paths = [
					self.link_path(_generate_temporary_login_link(self.shopper, 10)) for _tab in range(2)
				]
				tabs = [
					ThreadWithReturnValue(target=ask, args=("GET", path), kwargs=options) for path in paths
				]
				with patch.object(commera_cart, "adopt_guest_cart", wait_for_the_other):
					for tab in tabs:
						tab.start()
					for tab in tabs:
						tab.join()

				self.assertEqual([tab._return.status_code for tab in tabs], [302, 302])
				self.assertFalse(both.broken, "both have moved it at the same time")
				self.assertEqual(self.shopper_s()["lines"], [(self.shirt, 3 if had_a_cart else 2, 1, "")])
				self.assertIsNone(self.visitor_s())

	def test_a_sign_in_refused_after_all_leaves_the_visitor_their_cart(self):
		"""An application may turn a person away once their session is made: a shop for professionals only."""
		token, filled = self.a_visitor_fills_a_cart(self.shirts(2)), self.visitor_s()
		set_user_info, moved = LoginManager.set_user_info, []

		def refuse_the_shopper(login, *args, **kwargs):
			"""Called a first time for the visitor who opens the link, whom nobody refuses."""
			if login.user != self.shopper:
				return set_user_info(login, *args, **kwargs)
			moved.append(frappe.db.exists(CART, {"user": self.shopper}))
			raise frappe.PermissionError("ZZ not here")

		with patch.object(LoginManager, "set_user_info", refuse_the_shopper):
			self.come_in_by_a_link(token, status=403)

		self.assertTrue(all(moved) and moved, "refused once the request had moved their cart")
		self.assertEqual(self.visitor_s(), filled)
		self.assertIsNone(self.shopper_s())

	def test_a_cart_that_cannot_be_merged_waits_for_the_next_sign_in(self):
		self.the_shopper_has_a_cart(self.caps(1))
		token = self.a_visitor_fills_a_cart(self.shirts(2))
		filled, had = self.visitor_s(), self.shopper_s()
		known = self.refusals()
		self.addCleanup(self.forget_the_refusals, known)

		with patch.object(commera_cart, "merge_carts", side_effect=frappe.ValidationError("ZZ no merge")):
			answer = self.come_in_by_a_link(token)

		self.assertEqual((self.visitor_s(), self.shopper_s()), (filled, had))
		self.assertGreater(len(self.refusals()), len(known), "the reason is in the Error Log")
		cookies = [
			line for line in answer.headers.getlist("Set-Cookie") if line.startswith(GUEST_CART_COOKIE)
		]
		self.assertEqual(cookies, [], "their browser still names the cart")

		self.come_in_by_a_link(token)
		self.assertEqual(self.shopper_s()["lines"], sorted([(self.cap, 1, 1, ""), (self.shirt, 2, 1, "")]))

	def test_a_database_that_gives_up_then_still_lets_them_in(self):
		"""A deadlock undoes the savepoint with the rest: `adopt_guest_cart` raises, which it never does otherwise."""
		token, filled = self.a_visitor_fills_a_cart(self.shirts(2)), self.visitor_s()
		adopt, calls = commera_cart.adopt_guest_cart, []
		logged = {"method": NOT_KEPT}
		known = frappe.get_all("Error Log", filters=logged, pluck="name")

		def give_up_after_the_request(cart_key):
			calls.append(cart_key)
			adopt(cart_key)
			if len(calls) == 2:
				raise frappe.QueryDeadlockError("ZZ deadlock")

		with patch.object(commera_cart, "adopt_guest_cart", give_up_after_the_request):
			self.come_in_by_a_link(token)

		self.assertEqual((len(calls), self.visitor_s(), self.shopper_s()), (2, filled, None))
		new = set(frappe.get_all("Error Log", filters=logged, pluck="name")) - set(known)
		self.assertEqual(len(new), 1)
		delete("Error Log", *new)
		self.commit()

	def forget_the_refusals(self, known: list):
		delete("Error Log", *(set(self.refusals()) - set(known)))
		self.commit()

	def test_nothing_else_of_the_request_is_kept(self):
		"""Neither what the sign-in wrote (Frappe writes « logged in »), nor what a hook wrote after its rollback."""
		token = self.a_visitor_fills_a_cart(self.shirts(2))

		def write_too(**kwargs):
			frappe.db.set_value("User", self.shopper, "bio", "ZZ written after the request")

		with patch("frappe.monitor.stop", write_too):  # the first after_request hook there is
			self.come_in_by_a_link(token)

		self.assertEqual(self.shopper_s()["lines"], [(self.shirt, 2, 1, "")])
		self.assertFalse(frappe.db.get_value("User", self.shopper, "bio"))
		self.assertFalse(frappe.db.exists("Activity Log", {"user": self.shopper, "operation": "Login"}))

	def test_a_webhook_on_their_cart_is_sent_once(self):
		"""The one the request asked for was rolled back with it."""
		token, sent, asked = self.a_visitor_fills_a_cart(self.shirts(2)), [], []
		follow = commera_cart.CommeraCart.on_update

		def ask_for_a_webhook(cart):
			follow(cart)
			asked.append(cart.name)
			_add_webhook_to_queue(f"save {len(asked)}", cart)

		def send():
			sent.extend(row.webhook for row in frappe.local._webhook_queue)

		webhooks = "frappe.integrations.doctype.webhook.flush_webhook_execution_queue"
		with patch(webhooks, send), patch.object(commera_cart.CommeraCart, "on_update", ask_for_a_webhook):
			self.come_in_by_a_link(token)
		self.assertEqual(sent, [f"save {len(asked)}"])
