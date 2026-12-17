# //// Neoffice — added file (no upstream equivalent)
"""Where the shop list shows its filters: pills on top (as it always did), a side column with the pills, a side
column alone, or a drawer. One filter form and one engine answer all four: only where the boxes sit changes."""

import re

import frappe
from frappe.website.serve import get_response_content
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from commera.builder_themes.page_data import get_data_for
from commera.builder_themes.pages import PRODUCT_LISTING, get_theme_pages
from commera.builder_themes.recipes import get_recipes
from commera.builder_themes.renderer import BuilderThemePageRenderer
from commera.builder_themes.theme import create_builder_theme
from commera.localization.routing import localize_request
from commera.storefront_cache import bump_epochs
from commera.tests.test_product_details import ProductDetailPriceTestCase
from commera.tests.test_tag_facet import DOMAINS, PRODUCT, TagCase
from commera.tests.webshop_catalog_support import IsolatedOnboarding
from commera.webshop_catalog import filter_layout
from commera.webshop_catalog.fields import install_fields

FIELD = filter_layout.FIELD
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
		self.assertEqual(
			list(filters),
			[group["label"] for group in filter_layout.get_facet_groups(self.get_facets())],
		)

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
