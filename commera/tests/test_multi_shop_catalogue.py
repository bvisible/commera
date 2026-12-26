# //// Neoffice — added file (no upstream equivalent)
"""Each shop sells its own (shop.py): a product reserved for another shop is on no surface of this one, and each shop
keeps its cart, its prices, its orders and its address."""

from types import SimpleNamespace
from unittest.mock import patch
from urllib.parse import urlsplit

import frappe
from frappe.utils import get_url, set_request, today
from frappe.website.serve import get_response

from commera import shop
from commera.api.admin.orders import get_orders
from commera.api.cart import update_variant
from commera.cart_stock import get_cart_price
from commera.catalog.recommendations import get_recommended_products
from commera.checkout.payments import validate_cart_market
from commera.commera_ecommerce.doctype.commera_cart.commera_cart import (
	adopt_guest_cart,
	get_session_cart_meta,
)
from commera.commera_ecommerce.doctype.commera_menu.menu_links import get_linked_products
from commera.localization.routing import localize_request
from commera.loyalty.recommendations import keep_offered
from commera.sdk import cart as cart_sdk
from commera.sdk import catalog
from commera.search.engine_cache import clear_search_engine
from commera.search.sqlite_product_search import SqliteProductSearch
from commera.storefront_cache import bump_epochs
from commera.tests import test_offline_payments as offline_tests
from commera.tests import test_payment_hooks as hooks
from commera.tests.guest_gate_support import CUSTOMER, DOMAINS, PRICE, SALE_PRICE, STAFF, VISITOR
from commera.tests.shop_support import TRADE_SHOP, leave_shop, use_shop
from commera.tests.test_guest_gates import PageCase
from commera.tests.test_multi_shop_front_door import (
	allow_items_without_a_website_item,
	choose_a_qr_mode,
	use_the_site_company,
)
from commera.tests.test_product_onboarding import SIZES
from commera.utils import get_product_list
from commera.www.cart.permalink import get_cart_lines
from commera.www.og_image_render import serve_og_image

HERE = TRADE_SHOP
ELSEWHERE = "ZZ Other Shop"
MAIN = "ZZ Main Shop"
LISTING = "Commera Shop Listing"
PAGE = "Style Attribute Variant"
TRADE_PRICE = 1111.0


def list_for(page: str, *shops) -> None:
	for index, name in enumerate(shops, 1):
		row = {"doctype": LISTING, "parent": page, "parenttype": PAGE, "parentfield": "custom_shops"}
		frappe.get_doc({**row, "idx": index, "shop": name}).db_insert()
	bump_epochs(*DOMAINS, immediate=True)


def make_profile(title: str, domain: str) -> str:
	"""A shop's row alone: the theme's own hooks on a new profile are not what these tests are about."""
	online = {"enabled": 1, "website_online": 1}  # a row alone takes no default
	profile = frappe.get_doc(
		{"doctype": "Website Profile", "title": title, "primary_domain": domain, **online}
	)
	profile.name = title
	profile.db_insert()
	return title


