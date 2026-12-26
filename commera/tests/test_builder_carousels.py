# //// Neoffice — added file (no upstream equivalent): the product and brand carousels a Builder page includes.
"""What a stored Builder page draws when it includes the carousels, fed by Commera's data."""

import json
from unittest.mock import patch
from urllib.parse import quote

import erpnext
import frappe
from bs4 import BeautifulSoup
from frappe.model.base_document import get_controller
from frappe.utils.jinja import get_jenv

from commera.localization import url
from commera.sdk.format import money_html, product_url
from commera.storefront_cache import bump_epochs
from commera.tests.test_dormant import load_hooks, site_config
from commera.tests.webshop_catalog_support import IsolatedOnboarding
from commera.webshop_catalog.fields import MODULE

PRODUCTS = "commera/templates/includes/product_carousel.html"
BRANDS = "commera/templates/includes/brand_carousel.html"
PRODUCT_PARAMS = {
	"carousel_title": "",
	"carousel_limit": 8,
	"carousel_sort_by": "creation",
	"carousel_sort_order": "desc",
	"carousel_brand": "",
	"carousel_item_group": "",
	"show_discounted_only": False,
	"hide_without_image": False,
	"view_more_link": "",
	"view_more_text": "View More",
}
BRAND_PARAMS = {
	"carousel_title": "",
	"carousel_limit": 20,
	"carousel_sort_by": "brand_name",
	"show_product_count": False,
	"hide_without_image": False,
	"view_more_link": "",
	"view_more_text": "View More",
}


def render(path, context=None, **params):
	"""As a Builder block writes it: one `set` per parameter, then the include. A new request each time."""
	forget_printed_assets()
	sets = "".join(f"{{%- set {name} = {json.dumps(value)} -%}}" for name, value in params.items())
	return frappe.render_template(f'{sets}{{% include "{path}" %}}', context or {})


def forget_printed_assets():
	if hasattr(frappe.local, "commera_carousel_assets"):
		del frappe.local.commera_carousel_assets


def soup(html):
	return BeautifulSoup(html, "html.parser")


def texts(html, selector):
	return [node.get_text(strip=True) for node in soup(html).select(selector)]


class CarouselCase(IsolatedOnboarding):
	def setUp(self):
		super().setUp()
		frappe.db.set_single_value("Commera Settings", "storefront_published", 1)
		self.forget_settings()
		self.addCleanup(frappe.set_user, "Administrator")
		self.brand = self.make_brand("Alpine")

	def make_brand(self, label, image=None, description=None):
		brand = frappe.new_doc("Brand")
		brand.brand = f"{label} {self.suffix}"
		brand.image = image
		brand.description = description
		brand.insert()
		return brand.name

	def make_product(
		self,
		title,
		brand=None,
		item_group=None,
		price=None,
		sale=None,
		image=True,
		published=True,
		stock=False,
	):
		template = self.make_item_template()
		values = {"brand": brand or self.brand}
		if item_group:
			values["item_group"] = item_group
		frappe.db.set_value("Item", template, values)
		size = self.make_size_item("S", template)
		# A stock item with no stock is sold out; one that holds no stock is always there.
		frappe.db.set_value("Item", size, "is_stock_item", int(stock))
		variant = self.make_style_attribute_variant({"S": size}, item_template=template)
		frappe.db.set_value(
			"Style Attribute Variant",
			variant.name,
			{"display_name": title, "is_published": int(published)},
		)
		if price is not None:
			self.set_price(size, price)
		if sale is not None:
			self.set_sale_price(size, sale)
		if image:
			self.add_picture(variant.name)
		return variant

	def make_pricing_rule(self, item_code, **values):
		"""A selling Pricing Rule giving 10 % off the item, which counts as a promotion for every visitor."""
		frappe.get_doc(
			{
				"doctype": "Pricing Rule",
				"title": f"ZZ Carousel {frappe.generate_hash(length=8)}",
				"apply_on": "Item Code",
				"price_or_product_discount": "Price",
				"selling": 1,
				"currency": erpnext.get_default_currency(),
				"rate_or_discount": "Discount Percentage",
				"discount_percentage": 10,
				"items": [{"item_code": item_code}],
				**values,
			}
		).insert(ignore_permissions=True)
		bump_epochs("catalog", "prices", "discounts", "shop", immediate=True)
		self.addCleanup(bump_epochs, "catalog", "prices", "discounts", "shop", immediate=True)

	def set_sale_price(self, item_code, rate):
		price = frappe.new_doc("Item Price")
		price.item_code = item_code
		price.price_list = self.sale_price_list
		price.price_list_rate = rate
		price.insert()

	def add_picture(self, variant):
		frappe.get_doc(
			{
				"doctype": "Website Slideshow Item",
				"parent": variant,
				"parenttype": "Style Attribute Variant",
				"parentfield": "images",
				"idx": 1,
				"image": f"/files/{frappe.generate_hash(length=10)}.png",
			}
		).db_insert()

	def make_collection(self, variants, label="Winter"):
		collection = frappe.new_doc("Commera Collection")
		collection.title = f"{label} {self.suffix}"
		for variant in variants:
			collection.append("products", {"product": variant.configurator})
		collection.insert()
		return collection.title

	def titles(self, **params):
		params.setdefault("carousel_brand", self.brand)
		return texts(render(PRODUCTS, **params), ".wsp-card__title")


