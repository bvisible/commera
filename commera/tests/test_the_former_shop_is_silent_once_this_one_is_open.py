# //// Neoffice — added file (no upstream equivalent)
"""The former shop stays installed beside this one. Once this one is open, a page it still draws would name a price nobody
follows and fill a cart nobody reads: it draws none, and takes no order. What was begun there before goes to its end."""

import ast
from pathlib import Path
from unittest.mock import MagicMock, patch

import frappe
from frappe.utils import add_to_date, now_datetime, set_request
from frappe.website.path_resolver import PathResolver

from commera import closure, guest_gates, old_shop_pages, old_shop_quick_order
from commera.neo_storefront_access import guard_api_request
from commera.tests.guest_gate_support import (
	CUSTOMER,
	EVERYONE,
	SIGNED_IN,
	STAFF,
	VISITOR,
	GateCase,
	get_page_of_the_shop,
	set_gate,
)
from commera.webshop_catalog import takeover

EVERYBODY = (VISITOR, CUSTOMER, STAFF)
OLD_ROUTE = "zz-old/zz-cable"
OLD_NAME = "ZZ Cable Of The Former Shop"
FILLS_ITS_CART = "webshop.webshop.shopping_cart.cart.update_cart"
OPENS_A_PAYMENT = "webshop.controllers.payment_handler.create_payment_request"
OPENS_A_PAYPAL_PAYMENT = "webshop.templates.payments.paypal.create_paypal_payment_request"
STARTS_AN_INTENT = "webshop.templates.pages.checkout.start_cart_intent"
ORDERS_ITS_INVOICE = "webshop.webshop.doctype.webshopsi_settings.webshopsi_settings.on_payment_authorized"
ORDERS_WITHOUT_PAYING = "webshop.controllers.payment_handler.handle_direct_order"
ORDERS_ON_INVOICE = "webshop.webshop.shopping_cart.offline_payment.place_offline_order"
# What brings a payment to its end, and what a page left open asks while it waits for it.
ENDINGS = (
	"webshop.controllers.payment_handler.handle_payment_failure",
	"webshop.controllers.payment_handler.handle_payment_success",
	"webshop.templates.pages.checkout.cart_intent_state",
	"webshop.templates.pages.order.make_payment_request",
)
# They read or complete the cart of the page they are on: none orders, none adds a line, none opens a payment.
READ_ITS_CART = frozenset(
	{
		"webshop.templates.pages.checkout.get_payment_methods",
		"webshop.templates.pages.checkout.get_payment_template",
		"webshop.templates.pages.checkout.get_shipping_methods",
		"webshop.templates.pages.checkout.update_payment_method",
		"webshop.templates.pages.checkout.update_shipping_method",
		"webshop.webshop.shopping_cart.cart.get_customer_info",
		"webshop.webshop.shopping_cart.cart.get_shopping_cart_menu",
		"webshop.webshop.shopping_cart.cart.update_contact_info",
		"webshop.webshop.shopping_cart.cart.update_customer_info",
		"webshop.webshop.shopping_cart.cart.update_party",
	}
)
# Its API for partners answers no call but an address of its own, until the merchant ticks the API of this shop
# (commera_b2b/partner_api/renderer.py): the program of a partner goes on ordering, and the order is one of the shop's.
ORDERS_FOR_A_PARTNER = "webshop.webshop.partner_api.v1.create_order"
# Whoever reaches one of these has the cart of the former shop in hand. Its private name is not written whole: this app had one of
# that name, which nothing may call any more (test_wave2_cleanup.py).
CART = "get_cart_quotation"
HANDS_ON_THE_CART = frozenset({CART, f"_{CART}", "_make_sales_order", "place_order"})
MAKE_AN_ORDER = ("make_sales_order(", "'doctype': 'Sales Order'", "new_doc('Sales Order')")