class ShopCase(PageCase):
	"""The product of the visitor-rules tests, and a second one of another model, that no shop reserves."""

	def setUp(self):
		super().setUp()
		template = self.make_item_template()
		sizes = {size: self.make_size_item(size, template) for size in SIZES}
		self.other = self.make_style_attribute_variant(sizes, item_template=template)
		for item_code in sizes.values():
			self.set_price(item_code, PRICE)
			self.set_sale_price(item_code, SALE_PRICE)
			stock = {"doctype": "Bin", "item_code": item_code, "warehouse": self.warehouse, "actual_qty": 5}
			frappe.get_doc(stock).insert(ignore_permissions=True)
		frappe.db.set_value(PAGE, self.other.name, "is_published", 1)
		# The merchant feed leaves out a product without a picture.
		pictured = frappe.get_doc(PAGE, self.variant.name)
		pictured.append("images", {"image": "/files/zz-shop.jpg"})
		pictured.save(ignore_permissions=True)
		# A site's own search index does not hold these products: the search is read in the database, on every site alike.
		# What the index answers is in search/test_search_in_several_shops.py.
		self.enterContext(patch.object(SqliteProductSearch, "INDEX_NAME", "zz_no_such_index.db"))
		clear_search_engine()
		self.addCleanup(clear_search_engine)

	def add_to_cart(self, item_code: str) -> None:
		frappe.set_user(CUSTOMER)
		cart_sdk.add_lines([{"item_code": item_code, "qty": 1}])

	def get_body(self, path: str) -> str:
		set_request(method="GET", path=path)
		return get_response().get_data(as_text=True)

	def get_markdown_status(self, path: str) -> int:
		"""A `.md` page is routed by the before_request hook, which a bare request does not run."""
		frappe.set_user(VISITOR)
		set_request(method="GET", path=path)
		localize_request()
		return get_response().status_code

	def switches_size(self, name: str, item_code: str) -> bool:
		try:
			update_variant(name, variant=item_code)
		except frappe.DoesNotExistError:
			return False
		return True

	def adds_to_cart(self, item_code: str) -> bool:
		try:
			self.add_to_cart(item_code)
		except frappe.ValidationError:
			return False
		return True

	def surfaces(self) -> dict:
		"""Every way the storefront shows or sells the product, and whether it does."""
		name, route, code = self.variant.name, self.route, self.size_item_codes[0]
		word = self.variant.attribute_value
		other = frappe._dict(configurator=self.other.configurator, item_group=self.item_group)
		menu = self.variant.configurator
		frappe.set_user(VISITOR)
		shown = {
			"grid": name in [card["name"] for card in get_product_list(product_list=[name])],
			"search": route in frappe.as_json(catalog.list_products(query=word)["products"]),
			"typeahead": route in frappe.as_json(catalog.get_typeahead(word)["products"]),
			"product": catalog.get_product(route) is not None,
			"page": self.get_status(VISITOR, f"/products/{route}") == 200,
			"markdown": self.get_markdown_status(f"/products/{route}.md") == 200,
			"recommended": name in [card["name"] for card in get_recommended_products(other)],
			"proposed": keep_offered([name], [self.other.configurator], 5) == [name],
			"menu": bool(get_linked_products([menu])[menu].route),
			"sitemap": route in self.get_body("/sitemap-products-1.xml"),
			"feed": route in self.get_body("/feeds/google-merchant.xml"),
			"llms": route in self.get_body("/llms-full.txt"),
			"link": bool(get_cart_lines({code: 1}, [])),
			"size": self.switches_size(name, code),
		}
		shown["cart"] = self.adds_to_cart(code)
		frappe.set_user(VISITOR)
		return shown


class TestEachShopItsOwnCatalogue(ShopCase):
	def test_a_product_reserved_for_another_shop_is_on_no_surface(self):
		list_for(self.variant.name, ELSEWHERE)
		use_shop(self, HERE)
		self.assertEqual([surface for surface, shown in self.surfaces().items() if shown], [])
		with self.assertRaises(frappe.DoesNotExistError):
			serve_og_image(self.route)

	def test_it_is_on_every_surface_of_its_own_shop(self):
		list_for(self.variant.name, ELSEWHERE)
		use_shop(self, ELSEWHERE)
		self.assertEqual([surface for surface, shown in self.surfaces().items() if not shown], [])

	def test_the_main_shop_leaves_it_out_and_keeps_what_no_shop_reserves(self):
		list_for(self.variant.name, ELSEWHERE)
		use_shop(self, MAIN, is_default=1)
		names = [self.variant.name, self.other.name]
		self.assertEqual([card["name"] for card in get_product_list(product_list=names)], [self.other.name])

	def test_a_shop_that_sells_only_its_own_leaves_the_others_out(self):
		list_for(self.variant.name, HERE)
		use_shop(self, HERE, custom_only_listed_products=1)
		names = [self.variant.name, self.other.name]
		self.assertEqual([card["name"] for card in get_product_list(product_list=names)], [self.variant.name])

	def test_checkout_refuses_what_the_shop_does_not_sell(self):
		list_for(self.variant.name, ELSEWHERE)
		use_shop(self, HERE)
		line = frappe._dict(item_code=self.size_item_codes[0], is_free_item=0)
		priced = patch("commera.checkout.payments.is_priced_in", return_value=True)
		available = patch("commera.checkout.payments.validate_available")
		with priced, available, self.assertRaisesRegex(frappe.ValidationError, "not sold in this shop"):
			validate_cart_market(SimpleNamespace(items=[line]))

	def test_the_page_another_shop_keeps_online_does_not_sell_what_this_one_withdrew(self):
		code = self.size_item_codes[0]
		own = {
			"doctype": "Color Size Item",
			"parent": self.other.name,
			"parenttype": PAGE,
			"parentfield": "sizes",
		}
		frappe.get_doc({**own, "item_code": code, "size": SIZES[0]}).db_insert()
		list_for(self.variant.name, ELSEWHERE)
		list_for(self.other.name, HERE)
		use_shop(self, HERE)
		self.assertEqual(shop.get_unsold_items([code]), set())

		frappe.db.set_value(PAGE, self.other.name, "is_published", 0)

		self.assertEqual(shop.get_unsold_items([code]), {code})


