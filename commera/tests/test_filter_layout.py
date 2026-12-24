# //// Neoffice — added file (no upstream equivalent)
"""Where the shop list shows its filters: pills on top (as it always did), a side column with the pills, a side
column alone, or a drawer. One filter form and one engine answer all four: only where the boxes sit changes."""

import re
from unittest.mock import patch

import frappe
from bs4 import BeautifulSoup
from frappe.website.serve import get_response_content
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from commera import neo_option_filters, sdk
from commera.builder_themes.page_data import get_data_for
from commera.builder_themes.pages import PRODUCT_LISTING, get_theme_pages
from commera.builder_themes.recipes import get_recipes
from commera.builder_themes.renderer import BuilderThemePageRenderer
from commera.builder_themes.theme import create_builder_theme
from commera.localization.routing import localize_request
from commera.shop_themes.render import render_themed_template
from commera.storefront_cache import bump_epochs
from commera.tests.test_product_details import ProductDetailPriceTestCase
from commera.tests.test_tag_facet import DOMAINS, PRODUCT, TagCase
from commera.tests.webshop_catalog_support import IsolatedOnboarding
from commera.webshop_catalog import category_pages as webshop_category_pages
from commera.webshop_catalog import filter_layout
from commera.webshop_catalog.fields import install_fields

FIELD = filter_layout.FIELD
# What keeps the side column in view on a wide screen: under the sticky header, and as tall as what is left of it.
STICKY_COLUMN = (
	"lg:sticky",
	"lg:top-[calc(var(--header-height)+1.5rem)]",
	"lg:max-h-[calc(100vh-var(--header-height)-3rem)]",
	"lg:overflow-y-auto",
)
OPTION_OF = {layout: option for option, layout in filter_layout.LAYOUT_OPTIONS.items()}


def set_layout(layout):
	"""The merchant's pick, by the layout's name; a value that is no layout stays as it was written."""
	frappe.db.set_single_value("Commera Settings", FIELD, OPTION_OF.get(layout, layout))
	frappe.clear_document_cache("Commera Settings", "Commera Settings")
	bump_epochs(*DOMAINS, "prices", "shop", immediate=True)


class TestFiltersLayoutSetting(IsolatedOnboarding):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		install_fields("listing")
		frappe.db.commit()

	def test_a_shop_that_never_chose_keeps_the_pills_on_top(self):
		set_layout("")

		self.assertEqual(filter_layout.get_filters_layout(), "top")

	def test_each_layout_the_merchant_can_pick_is_read_back(self):
		for layout in ("top", "side_and_top", "side", "drawer"):
			set_layout(layout)

			self.assertEqual(filter_layout.get_filters_layout(), layout)

	def test_a_value_that_is_no_layout_falls_back_to_the_pills_on_top(self):
		set_layout("sideways")

		self.assertEqual(filter_layout.get_filters_layout(), "top")

	def test_what_each_layout_shows(self):
		self.assertEqual(
			filter_layout.get_layout_flags("top"),
			{"top": True, "side": False, "phone_drawer": False, "drawer": False},
		)
		self.assertEqual(
			filter_layout.get_layout_flags("side_and_top"),
			{"top": True, "side": True, "phone_drawer": False, "drawer": False},
		)
		self.assertEqual(
			filter_layout.get_layout_flags("side"),
			{"top": False, "side": True, "phone_drawer": True, "drawer": False},
		)
		self.assertEqual(
			filter_layout.get_layout_flags("drawer"),
			{"top": False, "side": False, "phone_drawer": False, "drawer": True},
		)

	def test_an_unknown_layout_shows_what_the_default_shows(self):
		self.assertEqual(filter_layout.get_layout_flags("sideways"), filter_layout.get_layout_flags("top"))


