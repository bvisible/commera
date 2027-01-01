# //// Neoffice — added file (no upstream equivalent): the shop's account holds what our account offered.
import json
import re
from unittest.mock import patch

import frappe
from frappe import _
from frappe.tests import IntegrationTestCase
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from commera import account_menu, quick_order
from commera.api.storefront import account, orders
from commera.commera_b2b.offline import OFFLINE_METHODS, TRANSFER, get_method_name
from commera.localization import url
from commera.orders.access import CUSTOMER_ACCESS, OWNER_ACCESS, get_order_access
from commera.orders.shopper_view.order_detail import build_order_detail_view
from commera.orders.shopper_view.order_list import build_order_list_view
from commera.shop_themes.doctype.shop_theme.shop_theme import render_theme_context
from commera.shop_themes.theme_resolver import ThemePageRenderer
from commera.tests import get_test_item
from commera.tests.builder_header_support import without_builder_header
from commera.tests.test_admin_orders import make_test_sales_order
from commera.tests.test_order_access import make_website_user
from commera.themes.commera_standard.pages.account.orders import confirmation

PORTAL_ROWS = [
	("Quotations", "/quotations"),
	("Orders", "/orders"),
	("Invoices", "/invoices"),
	# Two rows for one page: the menu draws it once.
	("Addresses", "/addresses"),
	("Addresses", "/my-addresses"),
	("Tickets", "/my-requests"),
	("Shipments", "/shipments"),
	("Gift cards", "/gift-cards"),
	("Loyalty points", "/loyalty-points"),
]


def portal_rows():
	return [frappe._dict(title=title, route=route) for title, route in PORTAL_ROWS]


def use_request(test, path, method="GET"):
	test.addCleanup(setattr, frappe.local, "request", getattr(frappe.local, "request", None))
	frappe.local.request = Request(EnvironBuilder(path=path, method=method).get_environ())


def render_starter_page(path):
	"""An account page of the starter theme, as a signed-in customer gets it."""
	starter = frappe.get_app_path("commera", "themes", "commera_standard")
	theme = {
		"theme_name": "Commera Standard",
		"theme_type": "Sections",
		"names": ["Commera Standard"],
		"dirs": [starter],
		"apps": {"Commera Standard": "commera"},
		"settings_doctype": None,
	}
	with render_theme_context(theme), without_builder_header():
		renderer = ThemePageRenderer(path)
		renderer.theme_dirs = [starter]
		renderer.template_path = f"pages/{path}.html"
		renderer.requires_auth = True
		return renderer.render().get_data(as_text=True)