class TestProductCarousel(CarouselCase):
	def test_it_draws_published_products_only_newest_first(self):
		self.make_product("Older")
		self.make_product("Draft", published=False)
		self.make_product("Newer")

		self.assertEqual(self.titles(), ["Newer", "Older"])

	def test_the_row_holds_eight_products_unless_the_page_says_otherwise(self):
		for number in range(9):
			self.make_product(f"Model {number}", image=False)

		self.assertEqual(len(self.titles()), 8)
		self.assertEqual(self.titles(carousel_limit=2), ["Model 8", "Model 7"])
		self.assertEqual(len(self.titles(carousel_limit="3")), 3)
		self.assertEqual(len(self.titles(carousel_limit="")), 8)

	def test_a_limit_of_zero_draws_no_card(self):
		self.make_product("Alone")

		self.assertEqual(self.titles(carousel_limit=0), [])

	def test_the_products_are_sorted_as_the_page_asks(self):
		first = self.make_product("Cedar", price=30)
		self.make_product("Aspen", price=50)
		self.make_product("Birch", price=10)
		self.make_product("Dogwood")
		frappe.db.set_value("Style Attribute Variant", first.name, "noindex", 1)

		self.assertEqual(self.titles(carousel_sort_order="asc"), ["Cedar", "Aspen", "Birch", "Dogwood"])
		self.assertEqual(self.titles(carousel_sort_by="modified")[0], "Cedar")
		self.assertEqual(
			self.titles(carousel_sort_by="item_name", carousel_sort_order="asc"),
			["Aspen", "Birch", "Cedar", "Dogwood"],
		)
		self.assertEqual(self.titles(carousel_sort_by="item_name"), ["Dogwood", "Cedar", "Birch", "Aspen"])
		# A product with no price has nothing to compare: it comes last both ways.
		self.assertEqual(
			self.titles(carousel_sort_by="standard_rate", carousel_sort_order="asc"),
			["Birch", "Cedar", "Aspen", "Dogwood"],
		)
		self.assertEqual(
			self.titles(carousel_sort_by="standard_rate"), ["Aspen", "Cedar", "Birch", "Dogwood"]
		)
		self.assertEqual(self.titles(carousel_sort_by="ranking"), ["Dogwood", "Birch", "Aspen", "Cedar"])

	def test_one_brand_only(self):
		other = self.make_brand("Borealis")
		self.make_product("Mine")
		self.make_product("Theirs", brand=other)

		self.assertEqual(self.titles(), ["Mine"])
		self.assertEqual(self.titles(carousel_brand=other), ["Theirs"])

	def test_one_category_only_by_item_group_or_by_collection(self):
		group = frappe.new_doc("Item Group")
		group.item_group_name = f"Boots {self.suffix}"
		group.parent_item_group = self.get_root_group()
		group.custom_displayname = group.item_group_name
		group.insert()
		self.make_product("Boot", item_group=group.name)
		filed = self.make_product("Filed")
		self.make_product("Neither")
		collection = self.make_collection([filed])

		self.assertEqual(self.titles(carousel_item_group=group.name), ["Boot"])
		self.assertEqual(self.titles(carousel_item_group=collection), ["Filed"])
		self.assertEqual(self.titles(carousel_item_group=f"Nothing {self.suffix}"), [])

	def test_discounted_products_only_with_their_two_prices(self):
		self.make_product("Full price", price=100)
		reduced = self.make_product("Reduced", price=100, sale=80)

		html = render(PRODUCTS, carousel_brand=self.brand, show_discounted_only=True)

		self.assertEqual(texts(html, ".wsp-card__title"), ["Reduced"])
		self.assertEqual(texts(html, ".discount-badge"), ["- 20%"])
		currency = frappe.db.get_value("Price List", self.default_price_list, "currency")
		price = soup(html).select_one(".wsp-card__price")
		self.assertIn(soup(money_html(80, currency)).get_text(), price.get_text())
		self.assertIn(soup(money_html(100, currency)).get_text(), price.select_one("s").get_text())
		self.assertEqual(soup(html).select_one(".wsp-card__link")["href"], product_url(reduced.route))

	def test_a_product_a_pricing_rule_discounts_says_it_is_on_sale(self):
		self.make_product("Plain", price=100)
		self.make_pricing_rule(self.make_product("Ruled", price=100).item_style)
		self.make_pricing_rule(self.make_product("Break", price=100).item_style, min_qty=10)

		html = render(PRODUCTS, carousel_brand=self.brand, show_discounted_only=True)

		self.assertEqual(sorted(texts(html, ".wsp-card__title")), ["Break", "Ruled"])
		self.assertEqual(sorted(texts(html, ".discount-badge")), ["- 10%", "On sale from 10 pieces"])
		self.assertEqual(len(soup(render(PRODUCTS, carousel_brand=self.brand)).select(".discount-badge")), 2)

	def test_a_card_shows_the_picture_brand_link_and_price_of_the_shop(self):
		product = self.make_product("Parka", price=45)

		html = render(PRODUCTS, carousel_brand=self.brand)

		card = soup(html).select_one(".item-card")
		links = {a["href"] for a in card.select("a")}
		self.assertEqual(links, {product_url(product.route)})
		self.assertEqual(card.select_one(".wsp-card__brand").get_text(strip=True), self.brand)
		self.assertIn("width=640", card.select_one("img.wsp-card__image")["src"])
		self.assertIn("45", card.select_one(".wsp-card__price").get_text())
		self.assertIsNone(card.select_one(".discount-badge"))
		self.assertIsNone(card.select_one("s"))

	def test_a_sold_out_product_says_so_as_the_shop_does(self):
		self.make_product("Gone", price=100, sale=80, stock=True)

		html = render(PRODUCTS, carousel_brand=self.brand)

		self.assertEqual(texts(html, ".sold-out-badge"), [frappe._("Sold out")])
		self.assertEqual(texts(html, ".discount-badge"), [])
		self.assertIsNotNone(soup(html).select_one(".wsp-card__price s"))

	def test_a_product_without_a_price_says_it_is_unavailable(self):
		self.make_product("Unpriced")

		html = render(PRODUCTS, carousel_brand=self.brand)

		self.assertIn(frappe._("Unavailable"), soup(html).select_one(".wsp-card__price").get_text())

	def test_products_without_a_photo_can_be_left_out(self):
		self.make_product("Pictured")
		self.make_product("Bare", image=False)

		html = render(PRODUCTS, carousel_brand=self.brand)
		self.assertEqual(len(soup(html).select(".wsp-card__placeholder")), 1)
		self.assertEqual(self.titles(hide_without_image=True), ["Pictured"])
		self.assertEqual(self.titles(hide_without_image=True, carousel_limit=1), ["Pictured"])

	def test_merchant_and_page_texts_are_escaped(self):
		brand = self.make_brand('Rock & "Roll"')
		self.make_product('<img src=x onerror="alert(1)">', brand=brand)

		html = render(
			PRODUCTS,
			context={
				"carousel_title": "<script>alert(2)</script>",
				"view_more_link": '/shop"><script>alert(3)</script>',
				"view_more_text": "<b>more</b>",
				"carousel_brand": brand,
			},
		)

		page = soup(html)
		self.assertIsNone(page.select_one(".carousel-clip-container img[onerror]"))
		self.assertEqual(len(page.select("script")), 2)
		self.assertIsNone(page.select_one("b"))
		self.assertEqual(texts(html, ".wsp-card__title"), ['<img src=x onerror="alert(1)">'])
		self.assertEqual(texts(html, ".wsp-card__brand"), [brand])
		self.assertEqual(texts(html, ".carousel-title"), ["<script>alert(2)</script>"])
		self.assertEqual(page.select_one(".btn-view-more")["href"], '/shop"><script>alert(3)</script>')

	def test_a_script_link_is_never_written(self):
		self.make_product("Alone")

		for link in ("javascript:alert(1)", " JaVa\tScRiPt:alert(1)", "data:text/html,x", "vbscript:x"):
			html = render(PRODUCTS, context={"carousel_title": "New", "view_more_link": link})
			self.assertIsNone(soup(html).select_one(".btn-view-more"), link)

	def test_the_view_more_button_goes_with_the_title(self):
		self.make_product("Alone")

		with_title = render(PRODUCTS, carousel_title="New", view_more_link="/all")
		without_title = render(PRODUCTS, view_more_link="/all")

		button = soup(with_title).select_one(".btn-view-more")
		self.assertEqual(button["href"], "/all")
		self.assertIn(frappe._("View More"), button.get_text())
		self.assertIsNone(soup(without_title).select_one(".carousel-header"))

	def test_an_empty_row_says_so(self):
		self.make_product("Full price", price=10)
		nothing = self.make_brand("Empty")

		self.assertIn(frappe._("No products available"), render(PRODUCTS, carousel_brand=nothing))
		self.assertIn(
			frappe._("No products on sale at the moment"),
			render(PRODUCTS, carousel_brand=self.brand, show_discounted_only=True),
		)

	def test_a_closed_shop_draws_nothing_for_a_visitor(self):
		self.make_product("Alone")
		frappe.db.set_single_value("Commera Settings", "storefront_published", 0)
		self.forget_settings()

		self.assertEqual(self.titles(), ["Alone"])
		frappe.set_user("Guest")
		self.assertEqual(render(PRODUCTS, carousel_title="New", carousel_brand=self.brand).strip(), "")

	def test_a_page_with_a_carousel_is_never_cached(self):
		# The website cache is shared by all visitors: it would keep old prices, or a closed shop's products.
		self.make_product("Alone")
		self.addCleanup(setattr, frappe.local, "no_cache", getattr(frappe.local, "no_cache", 0))

		for path in (PRODUCTS, BRANDS):
			frappe.local.no_cache = 0
			render(path)
			self.assertTrue(frappe.local.no_cache, path)

	def test_styles_and_script_come_once_per_request(self):
		self.make_product("Alone")
		forget_printed_assets()

		html = frappe.render_template(f'{{% include "{PRODUCTS}" %}}{{% include "{PRODUCTS}" %}}', {})

		page = soup(html)
		self.assertEqual(len(page.select("style")), 1)
		self.assertEqual(html.count("window.commeraCarousel ||"), 1)
		sections = page.select("section.product-carousel")
		self.assertEqual(len(sections), 2)
		self.assertNotEqual(sections[0]["id"], sections[1]["id"])

	def test_a_sleeping_site_draws_nothing_and_does_not_fail(self):
		jinja = get_jenv()
		hidden = {name: value for name, value in jinja.globals.items() if not name.startswith("commera_")}
		saved = dict(jinja.globals)
		try:
			jinja.globals.clear()
			jinja.globals.update(hidden)
			self.assertEqual(render(PRODUCTS).strip(), "")
			self.assertEqual(render(BRANDS).strip(), "")
		finally:
			jinja.globals.update(saved)