class TestFiltersLayoutPage(TagCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		install_fields("listing")
		frappe.db.commit()

	def setUp(self):
		super().setUp()
		self.tag(self.summer, PRODUCT, self.variant.name)
		self.tag(self.sale, PRODUCT, self.second.name)
		self.tag(self.sale, PRODUCT, self.variant.name)
		self.addCleanup(set_layout, "")

	def shop_page(self, layout="top", user="Guest", **query):
		set_layout(layout)
		for name in ("form_dict", "request", "lang"):
			self.addCleanup(setattr, frappe.local, name, getattr(frappe.local, name, None))
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.local.request = Request(EnvironBuilder(path="/products", query_string=query).get_environ())
		frappe.local.request_cache.clear()
		frappe.set_user(user)
		localize_request()
		frappe.local.form_dict = frappe._dict(query)
		return get_response_content(frappe.local.request.path)

	def get_aside(self, html):
		found = re.search(r"<aside[^>]*data-filters-aside.*?</aside>", html, re.S)
		return found.group(0) if found else None

	def get_pills_form(self, html):
		return re.search(r'<form id="listing-filters".*?</form>', html, re.S).group(0)

	def get_tag_counts(self, region):
		return dict(
			re.findall(r'name="tags" value="([^"]*)".*?<span class="tabular[^"]*">(\d+)</span>', region, re.S)
		)

	def test_the_pills_on_top_are_the_default_and_come_with_no_column(self):
		html = self.shop_page("top")

		self.assertIn('data-filter="tags"', html)
		self.assertIsNone(self.get_aside(html))
		self.assertNotIn("data-filters-open", html)

	def test_a_side_column_alone_has_no_pills(self):
		html = self.shop_page("side")

		aside = self.get_aside(html)
		self.assertIsNotNone(aside)
		self.assertIn(f"<bdi>{self.summer}</bdi>", aside)
		self.assertNotIn('data-filter="tags"', html)
		self.assertIn("data-filters-open", html)

	def test_a_side_column_with_the_pills_has_both(self):
		html = self.shop_page("side_and_top")

		self.assertIsNotNone(self.get_aside(html))
		self.assertIn('data-filter="tags"', html)
		self.assertNotIn("data-filters-open", html)

	def test_a_drawer_has_the_column_behind_a_button_and_no_pills(self):
		html = self.shop_page("drawer")

		self.assertIsNotNone(self.get_aside(html))
		self.assertIn("data-filters-open", html)
		self.assertNotIn('data-filter="tags"', html)

	def test_the_column_offers_the_facets_and_counts_the_pills_offer(self):
		top = self.get_tag_counts(self.get_pills_form(self.shop_page("top")))
		html = self.shop_page("side_and_top")

		self.assertEqual(top, {self.summer: "1", self.sale: "2"})
		self.assertEqual(self.get_tag_counts(self.get_aside(html)), top)
		self.assertEqual(self.get_tag_counts(self.get_pills_form(html)), top)

	def test_the_column_has_the_other_filters_of_the_pills_too(self):
		aside = self.get_aside(self.shop_page("side"))

		self.assertIn('name="in_stock"', aside)
		self.assertIn('name="min"', aside)
		self.assertIn('name="max"', aside)
		self.assertIn('name="has_discount"', aside)

	def test_every_box_of_the_column_belongs_to_the_one_filter_form(self):
		aside = self.get_aside(self.shop_page("side"))

		boxes = re.findall(r"<input\b[^>]*>", aside)
		self.assertTrue(boxes)
		for box in boxes:
			self.assertIn('form="listing-filters"', box)
		self.assertEqual(self.shop_page("side").count('id="listing-filters"'), 1)

	def test_a_chosen_tag_narrows_the_list_in_every_layout_and_is_ticked_in_the_column(self):
		for layout in ("top", "side_and_top", "side", "drawer"):
			html = self.shop_page(layout, tags=self.summer)

			self.assertIn("1 product", html, layout)
			self.assertNotIn("2 products", html, layout)
			if layout != "top":
				self.assertIn(f'value="{self.summer}" checked', self.get_aside(html), layout)

	def test_no_filter_lists_every_product_in_every_layout(self):
		for layout in ("top", "side_and_top", "side", "drawer"):
			self.assertIn("2 products", self.shop_page(layout), layout)

	def test_the_address_of_a_filtered_list_does_not_depend_on_the_layout(self):
		chips = {
			layout: re.findall(
				r'<a href="([^"]*)"[^>]*aria-label="Remove', self.shop_page(layout, tags=self.summer)
			)
			for layout in ("top", "side_and_top", "side", "drawer")
		}

		self.assertEqual(len(chips["top"]), 1)
		self.assertEqual(len({tuple(value) for value in chips.values()}), 1)

	def test_a_portal_account_and_a_staff_account_get_the_column_a_visitor_gets(self):
		email = f"layout-{self.suffix}@example.com".lower()
		frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": "Layout",
				"user_type": "Website User",
				"send_welcome_email": 0,
			}
		).insert(ignore_permissions=True)
		visitor = self.get_tag_counts(self.get_aside(self.shop_page("side")))

		for user in (email, "Administrator"):
			aside = self.get_aside(self.shop_page("side", user=user))

			self.assertIsNotNone(aside, user)
			self.assertEqual(self.get_tag_counts(aside), visitor, user)

	def test_the_price_fields_of_the_column_line_up_with_its_titles(self):
		html = self.shop_page("side_and_top")

		price = BeautifulSoup(html, "html.parser").select_one('[data-side-filter="price"]')

		self.assertIsNotNone(price)
		title = price.select_one("h2")
		field = price.select_one('input[name="min"]')
		self.assertIn("px-2.5", title["class"])
		self.assertIn("px-2.5", [cls for parent in field.parents for cls in parent.get("class", [])])

	def test_a_list_with_no_product_says_so_beside_the_column(self):
		for layout in ("side_and_top", "side"):
			for query in ({"tags": "no-such-tag"}, {"search": "zzzz", "tags": "no-such-tag"}):
				with self.subTest(layout=layout, **query):
					html = self.shop_page(layout, **query)

					box = BeautifulSoup(html, "html.parser").select_one("[data-filters-layout]")

					self.assertIsNotNone(box)
					self.assertRegex(box.get_text(" "), r"No products match these filters|No results")
					self.assertNotIn("product-card", html)

	def test_the_column_stays_in_view_under_the_header_and_scrolls_on_its_own(self):
		for layout in ("side_and_top", "side"):
			with self.subTest(layout=layout):
				aside = BeautifulSoup(self.shop_page(layout), "html.parser").select_one(
					"[data-filters-aside]"
				)

				for name in STICKY_COLUMN:
					self.assertIn(name, aside["class"])

	def test_the_drawer_is_fixed_to_the_screen_and_does_not_stick(self):
		aside = BeautifulSoup(self.shop_page("drawer"), "html.parser").select_one("[data-filters-aside]")

		self.assertNotIn("lg:sticky", aside["class"])
		self.assertIn("fixed", aside["class"])

	def test_the_stylesheet_has_every_class_of_the_column(self):
		path = frappe.get_app_path("commera", "public", "themes", "commera_standard", "tailwind.output.css")
		with open(path, encoding="utf-8") as stylesheet:
			css = stylesheet.read()

		for name in STICKY_COLUMN:
			with self.subTest(name=name):
				self.assertIn("." + re.sub(r"([:\[\]()+.])", r"\\\1", name), css)