class FormerShopCase(GateCase):
	def setUp(self):
		super().setUp()
		self.enterContext(patch("commera.listed_addresses.is_webshop_installed", return_value=True))
		self.serving = self.enterContext(patch.object(takeover, "is_serving", return_value=False))

	def call(self, user: str, method: str, **values) -> None:
		"""The guard of the API, as Frappe runs it for a call of `method`."""
		frappe.set_user(user)
		with patch.dict(frappe.local.form_dict, {"cmd": method, **values}, clear=False):
			guard_api_request()

	def assert_refused(self, user: str, method: str, **values) -> None:
		with self.assertRaisesRegex(frappe.PermissionError, "former shop.*/products"):
			self.call(user, method, **values)


class TestItsPages(FormerShopCase):
	def setUp(self):
		super().setUp()
		sheet = {"doctype": "Website Item", "name": "ZZ-OLD", "web_item_name": OLD_NAME}
		frappe.get_doc({**sheet, "route": OLD_ROUTE, "published": 1}).db_insert()

	def is_drawn_here(self, path: str) -> bool:
		frappe.set_user(VISITOR)
		set_request(method="GET", path=f"/{path}")
		return old_shop_pages.SilentShopPage(path).can_render()

	def test_a_product_left_behind_is_a_page_nobody_knows(self):
		for user in EVERYBODY:
			with self.subTest(user=user):
				answer = get_page_of_the_shop(user, f"/{OLD_ROUTE}")
				drawn = answer.get_data(as_text=True)
				self.assertEqual(answer.status_code, 404)
				self.assertNotIn(OLD_NAME, drawn)
				self.assertIn('name="search"', drawn, "one searches this shop from there")

	def test_while_it_serves_and_on_the_way_back_it_draws_its_own(self):
		self.assertTrue(self.is_drawn_here(OLD_ROUTE))
		self.serving.return_value = True
		self.assertFalse(self.is_drawn_here(OLD_ROUTE))

	def test_nothing_is_kept_of_the_answer_that_the_way_back_would_find(self):
		"""Frappe notes the addresses it does not know, and answers them so without asking anybody again."""
		with patch("frappe.website.page_renderers.not_found_page.can_cache", return_value=True):
			get_page_of_the_shop(VISITOR, f"/{OLD_ROUTE}")
		self.assertFalse(frappe.cache.hget("website_404", frappe.local.request.url))

	def test_a_page_of_the_website_is_left_as_it_is(self):
		for route in ("zz-about-us", "occasions/zz-wedding"):
			with self.subTest(route=route):
				self.write_page(route)
				answer = get_page_of_the_shop(VISITOR, f"/{route}")
				self.assertEqual(answer.status_code, 200)
				self.assertIn("Words of the site.", answer.get_data(as_text=True))

	def test_where_both_have_a_page_the_one_frappe_draws_says_whose_it_is(self):
		for doctype, is_gone in (("Web Page", False), ("Item Group", True), ("Website Item", True)):
			drawn = MagicMock(return_value=MagicMock(doctype=doctype))
			with self.subTest(doctype=doctype), patch.object(old_shop_pages, "DocumentPage", drawn):
				self.assertEqual(self.is_drawn_here(OLD_ROUTE), is_gone)

	def test_a_page_another_app_draws_there_is_left_to_it(self):
		"""One page of the Builder answers a whole family of addresses, and may be asked after this shop."""
		builder = MagicMock(side_effect=lambda path: MagicMock(can_render=lambda: path == "brands/zz-oak"))
		with patch.object(old_shop_pages, "get_renderers_of_the_other_apps", return_value=[builder]):
			self.assertFalse(self.is_drawn_here("brands/zz-oak"))
			self.assertTrue(self.is_drawn_here("brands/zz-pine"))
		theirs, *ours = [
			type("Page", (), {"__module__": f"{app}.pages"}) for app in ("builder", "commera", "webshop")
		]
		with patch.object(PathResolver, "get_custom_page_renderers", return_value=[theirs, *ours]):
			self.assertEqual(old_shop_pages.get_renderers_of_the_other_apps(), [theirs])

	def write_page(self, route: str) -> None:
		page = {"doctype": "Web Page", "title": f"ZZ {route}", "route": route, "published": 1}
		page |= {"content_type": "Rich Text", "main_section": "<p>Words of the site.</p>"}
		frappe.get_doc(page).insert(ignore_permissions=True)
		self.addCleanup(frappe.website.utils.clear_cache, route)

	def test_its_lists_and_its_checkout_go_with_its_products(self):
		# An app of the site may send one of these to its newer address, which is asked here in its turn.
		self.enterContext(patch.object(old_shop_pages, "get_renderers_of_the_other_apps", return_value=[]))
		for path in (
			"shop-by-category",
			"brand",
			"brands/zz-none",
			"checkout_b2b",
			"checkout-b2b",
			"product_search",
		):
			with self.subTest(path=path):
				self.assertTrue(self.is_drawn_here(path))
		for path in ("thank_you", "order/ZZ-1", "cgv", "store-hours", "about", "me"):
			with self.subTest(path=path):
				self.assertFalse(self.is_drawn_here(path))

	def test_its_quick_order_stays_where_it_fills_the_cart_of_this_shop(self):
		for account_is_on in (True, False):
			with (
				self.subTest(account_is_on=account_is_on),
				patch("commera.account_menu.shop_account_is_on", return_value=account_is_on),
			):
				self.assertEqual(self.is_drawn_here("quick-order"), not account_is_on)

	def test_a_site_that_never_had_it_is_asked_nothing(self):
		with patch("commera.listed_addresses.is_webshop_installed", return_value=False):
			self.assertFalse(self.is_drawn_here(OLD_ROUTE))