class AccountCase(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.shopper = make_website_user()
		self.enterContext(patch.object(account_menu, "shop_account_is_on", return_value=True))
		self.enterContext(patch.object(account_menu, "get_portal_items", side_effect=portal_rows))
		self.enterContext(patch.object(account_menu, "theme_draws", return_value=True))
		self.enterContext(patch.object(account_menu, "is_turned_off", return_value=False))
		# Nothing of Commera's cards, points or quick order unless a test says so.
		self.offer(gift_cards=False, points=False, quick=False)

	def offer(self, gift_cards=False, points=False, quick=False):
		for name, value in (
			("get_gift_card_offer", {"item_code": "ZZ-CARD"} if gift_cards else None),
			("has_own_cards", False),
			("get_my_points", {"balance": 10} if points else None),
			("quick_order_is_offered", quick),
		):
			self.enterContext(patch.object(account_menu, name, return_value=value))


class TestAccountMenu(AccountCase):
	def routes(self):
		frappe.set_user(self.shopper)
		return [entry["route"] for entry in account_menu.get_account_menu()]

	def test_the_menu_leads_with_the_shops_pages_and_keeps_the_portals(self):
		routes = self.routes()

		self.assertEqual(routes[0], url("/account/orders"))
		self.assertEqual(routes[-1], url("/account/profile"))
		for replaced in ("/orders", "/addresses", "/my-addresses", "/invoices", "/shipments"):
			self.assertNotIn(replaced, routes)
		for kept in ("/quotations", "/my-requests", url("/account/invoices"), url("/account/shipments")):
			self.assertIn(kept, routes)
		self.assertEqual(routes.count(url("/account/address")), 1)
		self.assertIn(url("/account/wishlist"), routes)
		self.assertEqual(len(routes), len(set(routes)))

	# //// Neoffice — added test: the wholesale quote requests and ERPNext's quotations both read "Devis".
	def test_no_two_entries_of_the_menu_read_alike(self):
		b2b = {"enabled": True, "quotes_enabled": True}
		self.enterContext(patch.object(account_menu, "get_b2b_context", return_value=b2b))
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		frappe.set_user(self.shopper)
		frappe.local.lang = "fr"

		labels = [entry["label"] for entry in account_menu.get_account_menu()]

		self.assertEqual(sorted(labels), sorted(set(labels)))

	def test_a_visitor_has_no_menu(self):
		frappe.set_user("Guest")

		self.assertEqual(account_menu.get_account_menu(), [])

	def test_the_old_gift_card_and_points_pages_stay_until_commera_offers_them(self):
		routes = self.routes()
		self.assertIn("/gift-cards", routes)
		self.assertIn("/loyalty-points", routes)
		self.assertNotIn(url("/account/gift-cards"), routes)

		self.offer(gift_cards=True, points=True)
		routes = self.routes()
		self.assertIn(url("/account/gift-cards"), routes)
		self.assertIn(url("/account/loyalty-points"), routes)
		self.assertNotIn("/gift-cards", routes)
		self.assertNotIn("/loyalty-points", routes)

	def test_the_quick_order_is_in_the_menu_where_the_shop_offers_it(self):
		self.assertNotIn("/quick-order", self.routes())

		self.offer(quick=True)
		self.assertIn("/quick-order", self.routes())


class TestOldAccountPages(AccountCase):
	def moved_to(self, path, user=None, method="GET"):
		frappe.set_user(user or self.shopper)
		use_request(self, path, method)
		renderer = account_menu.OldAccountPageRenderer(path.strip("/"))
		if not renderer.can_render():
			return None
		response = renderer.render()
		self.assertEqual(response.status_code, 302)
		return response.headers["Location"]

	def test_each_replaced_page_sends_a_customer_to_the_shops_page(self):
		for path, target in (
			("/orders", url("/account/orders")),
			("/orders/SAL-ORD-2026-00001", url("/account/orders/detail") + "?order_id=SAL-ORD-2026-00001"),
			("/invoices", url("/account/invoices")),
			("/shipments", url("/account/shipments")),
			("/addresses", url("/account/address")),
			("/my-addresses", url("/account/address")),
			("/address/ZZ-Address-Billing/edit", url("/account/address")),
			("/wishlist", url("/account/wishlist")),
		):
			with self.subTest(path):
				self.assertEqual(self.moved_to(path), target)

	def test_the_other_portal_pages_stay(self):
		# One invoice opened from an e-mail keeps ERPNext's page, which knows how to print it.
		for path in (
			"/quotations",
			"/invoices/ACC-SINV-2026-00001",
			"/my-requests",
			"/me",
			"/orders-archive",
		):
			with self.subTest(path):
				self.assertIsNone(self.moved_to(path))

	def test_gift_cards_and_points_move_only_where_commera_offers_them(self):
		self.assertIsNone(self.moved_to("/gift-cards"))
		self.assertIsNone(self.moved_to("/loyalty-points"))

		self.offer(gift_cards=True, points=True)
		self.assertEqual(self.moved_to("/gift-cards"), url("/account/gift-cards"))
		self.assertEqual(self.moved_to("/loyalty-points"), url("/account/loyalty-points"))

	def test_nothing_moves_for_a_visitor_the_office_or_a_write(self):
		self.assertIsNone(self.moved_to("/orders", user="Guest"))
		# The office reads every order on the old list: it keeps its page.
		self.assertIsNone(self.moved_to("/orders", user="Administrator"))
		self.assertIsNone(self.moved_to("/orders", method="POST"))

	def test_nothing_moves_where_the_theme_draws_no_account(self):
		self.enterContext(patch.object(account_menu, "shop_account_is_on", return_value=False))

		self.assertIsNone(self.moved_to("/orders"))


class TestThePortalPagesKeepTheMenu(AccountCase):
	def test_a_portal_page_draws_the_shops_menu(self):
		frappe.set_user(self.shopper)
		context = frappe._dict(show_sidebar=1, sidebar_items=portal_rows())

		account_menu.update_website_context(context)

		routes = [item["route"] for item in context.sidebar_items]
		self.assertIn(url("/account/orders"), routes)
		self.assertIn("/quotations", routes)
		self.assertNotIn("/orders", routes)

	def test_a_portal_page_ends_its_menu_as_the_shops_pages_do(self):
		"""It ended with Frappe's "My account" link, and offered no way to sign out."""
		frappe.set_user(self.shopper)
		context = frappe._dict(show_sidebar=1, sidebar_items=portal_rows())

		account_menu.update_website_context(context)

		portal = [row.route for row in (*context.sidebar_items, *context.sidebar_closing_items)]
		shop = [entry.route for entry in account_menu.get_account_menu()]
		self.assertEqual(portal, [*shop, "/logout"])
		self.assertEqual([row.title for row in context.sidebar_closing_items], [_("Profile"), _("Log out")])
		# "/me" is the portal's still, and wears the shop's entry. A frame older than these two draws the rows alone.
		self.assertEqual(context.sidebar_closing_items[0].documents_route, "/me")
		self.assertNotIn(url("/account/profile"), [row.route for row in context.sidebar_items])

	def test_the_office_reads_the_same_menu_from_one_page_of_the_account_to_the_next(self):
		"""Eleven entries on the shop's pages, three beside its requests: a colleague lost the way back to the orders."""
		frappe.set_user("Administrator")
		context = frappe._dict(account_shell=1, show_sidebar=1, sidebar_items=portal_rows())

		account_menu.update_website_context(context)

		drawn = [row.route for row in (*context.sidebar_items, *(context.sidebar_closing_items or []))]
		self.assertEqual(drawn, [*[entry.route for entry in account_menu.get_account_menu()], "/logout"])

	def test_a_page_with_a_menu_of_its_own_keeps_it_for_the_office(self):
		frappe.set_user("Administrator")
		rows = [frappe._dict(title="Handbook", route="/handbook")]
		context = frappe._dict(show_sidebar=1, sidebar_items=rows)

		account_menu.update_website_context(context)

		self.assertEqual(context.sidebar_items, rows)

	def test_the_page_of_one_invoice_can_mark_the_entry_of_the_list(self):
		# The list is the shop's, an invoice opens on the portal's page: the menu there marked nothing.
		frappe.set_user(self.shopper)
		self.enterContext(patch.object(account_menu, "theme_draws", return_value=True))
		context = frappe._dict(show_sidebar=1, sidebar_items=portal_rows())

		account_menu.update_website_context(context)

		documents = {item.route: item.documents_route for item in context.sidebar_items}
		self.assertEqual(documents[url("/account/invoices")], "/invoices")
		self.assertEqual(documents[url("/account/shipments")], "/shipments")
		self.assertIsNone(documents["/quotations"])

	def test_a_page_without_a_menu_gets_none(self):
		frappe.set_user(self.shopper)
		use_request(self, "/about")
		context = frappe._dict()

		account_menu.update_website_context(context)

		self.assertFalse(context.get("sidebar_items"))

	def test_the_quick_order_leads_back_to_the_account(self):
		frappe.set_user(self.shopper)
		use_request(self, "/quick-order")
		context = frappe._dict()

		account_menu.update_website_context(context)

		self.assertEqual(context.parents[0]["route"], url("/account/orders"))

	def test_the_account_page_draws_the_menu(self):
		frappe.set_user(self.shopper)
		use_request(self, "/account/profile")
		html = render_starter_page("account/profile")

		self.assertIn('href="/quotations"', html)
		self.assertIn(f'href="{url("/account/orders")}"', html)
		self.assertNotIn('href="/orders"', html)
		self.assertIn('href="/update-password"', html)

	def test_the_hooks_are_declared(self):
		self.assertIn("commera.account_menu.OldAccountPageRenderer", frappe.get_hooks("page_renderer"))
		self.assertIn(
			"commera.account_menu.update_website_context", frappe.get_hooks("update_website_context")
		)
		self.assertIn("commera.account_menu.get_account_menu", frappe.get_hooks("jinja")["methods"])
		self.assertEqual(
			frappe.get_hooks("override_whitelisted_methods")["webshop.webshop.quick_order.api.add_lines"][-1],
			"commera.old_shop_quick_order.add_lines",
		)


class TestQuickOrderFillsTheShopsCart(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.shopper = make_website_user()
		self.item = get_test_item()
		self.sellable = {self.item}
		self.enterContext(patch.object(quick_order, "is_offered", return_value=True))
		self.enterContext(patch.object(quick_order, "get_shelf", side_effect=self.shelf))

	def shelf(self, item_codes):
		"""What the shop says of the items: the test decides which it sells; the cart below is the real one."""
		codes = set(item_codes)
		return frappe._dict(
			for_sale=codes & self.sellable,
			priced=codes,
			stocks={code: None for code in codes},
			card_item=None,
			most=100,
		)

	def add(self):
		frappe.set_user(self.shopper)
		return quick_order.add_lines(json.dumps([{"item_code": self.item, "qty": 2}]))

	def cart_lines(self):
		name = frappe.db.get_value("Commera Cart", {"user": self.shopper})
		if not name:
			return []
		return [(line.item_code, line.qty) for line in frappe.get_doc("Commera Cart", name).lines]

	def test_the_lines_land_in_the_cart_the_shop_reads(self):
		with (
			patch("commera.sdk.cart.get_listed_items", return_value={self.item}),
			patch("commera.sdk.cart.validate_market_prices"),
		):
			result = self.add()

		self.assertEqual(self.cart_lines(), [(self.item, 2)])
		self.assertEqual(result["added"], [{"item_code": self.item, "qty": 2}])
		self.assertEqual(result["cart"]["qty"], 2)
		self.assertEqual(result["cart"]["url"], url("/cart"))

	def test_an_item_the_shop_does_not_sell_is_named_and_left_out(self):
		self.sellable = set()
		result = self.add()

		self.assertEqual(self.cart_lines(), [])
		self.assertEqual(result["added"], [])
		self.assertEqual([line["item_code"] for line in result["refused"]], [self.item])

	def test_a_line_the_cart_refuses_leaves_the_others_in(self):
		priceless = "ZZ Test Item Without A Price"
		if not frappe.db.exists("Item", priceless):
			item = frappe.new_doc("Item")
			group = frappe.db.get_value("Item", self.item, "item_group")
			item.update({"item_code": priceless, "item_name": priceless, "item_group": group})
			item.update({"stock_uom": "Nos", "is_stock_item": 0})
			item.insert(ignore_permissions=True)

		def refuse_the_priceless(item_codes):
			if priceless in item_codes:
				frappe.throw("No price in this market")

		self.sellable = {self.item, priceless}
		frappe.set_user(self.shopper)
		lines = [{"item_code": priceless, "qty": 1}, {"item_code": self.item, "qty": 2}]
		with (
			patch("commera.sdk.cart.get_listed_items", return_value=self.sellable),
			patch("commera.sdk.cart.validate_market_prices", side_effect=refuse_the_priceless),
		):
			result = quick_order.add_lines(json.dumps(lines))

		self.assertEqual(self.cart_lines(), [(self.item, 2)])
		self.assertEqual(result["added"], [{"item_code": self.item, "qty": 2}])
		self.assertEqual([line["item_code"] for line in result["refused"]], [priceless])
		self.assertEqual(frappe.message_log, [])


class TestTheCustomersOfficeOrders(IntegrationTestCase):
	"""An order taken at the office for the customer was on /orders: it stays readable in the shop."""

	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.shopper = make_website_user()
		frappe.get_doc("User", self.shopper).add_roles("Customer")
		self.order = make_test_sales_order().name
		self.draft = make_test_sales_order(submit=False).name
		self.foreign = make_test_sales_order().name
		customer = frappe.db.get_value("Sales Order", self.order, "customer")
		frappe.db.set_value("Sales Order", self.draft, "customer", customer)
		frappe.db.set_value("Sales Order", self.order, "custom_ecommerce_payment_mode", "COD")
		doc = frappe.get_doc("Customer", customer)
		doc.append("portal_users", {"user": self.shopper})
		doc.save(ignore_permissions=True)

	def test_it_is_listed_and_opens(self):
		frappe.set_user(self.shopper)

		self.assertEqual(get_order_access(self.order), CUSTOMER_ACCESS)
		listed = {row["name"]: row for row in build_order_list_view()["orders"]}
		self.assertEqual(set(listed), {self.order})
		self.assertEqual(account.get_order(self.order)["access"], CUSTOMER_ACCESS)
		# Nobody chose cash on delivery on an order taken at the office.
		self.assertEqual(listed[self.order]["payment_state"]["key"], "pending")
		view = build_order_detail_view(self.order)
		self.assertEqual(view["payment_summary"]["state_key"], "pending")
		self.assertIsNone(view["payment_summary"]["method"])

	# //// Neoffice — added tests: how a transfer order is paid, and its state in the buyer's language.
	def test_a_transfer_order_says_how_it_is_paid(self):
		values = {"owner": self.shopper, "custom_ecommerce_payment_mode": TRANSFER}
		frappe.db.set_value("Sales Order", self.order, values)
		frappe.set_user(self.shopper)

		order = account.get_order(self.order)

		self.assertTrue(order.get("payment_instructions"))
		self.assertIn("download_pdf", order.get("payment_slip_url") or "")
		_order, details = confirmation.get_owned_order_summary(self.order)
		self.assertEqual(details["payment_instructions"], order["payment_instructions"])

	def test_the_page_after_the_payment_names_the_method_as_the_checkout_did(self):
		"""It said « Stripe », the company that moves the money, to a buyer who had chosen « Credit Card »."""
		field = "custom_ecommerce_payment_mode"
		names = {"Stripe": "Credit Card", "COD": "Cash on Delivery"}
		names |= {method: get_method_name(method) for method in OFFLINE_METHODS}
		for method, name in names.items():
			with self.subTest(method=method):
				frappe.db.set_value("Sales Order", self.order, {"owner": self.shopper, field: method})
				with self.set_user(self.shopper):
					_order, details = confirmation.get_owned_order_summary(self.order)
				self.assertEqual(details["payment_name"], _(name))
		frappe.db.set_value("Sales Order", self.order, field, None)
		with self.set_user(self.shopper):
			self.assertIsNone(
				account.get_order(self.order)["payment_name"], "a free order was paid by nothing"
			)

		frappe.set_user(self.shopper)
		page = render_starter_page("account/orders/confirmation")
		self.assertIn('x-text="details?.payment_name"', page)
		self.assertNotIn("details?.payment_mode", page)

	def test_an_order_on_hold_says_so_in_the_buyer_s_language(self):
		frappe.db.set_value("Sales Order", self.order, {"owner": self.shopper, "status": "On Hold"})
		frappe.set_user(self.shopper)

		# The word is ERPNext's to translate: what is ours is that the status goes through the translator.
		with patch("commera.orders.lifecycle._", side_effect=lambda text, *args, **kwargs: f"[{text}]"):
			self.assertEqual(account.get_order(self.order)["stage"]["label"], "[On Hold]")

	def test_it_is_read_only(self):
		frappe.set_user(self.shopper)
		view = build_order_detail_view(self.order)

		self.assertFalse(view["is_owner"])
		self.assertEqual((view["can_cancel"], view["can_return"], view["invoice_url"]), (False, False, None))
		with self.assertRaises(frappe.DoesNotExistError):
			orders.cancel_order(self.order)

	def test_it_can_be_printed_and_paid_as_on_the_old_page(self):
		frappe.set_user(self.shopper)
		# Whether the site offers paying online at all is ERPNext's setting: said either way here.
		with patch("erpnext.templates.pages.order.get_payment_details", return_value=(False, 0)):
			documents = build_order_detail_view(self.order)["documents"]

		self.assertIn("/printview?", documents["print_url"])
		self.assertIsNone(documents["pay_url"])
		with patch("erpnext.templates.pages.order.get_payment_details", return_value=(True, 12)):
			self.assertIn("make_payment_request", build_order_detail_view(self.order)["documents"]["pay_url"])
			# Cash on delivery chosen on the shop: nothing is owed online.
			frappe.db.set_value("Sales Order", self.order, "order_type", "Shopping Cart")
			self.assertIsNone(build_order_detail_view(self.order)["documents"]["pay_url"])
			# A bank transfer is paid with the order's slip: no second way to pay it.
			transfer = {"order_type": "Sales", "custom_ecommerce_payment_mode": TRANSFER}
			frappe.db.set_value("Sales Order", self.order, transfer)
			self.assertIsNone(build_order_detail_view(self.order)["documents"]["pay_url"])

	def test_pay_is_sent_as_the_old_page_sent_it(self):
		"""ERPNext takes a payment request by POST with the session's token: a link to it answers 403."""
		frappe.set_user(self.shopper)
		use_request(self, "/account/orders/detail")
		self.addCleanup(setattr, frappe.local, "form_dict", frappe.local.form_dict)
		frappe.local.form_dict = frappe._dict(order_id=self.order)
		with patch("erpnext.templates.pages.order.get_payment_details", return_value=(True, 12)):
			html = render_starter_page("account/orders/detail")

		self.assertNotIn('href="/api/method/', html)
		form = re.search(r'<form[^>]*make_payment_request"[^>]*>.*?</form>', html, re.S)
		self.assertIsNotNone(form)
		self.assertIn('method="post"', form.group(0))
		fields = dict(re.findall(r'name="(\w+)" value="([^"]*)"', form.group(0)))
		token = fields.pop("csrf_token", "")
		self.assertEqual(token, frappe.local.session.data.csrf_token)
		self.assertTrue(token)
		self.assertEqual(
			fields,
			{"dn": self.order, "dt": "Sales Order", "submit_doc": "1", "order_type": "Shopping Cart"},
		)

	def test_the_scripts_of_a_page_to_pay_send_the_token_of_its_form(self):
		"""The form makes the token once the head of the page is written: each visit recorded from there answered 400."""
		frappe.set_user(self.shopper)
		use_request(self, "/account/orders/detail")
		for holder, name in ((frappe.local, "form_dict"), (frappe.session.data, "csrf_token")):
			self.addCleanup(setattr, holder, name, getattr(holder, name))
		frappe.local.form_dict = frappe._dict(order_id=self.order)
		frappe.session.data.csrf_token = None
		# A request makes the environment of its templates once, with the token it finds then.
		for environment in ("jenv_restricted", "jenv_unrestricted"):
			setattr(frappe.local, environment, None)
			self.addCleanup(setattr, frappe.local, environment, None)
		with patch("erpnext.templates.pages.order.get_payment_details", return_value=(True, 12)):
			html = render_starter_page("account/orders/detail")

		sent = re.findall(r"""csrf_token["']?\s*[:=]\s*(null|["'][^"']*["'])""", html)
		self.assertGreaterEqual(len(sent), 2)
		self.assertEqual({token.strip("\"'") for token in sent}, {frappe.session.data.csrf_token})

	def test_a_draft_and_another_customers_order_stay_closed(self):
		frappe.set_user(self.shopper)

		for name in (self.draft, self.foreign):
			with self.subTest(name):
				self.assertIsNone(get_order_access(name))
				with self.assertRaises(frappe.PermissionError):
					account.get_order(name)

	def test_an_order_the_shopper_placed_is_still_theirs(self):
		frappe.db.set_value("Sales Order", self.order, "owner", self.shopper)
		frappe.set_user(self.shopper)

		self.assertEqual(get_order_access(self.order), OWNER_ACCESS)

	def test_a_portal_account_without_the_customer_role_sees_nothing_of_the_office(self):
		stranger = make_website_user()
		frappe.set_user(stranger)

		self.assertIsNone(get_order_access(self.order))
		self.assertEqual(build_order_list_view()["orders"], [])
