# //// Neoffice — added file (no upstream equivalent)

# The shop's pages can wear the Builder's site header, so a site has one bar: set in one place, the same on a
# Builder page and on the shop. Behind `commera_builder_header`; with it off the shop keeps its own header.

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils.jinja import get_jenv
from jinja2 import Undefined
from markupsafe import Markup

from commera.shop_chrome import get_bridge
from commera.shop_themes.theme_resolver import get_theme_environment
from commera.tests.test_country_switcher import STARTER_THEME

KEY = {"commera_builder_header": 1}
BUILDER_BAR = '<header class="site-header">builder bar</header>'
OWN_BAR = "data-menu-entry"


def render_header(**extra):
	environment = get_theme_environment(get_jenv(), [str(STARTER_THEME)])
	section = frappe._dict(settings=frappe._dict(menu="main-menu", show_search=True))
	menu = {
		"handle": "main-menu",
		"title": "Main menu",
		"items": [{"title": "Boards", "url": "/c/boards", "items": []}],
	}
	commera = frappe._dict(shop=frappe._dict(get_menu=lambda name: menu))
	context = {"section": section, "commera": commera, "theme": {}, "shop_name": "Linen House", **extra}
	return environment.get_template("theme://sections/header.html").render(context)


class TestBuilderHeaderOnTheShop(IntegrationTestCase):
	def test_with_the_key_off_the_shop_keeps_its_own_header(self):
		calls = []

		def builder_bar(**kwargs):
			calls.append(kwargs)
			return Markup(BUILDER_BAR)

		html = render_header(render_site_header=builder_bar)

		self.assertIn(OWN_BAR, html)
		self.assertNotIn("builder bar", html)
		self.assertEqual(calls, [])

	def test_with_the_key_on_the_shop_wears_the_builders_header(self):
		calls = []

		def builder_bar(**kwargs):
			calls.append(kwargs)
			return Markup(BUILDER_BAR)

		with patch.dict(frappe.local.conf, KEY):
			html = render_header(render_site_header=builder_bar)

		self.assertIn("builder bar", html)
		self.assertNotIn(OWN_BAR, html)
		# the shop renders the page itself: its scripts are on it already
		self.assertEqual(calls, [{"standalone": True, "shop_page": True}])

	def test_a_builder_with_no_header_configured_leaves_the_shop_its_own(self):
		with patch.dict(frappe.local.conf, KEY):
			html = render_header(render_site_header=lambda **kwargs: "")

		self.assertIn(OWN_BAR, html)

	def test_a_site_without_the_builder_keeps_the_shops_own_header(self):
		with patch.dict(frappe.local.conf, KEY):
			html = render_header(render_site_header=Undefined())

		self.assertIn(OWN_BAR, html)


class TestTheBridgeTheBuilderReads(IntegrationTestCase):
	def test_with_the_key_off_the_builder_has_no_shop_to_lead_to(self):
		self.assertIsNone(get_bridge())

	def test_with_the_key_on_the_builders_icons_lead_to_the_shops_pages(self):
		with patch.dict(frappe.local.conf, KEY):
			bridge = get_bridge(shop_page=True)

		self.assertEqual(bridge["name"], "commera")
		self.assertEqual(bridge["cart_url"], "/cart")
		self.assertEqual(bridge["search_url"], "/search")
		self.assertEqual(bridge["login_url"], "/account/login")
		self.assertEqual(bridge["account_url"], "/account/dashboard")
		self.assertEqual(bridge["orders_url"], "/account/orders")
		self.assertEqual(bridge["wishlist_url"], "/account/wishlist")

	def test_a_page_that_is_not_the_shops_loads_its_sdk_the_shops_own_do_not(self):
		with patch.dict(frappe.local.conf, KEY):
			elsewhere = get_bridge(shop_page=False)
			on_the_shop = get_bridge(shop_page=True)

		self.assertIn("commera_storefront_config", elsewhere["head_html"])
		self.assertEqual(on_the_shop["head_html"], "")

	def test_the_builder_finds_the_bridge_in_the_hooks(self):
		self.assertEqual(frappe.get_hooks("shop_chrome_bridge"), ["commera.shop_chrome.get_bridge"])