class TestItsCalls(FormerShopCase):
	def test_it_sells_to_nobody_whatever_the_prices_shown(self):
		self.assertEqual(len(closure.OLD_SHOP_METHODS), len(set(closure.OLD_SHOP_METHODS)))
		for choices in ({}, {"custom_prices_shown": SIGNED_IN}, {"custom_quote_mode": 1}):
			set_gate(custom_prices_shown=EVERYONE, custom_quote_mode=0)
			set_gate(**choices)
			for user in EVERYBODY:
				for method in (*closure.OLD_SHOP_METHODS, FILLS_ITS_CART):
					with self.subTest(user=user, method=method, **choices):
						self.assert_refused(user, method)

	def test_it_sells_by_its_own_rules_as_long_as_it_serves(self):
		self.serving.return_value = True
		for user in EVERYBODY:
			for method in (*closure.OLD_SHOP_METHODS, FILLS_ITS_CART):
				with self.subTest(user=user, method=method):
					self.call(user, method)

	def test_a_closed_shop_says_its_own_words_first(self):
		set_gate(custom_maintenance=1, custom_maintenance_message="Back on Monday.")
		with self.assertRaisesRegex(frappe.SessionStopped, "Back on Monday"):
			self.call(CUSTOMER, FILLS_ITS_CART)

	def test_what_ends_a_payment_is_answered(self):
		for user in (VISITOR, CUSTOMER):
			for method in ENDINGS:
				with self.subTest(user=user, method=method):
					self.call(user, method)

	def test_its_quick_order_fills_no_cart_nobody_reads(self):
		frappe.set_user(CUSTOMER)
		with patch("commera.account_menu.shop_account_is_on", return_value=False):
			self.assertRaisesRegex(
				frappe.PermissionError, "former shop", old_shop_quick_order.add_lines, lines="[]"
			)