class TestBuilderListingLayout(TagCase):
	"""The Builder list reads the same setting and offers the same facets as the theme's own list."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		install_fields("listing")
		frappe.db.commit()

	def setUp(self):
		super().setUp()
		self.tag(self.summer, PRODUCT, self.variant.name)
		self.tag(self.sale, PRODUCT, self.second.name)
		self.tag(self.sale, PRODUCT, self.variant.name)
		self.addCleanup(set_layout, "")

	def get_filters(self, **form):
		data = get_data_for(PRODUCT_LISTING, form)
		return {
			group["name"]: {value["label"]: value["count"] for value in group["values"]}
			for group in data["filters"]
		}

	def test_the_page_data_says_what_the_layout_draws(self):
		for layout, flags in (
			("top", (True, False, False, False)),
			("side_and_top", (True, True, False, False)),
			("side", (False, True, True, False)),
			("drawer", (False, False, False, True)),
		):
			set_layout(layout)

			data = get_data_for(PRODUCT_LISTING, {})["layout"]

			self.assertEqual((data["top"], data["side"], data["phone_drawer"], data["drawer"]), flags, layout)

	def test_the_filters_are_the_facets_of_the_theme_list_in_its_order(self):
		filters = self.get_filters()

		self.assertEqual(filters["Product tags"], {self.summer: 1, self.sale: 2})
		self.assertIn(self.attribute, filters)
		items = neo_option_filters.get_theme_items(self.get_facets())
		self.assertEqual(list(filters), [item["group"]["label"] for item in items if "group" in item])

	def get_facets(self):
		from commera.sdk import catalog

		return catalog.list_products(page_size=1)["facets"]

	def test_a_chosen_tag_narrows_the_builder_list_and_is_an_applied_filter(self):
		data = get_data_for(PRODUCT_LISTING, {"tags": self.summer})

		self.assertEqual(data["total"], 1)
		self.assertEqual([chip["label"] for chip in data["active_filters"]], [self.summer])
		self.assertNotIn("tags=", data["active_filters"][0]["url"])
		self.assertNotIn("tags=", data["clear_filters_url"])


class TestBuilderListingPage(ProductDetailPriceTestCase):
	"""The listing block, as a shopper gets it in each layout."""

	THEME = "Layout Recipe Theme"

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		install_fields("listing")
		frappe.db.commit()

	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.clear_cache)
		self.addCleanup(frappe.form_dict.clear)
		self.addCleanup(set_layout, "")
		self.make_priced_variant("LAYOUT", default_rate=100, sale_rate=80)
		create_builder_theme(self.THEME)
		page = frappe.get_doc("Builder Page", get_theme_pages(self.THEME)[PRODUCT_LISTING])
		sections = [recipe.get_block() for recipe in get_recipes(PRODUCT_LISTING) if recipe.is_section]
		page.blocks = frappe.as_json([{"element": "div", "blockId": "root", "children": sections}])
		page.published = 1
		page.save()
		settings = frappe.get_doc("Shop Theme Settings")
		settings.active_theme = self.THEME
		settings.save()

	def render(self, layout):
		set_layout(layout)
		renderer = BuilderThemePageRenderer("en/products")
		self.assertTrue(renderer.can_render())
		return renderer.render().get_data(as_text=True)

	def test_the_pills_on_top_are_the_default_and_come_with_no_column(self):
		html = self.render("top")

		self.assertNotIn("<aside", html)
		self.assertNotIn(">Filters</summary>", html)
		self.assertIn("<summary", html)

	def test_a_side_column_with_the_pills_has_both(self):
		html = self.render("side_and_top")

		self.assertIn("<aside", html)
		self.assertIn("<summary", html)
		self.assertNotIn(">Filters</summary>", html)

	def test_a_side_column_alone_folds_into_a_drawer_on_a_phone(self):
		html = self.render("side")

		self.assertIn("<aside", html)
		self.assertIn(">Filters</summary>", html)

	def test_a_drawer_has_no_column(self):
		html = self.render("drawer")

		self.assertNotIn("<aside", html)
		self.assertIn(">Filters</summary>", html)


def set_shown_filters(text):
	"""The merchant's list of filters, as typed in Commera Settings."""
	frappe.db.set_single_value("Commera Settings", filter_layout.FILTERS_FIELD, text)
	frappe.clear_document_cache("Commera Settings", "Commera Settings")
	bump_epochs(*DOMAINS, "prices", "shop", immediate=True)