class TestBrandCarousel(CarouselCase):
	def names(self, **params):
		"""The brands of this test that the carousel draws, in its order."""
		return [n for n in texts(render(BRANDS, **params), ".brand-title") if n.endswith(self.suffix)]

	def test_only_brands_with_a_published_product_by_name(self):
		zenith = self.make_brand("Zenith")
		draft = self.make_brand("Draft")
		self.make_brand("Unused")
		self.make_product("One")
		self.make_product("Two", brand=zenith)
		self.make_product("Three", brand=draft, published=False)

		self.assertEqual(self.names(), [self.brand, zenith])
		links = [a.get("href") for a in soup(render(BRANDS)).select("a")]
		self.assertIn(url(f"/products?brands={quote(self.brand, safe='')}"), links)

	def test_by_number_of_products_with_the_number(self):
		zenith = self.make_brand("Zenith")
		self.make_product("One")
		self.make_product("Two", brand=zenith)
		self.make_product("Three", brand=zenith)

		self.assertEqual(self.names(carousel_sort_by="product_count"), [zenith, self.brand])
		counts = texts(
			render(BRANDS, carousel_sort_by="product_count", show_product_count=True),
			".brand-product-count",
		)
		self.assertIn(f"2 {frappe._('products')}", counts)
		self.assertIn(f"1 {frappe._('product')}", counts)
		self.assertEqual(texts(render(BRANDS), ".brand-product-count"), [])

	def test_the_logo_and_the_brands_without_one(self):
		logo = self.make_brand("Logo", image="/files/logo.svg")
		hidden = self.make_brand("Private", image="/private/files/logo.svg")
		for brand in (self.brand, logo, hidden):
			self.make_product(f"Of {brand}", brand=brand)

		# A private file is a broken picture for a visitor: the brand is never drawn.
		self.assertEqual(self.names(), [self.brand, logo])
		self.assertEqual(self.names(hide_without_image=True), [logo])
		page = soup(render(BRANDS))
		self.assertIsNotNone(page.select_one('img.card-img[src="/files/logo.svg"]'))
		self.assertIn(self.brand[:2].upper(), texts(render(BRANDS), ".card-img-top.no-image"))

	def test_the_limit_of_brands(self):
		zenith = self.make_brand("Zenith")
		self.make_product("One")
		self.make_product("Two", brand=zenith)

		self.assertEqual(len(soup(render(BRANDS, carousel_limit=1)).select(".item-card")), 1)
		# 0 is not "all": the webshop drew none either.
		self.assertEqual(render(BRANDS, carousel_limit=0).strip(), "")

	def test_brand_texts_are_escaped_and_the_description_is_short(self):
		brand = self.make_brand('Rock & "Roll"')
		frappe.db.set_value("Brand", brand, "description", "<p>" + "A" * 60 + "</p>")
		self.make_product("One", brand=brand)

		html = render(BRANDS, context={"carousel_title": "<script>alert(1)</script>"})

		page = soup(html)
		self.assertEqual(len(page.select("script")), 2)
		self.assertIn(brand, texts(html, ".brand-title"))
		self.assertIn("A" * 50 + "...", texts(html, ".brand-description"))
		self.assertEqual(texts(html, ".carousel-title"), ["<script>alert(1)</script>"])

	def test_no_brand_or_a_closed_shop_draws_nothing(self):
		self.assertEqual(self.names(), [])
		self.make_product("One")
		frappe.db.set_single_value("Commera Settings", "storefront_published", 0)
		self.forget_settings()
		frappe.set_user("Guest")

		self.assertEqual(render(BRANDS, carousel_title="Our brands").strip(), "")