class TestAPurchaseBegunBefore(FormerShopCase):
	"""A page left open at the former shop's checkout: a payment opened before goes on, a new one is not opened."""

	def setUp(self):
		super().setUp()
		self.opening = now_datetime()
		self.enterContext(patch.object(takeover, "get_opening", return_value=self.opening))
		self.cart = self.make_a_cart()

	def make_a_cart(self, email: str = CUSTOMER) -> str:
		cart = frappe.new_doc("Quotation")
		cart.name = f"ZZ-CART-{frappe.generate_hash(length=8)}"
		cart.update({"order_type": "Shopping Cart", "contact_email": email, "docstatus": 0})
		cart.db_insert()
		return cart.name

	def open_a_payment(self, cart: str, minutes: int = -5, on_a_draft_order=False, **values) -> str:
		"""As that shop opens one: on the cart, or on the draft order that stands for it."""
		request = frappe.new_doc("Payment Request")
		request.name = f"ZZ-PAY-{frappe.generate_hash(length=8)}"
		reference = ("Sales Order", f"PENDING-{cart}") if on_a_draft_order else ("Quotation", cart)
		request.update({"reference_doctype": reference[0], "reference_name": reference[1]})
		request.update({"status": "Requested", "docstatus": 1, **values})
		request.db_insert()
		opened = add_to_date(self.opening, minutes=minutes)
		frappe.db.set_value("Payment Request", request.name, "creation", opened, update_modified=False)
		return request.name

	def test_its_payment_goes_on_and_a_new_one_is_refused(self):
		for method in (OPENS_A_PAYMENT, OPENS_A_PAYPAL_PAYMENT, STARTS_AN_INTENT, ORDERS_ITS_INVOICE):
			with self.subTest(method=method):
				frappe.db.delete("Payment Request", {"name": ["like", "ZZ-PAY-%"]})
				self.assert_refused(CUSTOMER, method, quotation_id=self.cart)
				self.open_a_payment(self.cart, minutes=5)
				self.assert_refused(CUSTOMER, method, quotation_id=self.cart)
				self.open_a_payment(self.cart, status="Failed")
				self.assert_refused(CUSTOMER, method, quotation_id=self.cart)
				self.open_a_payment(self.cart, on_a_draft_order=True)
				self.call(CUSTOMER, method, quotation_id=self.cart)

	def test_the_payment_of_somebody_else_opens_no_door(self):
		cart = self.make_a_cart("zz-somebody@example.com")
		self.open_a_payment(cart)
		for user in (VISITOR, CUSTOMER):
			for named in (cart, self.cart, None):
				with self.subTest(user=user, named=named):
					self.assert_refused(user, OPENS_A_PAYMENT, quotation_id=named)

	def test_what_one_bought_there_before_opens_no_door_for_another_cart(self):
		paid = self.make_a_cart()
		self.open_a_payment(paid, status="Paid")
		self.call(CUSTOMER, OPENS_A_PAYMENT, quotation_id=paid)  # its order is not made yet
		frappe.db.set_value("Quotation", paid, "docstatus", 1)
		for named in (paid, self.cart, None):
			with self.subTest(named=named):
				self.assert_refused(CUSTOMER, OPENS_A_PAYMENT, quotation_id=named)

	def test_a_visitor_is_known_by_the_cookie_of_the_former_shop(self):
		if not frappe.get_meta("Quotation").has_field("guest_session_id"):
			self.skipTest("the former shop gave the carts of this site no field for its cookie")
		from commera.webshop_catalog import former_purchases

		cart = self.make_a_cart("Guest")
		frappe.db.set_value("Quotation", cart, "guest_session_id", "zz-cookie")
		self.open_a_payment(cart)
		for cookie, goes_on in (("zz-cookie", True), ("zz-another", False), (None, False)):
			with (
				self.subTest(cookie=cookie),
				patch.object(former_purchases, "get_cookie", return_value=cookie),
			):
				if goes_on:
					self.call(VISITOR, OPENS_A_PAYMENT)
				else:
					self.assert_refused(VISITOR, OPENS_A_PAYMENT)

	def test_an_order_already_placed_is_answered_again(self):
		"""The answer was lost on the way: the page asks again, and that shop says the order it has."""
		token = frappe.generate_hash(length=12)
		for method, kept in (
			(ORDERS_WITHOUT_PAYING, f"direct_order_{token}"),
			(ORDERS_ON_INVOICE, f"webshop_offline_order_{token}"),
		):
			with self.subTest(method=method):
				self.assert_refused(CUSTOMER, method, idempotency_token=token)
				frappe.cache.set_value(kept, "ZZ-SO-1")
				self.addCleanup(frappe.cache.delete_value, kept)
				self.call(CUSTOMER, method, idempotency_token=token)
				self.assert_refused(CUSTOMER, method)