class TestEachShopItsOwnCartAndPrices(ShopCase):
	def test_a_shopper_has_one_cart_per_shop(self):
		code = self.size_item_codes[0]
		use_shop(self, HERE)
		self.add_to_cart(code)
		first = get_session_cart_meta(["name"]).name
		use_shop(self, ELSEWHERE)
		self.assertIsNone(get_session_cart_meta(["name"]))
		self.add_to_cart(code)
		self.assertNotEqual(get_session_cart_meta(["name"]).name, first)
		use_shop(self, HERE)
		self.assertEqual(get_session_cart_meta(["name"]).name, first)

	def test_a_guest_cart_joins_the_cart_of_its_own_shop_on_sign_in(self):
		use_shop(self, HERE)
		self.add_to_cart(self.size_item_codes[0])
		here = get_session_cart_meta(["name"]).name
		use_shop(self, MAIN, is_default=1)
		self.add_to_cart(self.other.sizes[0].item_code)
		main = get_session_cart_meta(["name"]).name
		self.assertNotEqual(here, main)
		frappe.set_user("Administrator")
		key = frappe.generate_hash(length=20)
		line = {"item_code": self.size_item_codes[1], "qty": 1}
		guest = {"doctype": "Commera Cart", "cart_key": key, "shop": HERE, "lines": [line]}
		frappe.get_doc(guest).insert(ignore_permissions=True)
		# A sign-in runs before the domain is read.
		leave_shop(self)
		frappe.set_user(CUSTOMER)
		# No request here, so no cookie to clear.
		module = "commera.commera_ecommerce.doctype.commera_cart.commera_cart"
		with patch(f"{module}.clear_guest_cart_cookie"):
			adopt_guest_cart(key)
		self.assertIn(self.size_item_codes[1], self.items_of(here))
		self.assertNotIn(self.size_item_codes[1], self.items_of(main))

	def items_of(self, cart: str) -> list:
		return [row.item_code for row in frappe.get_doc("Commera Cart", cart).lines]

	def test_a_shop_with_a_price_list_shows_and_charges_it(self):
		trade = self.make_price_list("Trade")
		code = self.size_item_codes[0]
		row = {
			"doctype": "Item Price",
			"item_code": code,
			"price_list": trade,
			"price_list_rate": TRADE_PRICE,
		}
		frappe.get_doc(row).insert()
		frappe.set_user(CUSTOMER)
		use_shop(self, HERE, price_list=trade)
		self.assertEqual(get_cart_price(code)[1], TRADE_PRICE)
		use_shop(self, MAIN, is_default=1)
		self.assertEqual(get_cart_price(code)[1], SALE_PRICE)


