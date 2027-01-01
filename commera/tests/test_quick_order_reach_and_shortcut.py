# //// Neoffice — added file (no upstream equivalent). What a screen test of the quick order found: where the page is
# served, the documented shortcut, a call without its argument, and what a visitor's calls can reach.
"""The quick order has a page of the theme at the address its menu entry gives, a Ctrl+Enter that sends from a cell, methods
that answer a refusal (never a 500) to a call without its argument, and a shelf that never lists an item the shop does not
sell to a visitor."""

import inspect
import os
import re
import runpy
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.tests.roles import as_role

import commera
from commera import account_menu, quick_order
from commera.shop_themes.theme_resolver import find_theme_page

PACKAGE = os.path.dirname(commera.__file__)
PAGE = os.path.join(PACKAGE, "themes", "commera_standard", "pages", "quick_order.html")


class TestTheQuickOrderIsServedAtItsAddress(IntegrationTestCase):
	def test_the_address_of_the_menu_entry_is_the_one_the_theme_page_answers(self):
		# The old shop has a page at /quick-order too: while the theme resolves nothing there, the old page answers and
		# the theme's page is out of reach (it was only served at /quick_order, the name of its file).
		with as_role("Guest"):
			found = find_theme_page(account_menu.QUICK_ORDER_ROUTE.strip("/"), "fr")

		self.assertIsNotNone(found, "no theme page is resolved at " + account_menu.QUICK_ORDER_ROUTE)
		self.assertEqual(found[1], account_menu.QUICK_ORDER_PAGE)


class TestAVisitorFindsTheQuickOrder(IntegrationTestCase):
	def test_the_cart_and_the_list_draw_it(self):
		# A visitor has no account menu: these two are his only ways to the page.
		theme = os.path.join(PACKAGE, "themes", "commera_standard")
		for template in ("pages/cart/cart.html", "components/product_listing.html"):
			with open(os.path.join(theme, template), encoding="utf-8") as source:
				page = source.read()
			self.assertRegex(
				page, r"\{% if quick_order_offered %\}.*\{\{ url\('/quick-order'\) \| e \}\}", template
			)

	def test_the_cart_says_whether_the_shop_offers_it(self):
		for offered in (True, False):
			with (
				patch.object(account_menu, "quick_order_is_offered", return_value=offered),
				patch("commera.referral_links.apply_link_code"),
				patch("commera.discovery.seo.build_page_seo", return_value={}),
			):
				theme = os.path.join(PACKAGE, "themes", "commera_standard")
				page = runpy.run_path(os.path.join(theme, "pages", "cart", "cart.py"))
				context = page["get_context"](frappe._dict())

			self.assertIs(context.quick_order_offered, offered)


class TestTheShortcutSendsFromACell(IntegrationTestCase):
	def test_a_cell_does_not_swallow_the_key_of_the_page_shortcut(self):
		page = open(PAGE, encoding="utf-8").read()
		root = re.search(r"@keydown\.ctrl\.enter\.window[^\s>]*", page)
		self.assertIsNotNone(root, "the page lost its Ctrl+Enter shortcut")

		# The Enter of a cell and of the search field must leave Ctrl+Enter and Cmd+Enter to the page: Alpine's
		# `.enter` hears them too, and has no modifier that says "alone", so neither may stop the key.
		handlers = re.findall(r"@keydown\.enter([\w.]*)=", page)
		self.assertEqual(len(handlers), 2, "the search field and the cells each have their Enter")
		for handler in handlers:
			self.assertNotIn(
				"stop", handler, "an Enter of the page stops the key before the page's Ctrl+Enter"
			)


class TestACallWithoutItsArgumentIsARefusal(IntegrationTestCase):
	def test_a_method_a_visitor_may_call_has_no_required_argument_that_makes_a_500(self):
		# A call with no argument at all is a TypeError (an HTTP 500 and one Error Log row per call, from a visitor).
		for method in (
			quick_order.add_lines,
			quick_order.get_matrix,
			quick_order.resolve_code,
			quick_order.search_references,
		):
			function = getattr(method, "__wrapped__", method)
			required = [
				name
				for name, parameter in inspect.signature(function).parameters.items()
				if parameter.default is inspect.Parameter.empty
			]
			self.assertEqual(required, [], f"{function.__name__} needs {required}")


class TestAVisitorNeverSeesWhatTheShopDoesNotSell(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		group = frappe.db.get_value("Item Group", {"is_group": 0}, "name")
		self.codes = {}
		for suffix, internal in (("INT", 1), ("PLAIN", 0)):
			code = f"ZZ-QO-{suffix}-{frappe.generate_hash(length=6)}"
			frappe.get_doc(
				{
					"doctype": "Item",
					"item_code": code,
					"item_name": code,
					"item_group": group,
					"stock_uom": "Nos",
					"is_stock_item": 0,
					"is_internal_item": internal,
				}
			).insert(ignore_permissions=True)
			self.codes[suffix] = code

	def test_an_internal_item_and_an_unpublished_one_are_not_for_sale_to_a_visitor(self):
		with as_role("Guest"):
			shelf = quick_order.get_shelf(list(self.codes.values()))

		self.assertEqual(set(shelf.for_sale) & set(self.codes.values()), set())

	def test_a_visitor_cannot_put_them_in_a_cart_by_a_direct_call(self):
		lines = [{"item_code": code, "qty": 2} for code in self.codes.values()]
		with as_role("Guest"):
			try:
				answer = quick_order.add_lines(lines)
			except frappe.PermissionError:
				return  # a closed shop refuses the whole send: nothing entered

		self.assertEqual(answer["added"], [])
		self.assertEqual({row["item_code"] for row in answer["refused"]}, set(self.codes.values()))