class TestEveryCallThatHoldsItsCartIsInAList(GateCase):
	"""A method the former shop gains one day, and that orders, would be a door nobody shut."""

	def test_each_has_its_place(self):
		if "webshop" not in frappe.get_installed_apps():
			self.skipTest("the former shop is not on this site")
		placed = {*closure.OLD_SHOP_METHODS, *guest_gates.OLD_SHOP_BUYING, *READ_ITS_CART, *ENDINGS}
		found = find_the_calls_that_hold_the_cart(Path(frappe.get_app_path("webshop")))
		self.assertIn("webshop.webshop.shopping_cart.cart.place_order", found, "the reading works")
		self.assertEqual(
			sorted(found - placed), [], "say in closure.py that it orders, or here why it may answer"
		)
		self.assertEqual(sorted(READ_ITS_CART - found), [], "it holds no cart any more")

	def test_and_nothing_else_makes_an_order_but_its_api_for_partners(self):
		if "webshop" not in frappe.get_installed_apps():
			self.skipTest("the former shop is not on this site")
		calls, open_to_the_web, make_an_order = read_the_calls(Path(frappe.get_app_path("webshop")))
		reached, waiting = set(), [*open_to_the_web]
		while waiting:
			name = waiting.pop()
			if name not in reached:
				reached.add(name)
				waiting += calls.get(name, ())
		self.assertIn("webshop.webshop.shopping_cart.cart.place_order", make_an_order & reached)
		self.assertEqual(make_an_order - reached, {ORDERS_FOR_A_PARTNER})


def find_the_calls_that_hold_the_cart(root: Path) -> set[str]:
	"""The whitelisted functions from which one reaches the cart, by the names they call in that app."""
	calls, open_to_the_web, _make_an_order = read_the_calls(root)

	def holds(name: str, seen: set) -> bool:
		if name.rpartition(".")[2] in HANDS_ON_THE_CART:
			return True
		if name in seen or name not in calls:
			return False
		seen.add(name)
		return any(holds(other, seen) for other in calls[name])

	return {name for name in open_to_the_web if holds(name, set())}


def read_the_calls(root: Path) -> tuple[dict[str, set[str]], set[str], set[str]]:
	"""{function: what it calls}, those a page may call, and those that make a sales order."""
	calls, open_to_the_web, make_an_order = {}, set(), set()
	for file in root.rglob("*.py"):
		if "test" in file.name or "patches" in file.parts:
			continue
		module = ".".join(("webshop", *file.relative_to(root).with_suffix("").parts))
		tree = ast.parse(file.read_text())
		imported = {
			name.asname or name.name: f"{node.module}.{name.name}"
			for node in ast.walk(tree)
			if isinstance(node, ast.ImportFrom) and (node.module or "").startswith("webshop")
			for name in node.names
		}
		for node in ast.walk(tree):
			if not isinstance(node, ast.FunctionDef):
				continue
			called = calls.setdefault(f"{module}.{node.name}", set())
			for call in ast.walk(node):
				if isinstance(call, ast.Call) and isinstance(call.func, ast.Name):
					called.add(imported.get(call.func.id, f"{module}.{call.func.id}"))
				elif isinstance(call, ast.Call) and isinstance(call.func, ast.Attribute):
					owner = getattr(call.func.value, "id", None)
					called.add(f"{imported.get(owner, module)}.{call.func.attr}")
			if any("whitelist" in ast.unparse(decorator) for decorator in node.decorator_list):
				open_to_the_web.add(f"{module}.{node.name}")
			if any(made in ast.unparse(node) for made in MAKE_AN_ORDER):
				make_an_order.add(f"{module}.{node.name}")
	return calls, open_to_the_web, make_an_order