class TestEachShopItsOwnAddress(PageCase):
	def test_a_shop_writes_its_links_on_its_own_domain(self):
		from commera import shop

		self.addCleanup(setattr, frappe.local, "conf", frappe.local.conf)
		use_shop(self, MAIN, is_default=1, primary_domain="zz-main.example.test")
		shop.use_shop_address()
		self.assertNotIn("zz-main.example.test", get_url("/cart"))
		use_shop(self, HERE, primary_domain="zz-trade.example.test")
		shop.use_shop_address()
		# A development bench adds its own port to the address: the shop answers for the name and the page.
		link = urlsplit(get_url("/cart"))
		self.assertEqual((link.scheme, link.hostname, link.path), ("https", "zz-trade.example.test", "/cart"))

	def test_a_shop_s_robots_txt_names_its_own_sitemap(self):
		from commera import shop
		from commera.migrate import ROBOTS_MARKER

		use_shop(self, HERE, primary_domain="zz-trade.example.test")
		robots = f"{ROBOTS_MARKER}\nUser-agent: *\nSitemap: https://erp.example.test/sitemap.xml\n"
		context = frappe._dict(robots_txt=robots)
		shop.rewrite_robots(context)
		self.assertIn("Sitemap: https://zz-trade.example.test/sitemap.xml", context.robots_txt)

	def test_an_order_s_e_mail_leads_back_to_its_shop(self):
		if not frappe.db.exists("DocType", "Website Profile"):
			self.skipTest("one shop only on a site without the theme")
		from commera.order_access import get_order_email_origin

		name = make_profile("ZZ Mail Shop", "zz-mail.example.test")
		self.assertEqual(get_order_email_origin(name), "https://zz-mail.example.test")

	def test_the_merchant_lists_the_orders_of_one_shop(self):
		if not frappe.get_meta("Sales Order").has_field("neo_website_profile"):
			self.skipTest("an order says its shop with the theme's field")
		for name, profile in (("ZZ-SHOP-ORDER-HERE", HERE), ("ZZ-SHOP-ORDER-THERE", ELSEWHERE)):
			order = {"doctype": "Sales Order", "order_type": "Shopping Cart", "docstatus": 1}
			order.update(
				customer_name="ZZ Shop Buyer", status="To Deliver and Bill", transaction_date=today()
			)
			row = frappe.get_doc({**order, "neo_website_profile": profile})
			row.name = name
			row.db_insert()
		frappe.set_user(STAFF)
		listed = frappe.as_json(get_orders(search="ZZ-SHOP-ORDER", website_profile=HERE))
		self.assertIn("ZZ-SHOP-ORDER-HERE", listed)
		self.assertNotIn("ZZ-SHOP-ORDER-THERE", listed)


class TestTheShopsOfAWebsiteItem(ShopCase):
	def test_the_product_s_pages_take_the_shops_of_its_website_item(self):
		from commera.webshop_catalog import shop_listing

		if not shop_listing.has_source():
			self.skipTest("no webshop Website Item with shops on this site")
		item = frappe.get_doc({"doctype": "Website Item", "item_code": self.item_template, "published": 1})
		item.web_item_name = item.name = f"ZZ-SHOP-ITEM-{self.suffix}"
		item.db_insert()
		site = {"doctype": "Website Item Site", "parent": item.name, "parenttype": "Website Item"}
		frappe.get_doc(
			{**site, "parentfield": "neo_website_profiles", "website_profile": ELSEWHERE}
		).db_insert()
		self.assertEqual(shop_listing.sync_products([self.item_template]), 1)
		listed = {"parent": self.variant.name, "parenttype": PAGE}
		self.assertEqual(frappe.get_all(LISTING, filters=listed, pluck="shop"), [ELSEWHERE])
		self.assertEqual(shop_listing.sync_products([self.item_template]), 0)


class TestPayingOnAccountIsForResellers(offline_tests.OfflineCase):
	@classmethod
	def setUpClass(cls):
		if not frappe.db.exists("Company", hooks.COMPANY):
			use_the_site_company(cls)
		super().setUpClass()

	def setUp(self):
		choose_a_qr_mode()
		super().setUp()
		if not frappe.get_meta("Customer").has_field("commera_b2b_status"):
			self.skipTest("business accounts are not installed on this site")
		# The base fixtures approve their buyer: here each test says what this one is.
		frappe.db.set_value("Customer", self.customer, "commera_b2b_status", "")

	def create_cart_quotation(self):
		allow_items_without_a_website_item(self)
		return offline_tests.OfflineCase.create_cart_quotation(self, currency=hooks.CURRENCY)

	def test_a_plain_customer_is_not_offered_it(self):
		self.assertNotIn(offline_tests.ACCOUNT, self.offered())

	def test_an_approved_business_account_is(self):
		frappe.db.set_value("Customer", self.customer, "commera_b2b_status", "Approved")
		self.assertIn(offline_tests.ACCOUNT, self.offered())

	def test_a_member_of_a_group_the_business_shop_admits_is(self):
		group = frappe.db.get_value("Customer", self.customer, "customer_group")
		use_shop(self, HERE, b2b_only=1, allowed_customer_groups=[group])
		self.quotation.neo_website_profile = None
		self.assertIn(offline_tests.ACCOUNT, self.offered())