EVERY_FILTER = [
	"category",
	"sizes",
	"colors",
	"brands",
	"tags",
	"min_discount",
	"in_stock",
	"condition",
	"price",
]
# One row of the category tree of a list, as category_pages.get_rows draws it.
CATEGORY_ROWS = [
	{
		"label": "Tops",
		"url": "/products?category=tops",
		"count": 2,
		"depth": 0,
		"selected": False,
		"children": [],
	}
]


class TestShownFilters(IsolatedOnboarding):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		install_fields("listing")
		frappe.db.commit()

	def setUp(self):
		super().setUp()
		self.addCleanup(set_shown_filters, "")

	def test_a_shop_that_never_chose_shows_every_filter_as_it_always_did(self):
		set_shown_filters("")

		self.assertEqual(filter_layout.get_shown_filters(), EVERY_FILTER)

	def test_the_merchant_lists_the_filters_he_wants_in_his_order(self):
		set_shown_filters("price\ntags\nsizes")

		self.assertEqual(filter_layout.get_shown_filters(), ["price", "tags", "sizes"])

	def test_a_word_that_names_no_filter_is_ignored_and_a_filter_is_listed_once(self):
		set_shown_filters("Tags, tags\nnonsense\n  PRICE  \n\n")

		self.assertEqual(filter_layout.get_shown_filters(), ["tags", "price"])

	def test_the_names_a_merchant_would_write_are_understood(self):
		set_shown_filters("Categories\nColours\nIn stock\nSecond-hand\nBrand\nSize")

		self.assertEqual(
			filter_layout.get_shown_filters(),
			["category", "colors", "in_stock", "condition", "brands", "sizes"],
		)

	def test_the_words_of_the_shop_languages_are_understood(self):
		# Written backwards: a word that is not understood would give every filter, in today's order.
		for text in (
			"Prix\nOccasion\nEn stock\nRemise\nÉtiquettes\nMarque\nCouleur\nTaille\nCatégories",
			"Preis\nGebraucht\nAuf Lager\nRabatt\nSchlagwörter\nMarke\nFarbe\nGrösse\nKategorien",
			"Prezzo\nUsato\nDisponibile\nSconto\nEtichette\nMarca\nColore\nTaglia\nCategorie",
		):
			with self.subTest(text=text.split("\n")[0]):
				set_shown_filters(text)

				self.assertEqual(filter_layout.get_shown_filters(), EVERY_FILTER[::-1])

	def test_a_list_with_no_known_filter_shows_every_filter(self):
		set_shown_filters("nonsense\nanother one")

		self.assertEqual(filter_layout.get_shown_filters(), EVERY_FILTER)

	def test_a_list_of_boxes_the_products_do_not_offer_is_left_out(self):
		groups = filter_layout.get_facet_groups({"tags": [{"value": "a", "count": 1}], "sizes": []})
		set_shown_filters("sizes\nprice\ntags")

		items = filter_layout.get_filter_items(groups)

		self.assertEqual([item["key"] for item in items], ["price", "tags"])
		self.assertEqual(items[1]["group"]["options"], [{"value": "a", "count": 1}])

	def test_on_sale_is_a_filter_of_its_own_in_the_words_of_the_shop_languages(self):
		for word in (
			"On sale", "Sale", "Promotion", "En promotion", "Soldes", "Angebot", "Im Angebot", "Promozione", "In offerta",
		):  # fmt: skip
			with self.subTest(word=word):
				set_shown_filters(word)

				self.assertEqual(filter_layout.get_shown_filters(), ["on_sale"])

	def test_a_shop_that_chose_nothing_keeps_the_sale_box_inside_its_price_filter(self):
		set_shown_filters("")

		items = filter_layout.get_filter_items([])

		self.assertNotIn("on_sale", [item["key"] for item in items])
		self.assertTrue(next(item for item in items if item["key"] == "price").get("with_sale"))

	def test_the_price_the_merchant_lists_has_no_sale_box_unless_he_lists_it_too(self):
		set_shown_filters("price")
		self.assertEqual(filter_layout.get_filter_items([]), [{"key": "price"}])

		set_shown_filters("price\non sale")
		self.assertEqual(filter_layout.get_filter_items([]), [{"key": "price"}, {"key": "on_sale"}])