class TestBuilderDeclaration(CarouselCase):
	def components(self):
		return {entry["path"]: entry for entry in frappe.get_hooks("website_components", app_name="commera")}

	def test_both_components_are_declared_with_the_webshop_parameters(self):
		components = self.components()

		self.assertEqual(set(components), {PRODUCTS, BRANDS})
		for path, expected in ((PRODUCTS, PRODUCT_PARAMS), (BRANDS, BRAND_PARAMS)):
			entry = components[path]
			self.assertEqual({p["name"]: p["default"] for p in entry["params"]}, expected)
			self.assertEqual((entry["app"], entry["needs_shop"]), ("commera", True))
			get_jenv().get_template(path)

	def test_the_declaration_is_the_builder_s_word_for_word(self):
		try:
			from builder.site_ai.components import BRIDGE
		except ImportError:
			self.skipTest("Builder is not installed")
		bridge = {component.file: component for component in BRIDGE}
		components = self.components()
		self.assertEqual(set(components), {PRODUCTS, BRANDS})

		for path, entry in components.items():
			theirs = bridge[path.rsplit("/", 1)[-1]]
			# The one thing Commera adds: its categories listed in the "Only this category" box
			ours = [{k: v for k, v in param.items() if k != "choices_from"} for param in entry["params"]]
			self.assertEqual(ours, list(theirs.params))
			for key in ("label", "shows", "note", "help", "category"):
				self.assertEqual(entry.get(key, ""), getattr(theirs, key), key)
			self.assertEqual(tuple(entry["pages"]), theirs.pages)

	def test_each_component_names_the_webshop_include_it_takes_over(self):
		for path, entry in self.components().items():
			self.assertEqual(entry["replaces"], path.replace("commera/", "webshop/", 1))
			self.assertEqual(entry["replaces_when"], "commera.builder_blocks.takes_over_webshop_blocks")

	def test_the_webshop_blocks_are_drawn_here_with_the_webshop_or_without_it(self):
		check = frappe.get_attr(self.components()[PRODUCTS]["replaces_when"])
		without = [app for app in frappe.get_installed_apps() if app != "webshop"]
		for apps in ([*without, "webshop"], without):
			with self.subTest(apps=apps), patch("frappe.get_installed_apps", return_value=apps):
				self.assertTrue(check())

	def test_a_site_that_has_not_switched_commera_on_declares_none_of_the_blocks(self):
		with site_config(0):
			asleep = {entry["path"] for entry in load_hooks().get("website_components", [])}
		with site_config(1):
			awake = {entry["path"] for entry in load_hooks().get("website_components", [])}

		self.assertFalse({PRODUCTS, BRANDS} & asleep)
		self.assertTrue({PRODUCTS, BRANDS} <= awake)

	def test_the_category_is_picked_from_the_categories_of_the_shop(self):
		group = frappe.new_doc("Item Group")
		group.item_group_name = f"Boots {self.suffix}"
		group.parent_item_group = self.get_root_group()
		group.custom_displayname = group.item_group_name
		group.insert()
		self.make_product("Boot", item_group=group.name)
		listed = self.make_collection([self.make_product("Filed")])
		off = frappe.new_doc("Commera Collection")
		off.title = f"Retired {self.suffix}"
		off.enabled = 0
		off.insert()

		param = next(p for p in self.components()[PRODUCTS]["params"] if p["name"] == "carousel_item_group")
		values = [choice["value"] for choice in frappe.get_attr(param["choices_from"])()]

		self.assertIn(listed, values)
		self.assertIn(group.name, values)
		self.assertNotIn(off.title, values)
		self.assertEqual(len(values), len(set(values)))

	def category_values(self):
		param = next(p for p in self.components()[PRODUCTS]["params"] if p["name"] == "carousel_item_group")
		return [choice["value"] for choice in frappe.get_attr(param["choices_from"])()]

	def test_the_box_starts_with_the_choice_that_draws_every_category(self):
		self.make_product("Anything")

		first = frappe.get_attr("commera.builder_blocks.get_category_choices")()[0]

		self.assertEqual(first["value"], "")
		self.assertTrue(first["label"])

	def test_the_first_migrate_of_a_shop_switched_on_reads_them_before_our_fields_are_laid(self):
		"""Builder asks for the choices in its own after_migrate, which runs before the one that lays our fields."""
		shown = self.make_collection([self.make_product("Seen")])
		doctypes = set(frappe.get_all("Custom Field", {"module": MODULE}, pluck="dt"))
		self.assertIn("Commera Settings", doctypes)

		def read_them_again():
			for doctype in doctypes:
				frappe.clear_cache(doctype=doctype)
				# A later test that names the apps of a site without ERPNext could not load it any more.
				if frappe.db.exists("DocType", doctype):
					get_controller(doctype)

		frappe.db.savepoint("our_fields")
		try:
			frappe.db.delete("Custom Field", {"module": MODULE})
			read_them_again()
			self.assertIn(shown, self.category_values())
		finally:
			frappe.db.rollback(save_point="our_fields")
			read_them_again()

	def test_a_category_that_would_draw_nothing_is_not_offered(self):
		empty = frappe.new_doc("Commera Collection")
		empty.title = f"Empty {self.suffix}"
		empty.insert()
		hidden = self.make_product("Hidden", published=False)
		only_hidden = self.make_collection([hidden], "Hidden only")
		group = frappe.new_doc("Item Group")
		group.item_group_name = f"Unpublished {self.suffix}"
		group.parent_item_group = self.get_root_group()
		group.insert()
		self.make_product("Unseen", item_group=group.name, published=False)
		shown = self.make_collection([self.make_product("Seen")])

		values = self.category_values()

		self.assertIn(shown, values)
		for name in (empty.title, only_hidden, group.name):
			self.assertNotIn(name, values)

	def test_a_category_the_list_does_not_hold_is_still_drawn_as_a_stored_page_wrote_it(self):
		filed = self.make_product("Filed")
		collection = self.make_collection([filed])
		frappe.db.set_value("Commera Collection", collection, "enabled", 1)

		self.assertEqual(self.titles(carousel_item_group=collection), ["Filed"])

	def test_the_product_check_asks_for_pictures_among_the_newest_products(self):
		check = frappe.get_attr(self.components()[PRODUCTS]["data_check"])
		for number in range(3):
			self.make_product(f"Pictured {number}")
		self.assertTrue(check(None))

		for number in range(6):
			self.make_product(f"Bare {number}", image=False)
		self.assertFalse(check(None))

	def test_a_row_is_judged_on_the_products_it_draws(self):
		check = frappe.get_attr(self.components()[PRODUCTS]["data_check"])
		boots = self.make_collection([self.make_product(f"Boots {number}") for number in range(2)], "Boots")
		hats = self.make_collection([self.make_product("Hat", image=False)], "Hats")
		for number in range(8):
			self.make_product(f"Bare {number}", image=False)

		self.assertFalse(check(None))
		self.assertTrue(check(None, carousel_title="Our boots", carousel_item_group=boots))
		self.assertFalse(check(None, carousel_item_group=hats))
		self.assertFalse(check(None, carousel_limit=4))
		self.assertTrue(check(None, carousel_brand=self.brand, hide_without_image=True))

	def test_the_brand_check_asks_for_a_logo(self):
		check = frappe.get_attr(self.components()[BRANDS]["data_check"])
		self.make_product("No logo")
		self.assertFalse(check(None))

		logo = self.make_brand("Logo", image="/files/logo.svg")
		self.make_product("With logo", brand=logo)
		self.assertTrue(check(None))

		frappe.db.set_single_value("Commera Settings", "storefront_published", 0)
		self.forget_settings()
		frappe.set_user("Guest")
		self.assertFalse(check(None))