class TestShownFiltersPage(TagCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		install_fields("listing")
		frappe.db.commit()

	def setUp(self):
		super().setUp()
		self.tag(self.summer, PRODUCT, self.variant.name)
		self.tag(self.sale, PRODUCT, self.second.name)
		self.addCleanup(set_shown_filters, "")
		self.addCleanup(set_layout, "")

	shop_page = TestFiltersLayoutPage.shop_page
	get_aside = TestFiltersLayoutPage.get_aside

	def get_pills(self, html):
		form = re.search(r'<form id="listing-filters".*?</form>', html, re.S).group(0)
		return re.findall(r'data-filter="([^"]+)"', form)

	def get_attribute_pill(self):
		"""The one filter by attribute: the products of the test differ by one attribute, neither size nor colour."""
		return f"option.{self.attribute}"

	def test_the_pills_show_the_chosen_filters_in_the_chosen_order(self):
		set_shown_filters("price\ntags")

		pills = self.get_pills(self.shop_page("top"))

		self.assertEqual(pills, ["price", "tags"])

	def test_the_pills_are_those_of_today_when_nothing_is_chosen(self):
		set_shown_filters("")

		# Whether a list shows a category pill is the site's Item Groups, which this test does not own: no tree here.
		with patch.object(webshop_category_pages, "get_rows", return_value=[]):
			pills = self.get_pills(self.shop_page("top"))

		self.assertEqual(pills, [self.get_attribute_pill(), "tags", "price"])

	def test_a_shop_with_a_category_tree_opens_its_pills_with_the_categories(self):
		set_shown_filters("")

		with patch.object(webshop_category_pages, "get_rows", return_value=CATEGORY_ROWS):
			pills = self.get_pills(self.shop_page("top"))

		self.assertEqual(pills, ["category", self.get_attribute_pill(), "tags", "price"])

	def test_an_attribute_the_merchant_lists_by_its_name_goes_where_he_wrote_it(self):
		set_shown_filters(f"price\n{self.attribute}\ntags")

		pills = self.get_pills(self.shop_page("top"))

		self.assertEqual(pills, ["price", self.get_attribute_pill(), "tags"])

	def test_an_attribute_the_merchant_left_out_is_not_drawn_and_stays_in_the_form(self):
		set_shown_filters("sizes\ntags")
		value = self.variant.attribute_value

		html = self.shop_page("top", **{self.get_attribute_pill(): value})

		self.assertEqual(self.get_pills(html), ["tags"])
		self.assertRegex(html, r"\b1 products?\b")
		self.assertIn(f'<input type="hidden" name="{self.get_attribute_pill()}" value="{value}">', html)

	def test_a_value_that_would_find_nothing_is_greyed_out_not_removed(self):
		set_shown_filters("")

		html = self.shop_page("side_and_top", tags=self.summer)

		boxes = BeautifulSoup(html, "html.parser").select(f'input[name="{self.get_attribute_pill()}"]')
		off = {box["value"]: box.has_attr("disabled") for box in boxes}
		self.assertEqual(off, {self.variant.attribute_value: False, self.second.attribute_value: True})

	def test_the_side_column_follows_the_same_choice(self):
		set_shown_filters("tags\nin_stock")

		aside = self.get_aside(self.shop_page("side_and_top"))

		self.assertEqual(re.findall(r'data-side-filter="([a-z_]+)"', aside), ["tags", "in_stock"])
		self.assertNotIn('name="min"', aside)

	def test_a_filter_the_merchant_left_out_is_still_applied_from_the_address(self):
		set_shown_filters("price")

		html = self.shop_page("top", tags=self.summer)

		self.assertEqual(self.get_pills(html), ["price"])
		self.assertIn(self.summer, html)
		self.assertRegex(html, r"\b1 products?\b")

	def get_sale_boxes(self, html):
		return BeautifulSoup(html, "html.parser").select('input[name="has_discount"]')

	def test_the_sale_box_stays_inside_the_price_filter_when_nothing_is_chosen(self):
		set_shown_filters("")

		soup = BeautifulSoup(self.shop_page("side_and_top"), "html.parser")

		self.assertTrue(soup.select_one('[data-side-filter="price"] input[name="has_discount"]'))
		self.assertTrue(
			soup.select_one('#listing-filters [data-filter="price"] ~ div input[name="has_discount"]')
		)
		self.assertIsNone(soup.select_one('[data-side-filter="on_sale"]'))

	def test_the_price_alone_has_no_sale_box(self):
		set_shown_filters("price")

		for layout in ("top", "side_and_top"):
			with self.subTest(layout=layout):
				html = self.shop_page(layout)

				self.assertIn('name="min"', html)
				self.assertEqual(self.get_sale_boxes(html), [])

	def test_the_sale_alone_has_its_box_and_no_price_fields(self):
		set_shown_filters("On sale")

		for layout in ("top", "side"):
			with self.subTest(layout=layout):
				html = self.shop_page(layout)

				self.assertEqual(len(self.get_sale_boxes(html)), 1)
				self.assertNotIn('name="min"', html)
				self.assertNotIn('data-filter="price"', html)

	def test_the_sale_box_is_in_the_column_where_the_merchant_put_it(self):
		set_shown_filters("On sale\ntags\nprice")

		aside = self.get_aside(self.shop_page("side_and_top"))

		self.assertEqual(re.findall(r'data-side-filter="([a-z_]+)"', aside), ["on_sale", "tags", "price"])

	def test_a_sale_asked_in_the_address_is_ticked_in_its_box(self):
		set_shown_filters("On sale")

		boxes = self.get_sale_boxes(self.shop_page("side", has_discount="1"))

		self.assertTrue(all(box.has_attr("checked") for box in boxes))
		self.assertTrue(boxes)


class TestBuilderShownFilters(TagCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		install_fields("listing")
		frappe.db.commit()

	def setUp(self):
		super().setUp()
		self.tag(self.summer, PRODUCT, self.variant.name)
		self.addCleanup(set_shown_filters, "")

	def test_the_builder_list_offers_the_chosen_filters_it_has(self):
		set_shown_filters("price\ntags")

		names = [group["name"] for group in get_data_for(PRODUCT_LISTING, {})["filters"]]

		self.assertEqual(names, ["Product tags"])

	def test_the_builder_list_has_no_boxes_when_none_of_its_filters_is_chosen(self):
		set_shown_filters("price")

		self.assertEqual(get_data_for(PRODUCT_LISTING, {})["filters"], [])


COLUMN_SETTINGS = ("main_collection", "main_search")


def read_section(name):
	import json
	from pathlib import Path

	path = (
		Path(filter_layout.__file__).parents[1] / "themes" / "commera_standard" / "sections" / f"{name}.json"
	)
	return {setting["id"]: setting for setting in json.loads(path.read_text())["settings"]}


class TestProductsPerRow(IsolatedOnboarding):
	def test_a_merchant_picks_two_to_five_a_row_on_a_desktop_and_one_or_two_on_a_phone(self):
		for name in COLUMN_SETTINGS:
			with self.subTest(section=name):
				settings = read_section(name)

				self.assertEqual(settings["columns"]["options"], ["2", "3", "4", "5"])
				self.assertEqual(settings["columns_mobile"]["options"], ["1", "2"])
				self.assertEqual(settings["columns_mobile"]["default"], "2")

	def render_grid(self, columns, columns_mobile):
		facets = {"sizes": [], "colors": [], "brands": [], "tags": [], "condition": [], "price": {"max": 0}}
		# A page without a product draws no grid (its empty states only), so the grid needs one product to draw.
		product = frappe._dict(
			handle="a-product", title="A product", image=None, available=True, price=10, compare_at_price=None
		)
		context = {
			"commera": sdk,
			"section": frappe._dict(
				settings=frappe._dict(
					show_filters=1, show_sort=1, columns=columns, columns_mobile=columns_mobile
				)
			),
			"filters_layout": "top",
			"filters_layout_flags": filter_layout.get_layout_flags("top"),
			"filter_items": filter_layout.get_filter_items([]),
			"listing": {"facets": facets, "products": [product], "page": 1},
			"selected": frappe._dict(sizes=[], colors=[], brands=[], tags=[], min=None, max=None),
			"chips": [],
			"swatches": None,
			"theme": frappe._dict(),
			"query": "",
			"last_page": 1,
			"page_url": lambda page: "/products",
		}
		html = render_themed_template("theme://components/product_grid.html", context)
		return re.search(r'<div data-product-grid class="([^"]*)"', html).group(1).split()

	def test_the_grid_has_the_columns_of_the_section(self):
		for columns, expected in (
			("2", ["md:grid-cols-2"]),
			("3", ["md:grid-cols-3"]),
			("4", ["md:grid-cols-3", "xl:grid-cols-4"]),
			("5", ["md:grid-cols-3", "lg:grid-cols-4", "xl:grid-cols-5"]),
		):
			with self.subTest(columns=columns):
				classes = self.render_grid(columns, "2")

				self.assertTrue(set(expected) <= set(classes), classes)
				self.assertNotIn("grid-cols-1", classes)

	def test_the_grid_has_the_columns_of_a_phone(self):
		self.assertIn("grid-cols-1", self.render_grid("4", "1"))
		self.assertIn("grid-cols-2", self.render_grid("4", "2"))

	def test_a_section_saved_before_the_setting_existed_keeps_two_on_a_phone(self):
		classes = self.render_grid("4", None)

		self.assertIn("grid-cols-2", classes)
		self.assertIn("xl:grid-cols-4", classes)


class TestTheSaleBoxFollowsThePrices(IsolatedOnboarding):
	"""A shop that hides its prices from a visitor offers him no price range: it offers no sale box either."""

	def render_filters(self, price, layout="top"):
		facets = {"sizes": [], "colors": [], "brands": [], "tags": [], "condition": [], "price": price}
		context = {
			"commera": sdk,
			"section": frappe._dict(
				settings=frappe._dict(show_filters=1, show_sort=1, columns="4", columns_mobile="2")
			),
			"filters_layout": layout,
			"filters_layout_flags": filter_layout.get_layout_flags(layout),
			"filter_items": filter_layout.get_filter_items([]),
			"listing": {"facets": facets, "products": [], "page": 1},
			"selected": frappe._dict(sizes=[], colors=[], brands=[], tags=[], min=None, max=None),
			"chips": [],
			"swatches": None,
			"theme": frappe._dict(),
			"query": "",
			"last_page": 1,
			"page_url": lambda page: "/products",
		}
		return render_themed_template("theme://components/product_grid.html", context)

	def setUp(self):
		super().setUp()
		self.addCleanup(set_shown_filters, "")

	def test_a_visitor_who_sees_no_price_gets_no_sale_box_alone_or_with_the_price(self):
		for text in ("", "On sale\nPrice", "On sale"):
			for layout in ("top", "side"):
				with self.subTest(text=text, layout=layout):
					set_shown_filters(text)

					html = self.render_filters({"min": 0, "max": 0, "currency": "CHF"}, layout)

					self.assertNotIn('name="has_discount"', html)

	def test_a_visitor_who_sees_the_prices_gets_the_sale_box(self):
		set_shown_filters("On sale")

		html = self.render_filters({"min": 5, "max": 90, "currency": "CHF"}, "top")

		self.assertIn('name="has_discount"', html)
