# //// Neoffice — added file (no upstream equivalent)

# The webshop's picture point, category slideshow, categories page and picture settings, each behind its
# own key: nothing changes with the keys off.

import re
from pathlib import Path
from unittest.mock import patch
from urllib.parse import parse_qs, urlsplit

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from commera import sdk
from commera.sdk import catalog
from commera.sdk.catalog import FACETS_CACHE_PREFIX
from commera.shop_themes import theme_resolver
from commera.shop_themes.render import render_themed_template
from commera.tests.test_webshop_migration import MigrationCase
from commera.tests.webshop_catalog_support import IsolatedOnboarding, keys_on
from commera.utils import get_product_list
from commera.webshop_catalog import listing, migration
from commera.webshop_catalog.fields import install_fields

LISTING_KEYS = ("image_focus", "category_slideshow", "categories_page")


def make_slideshow(suffix, slides):
	slideshow = frappe.new_doc("Website Slideshow")
	slideshow.slideshow_name = f"Listing {suffix} {frappe.generate_hash(length=4)}"
	for slide in slides:
		slideshow.append("slideshow_items", slide)
	return slideshow.insert(ignore_permissions=True).name


SLIDES = [
	{"image": "/files/one.jpg", "heading": 'Summer "sale" <b>bold</b> & more', "url": "/products"},
	{"image": "/files/two.jpg", "heading": "Winter", "url": "javascript:alert(1)"},
]


class ListingPageCase(IsolatedOnboarding):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		install_fields(*LISTING_KEYS)
		frappe.db.commit()

	def setUp(self):
		super().setUp()
		frappe.local.lang = "en"
		frappe.cache.delete_keys(FACETS_CACHE_PREFIX)
		self.addCleanup(frappe.cache.delete_keys, FACETS_CACHE_PREFIX)
		frappe.db.set_value("Style Attribute Variant", self.variant.name, "is_published", 1)
		for item_code in self.size_item_codes:
			self.set_price(item_code, 10)
		self.configurator = frappe.db.get_value(
			"Style Attribute Configurator", {"item_template": self.variant.item_style}
		)

	def make_collection(self, title, products=(), **fields):
		collection = frappe.new_doc("Commera Collection")
		collection.title = f"{title} {self.suffix}"
		collection.enabled = 1
		for product in products:
			collection.append("products", {"product": product})
		collection.update(fields)
		return collection.insert(ignore_permissions=True)

	def get_card(self):
		return catalog.get_product_cards(get_product_list(product_list=[self.variant.name]))[0]


def render_card(card, fit="Crop"):
	template = (
		'{% from "components/macros/product_card.html" import product_card with context %}'
		"{{ product_card(product) }}"
	)
	theme = frappe._dict(card_image_fit=fit, card_image_ratio="Square", show_vendor=1)
	return render_themed_template(template, {"product": card, "theme": theme, "commera": sdk})


class TestImageFocus(ListingPageCase):
	def setUp(self):
		super().setUp()
		self.variant.reload()
		self.variant.append("images", {"image": "/files/listing.jpg"})
		self.variant.save(ignore_permissions=True)
		frappe.db.set_value("Style Attribute Variant", self.variant.name, "custom_image_focus", "Left")

	def test_the_card_keeps_the_point_the_merchant_chose(self):
		with keys_on("image_focus"):
			card = self.get_card()
			html = render_card(card)

		self.assertEqual(card["image_position"], "left center")
		self.assertIn("object-position: left center", html)

	def test_with_the_key_off_the_card_is_the_card_it_was(self):
		card = self.get_card()

		self.assertNotIn("image_position", card)
		self.assertNotIn("object-position:", render_card(card))

	def test_a_page_with_no_point_keeps_the_themes_own_crop(self):
		frappe.db.set_value("Style Attribute Variant", self.variant.name, "custom_image_focus", None)

		with keys_on("image_focus"):
			self.assertNotIn("image_position", self.get_card())


class TestCategorySlideshow(ListingPageCase):
	def setUp(self):
		super().setUp()
		self.collection = self.make_collection(
			"Slides", [self.configurator], custom_slideshow=make_slideshow(self.suffix, SLIDES)
		)

	def test_the_category_page_shows_its_slides(self):
		with keys_on("category_slideshow"):
			slides = catalog.get_collection(self.collection.route_slug)["slides"]
			html = render_themed_template(
				"theme://components/slideshow.html", {"slides": slides, "commera": sdk}
			)

		self.assertEqual([slide["heading"] for slide in slides], ['Summer "sale" bold & more', "Winter"])
		self.assertEqual([slide["url"] for slide in slides], ["/products", None])
		self.assertIn("one.jpg", html)
		self.assertIn("Summer &#34;sale&#34; bold &amp; more", html)
		self.assertNotIn("javascript:", html)

	def test_with_the_key_off_the_collection_is_the_one_it_was(self):
		self.assertNotIn("slides", catalog.get_collection(self.collection.route_slug))


class TestCategoriesPage(ListingPageCase):
	def setUp(self):
		super().setUp()
		self.brand = frappe.get_doc({"doctype": "Brand", "brand": f"Listing Brand {self.suffix}"}).insert()
		frappe.db.set_value("Item", self.variant.item_style, "brand", self.brand.name)
		self.category = self.make_collection("Category", [self.configurator], custom_listing_group="Category")
		self.empty = self.make_collection("Empty", custom_listing_group="Category")
		self.season = self.make_collection("Season", [self.configurator], custom_listing_group="Collection")
		self.hidden = self.make_collection("Hidden", [self.configurator])

	def get_tiles(self):
		with keys_on("categories_page"):
			page = listing.get_categories_page()
		return {group["key"]: {tile["title"]: tile for tile in group["tiles"]} for group in page["groups"]}

	def test_the_page_lists_the_categories_brands_and_collections_that_sell_something(self):
		tiles = self.get_tiles()

		category = tiles["Category"][self.category.title]
		self.assertEqual(category["count"], 1)
		self.assertIn(f"category={self.category.route_slug}", category["url"])
		self.assertNotIn(self.empty.title, tiles["Category"])
		self.assertNotIn(self.hidden.title, tiles["Category"])
		self.assertIn(self.season.title, tiles["Collection"])
		self.assertIn("brands=", tiles["Brand"][self.brand.name]["url"])

	def test_the_address_is_claimed_only_with_the_key(self):
		self.assertIsNone(listing.get_page_template("categories"))
		with keys_on("categories_page"):
			self.assertEqual(listing.get_page_template("categories"), listing.CATEGORIES_TEMPLATE)
			self.assertIsNone(listing.get_page_template("products"))

	def test_the_page_renders_its_tiles_and_slideshow(self):
		frappe.db.set_single_value(
			"Commera Settings", "custom_categories_slideshow", make_slideshow(self.suffix, SLIDES)
		)
		with keys_on("categories_page"):
			page = listing.get_categories_page()
		html = render_themed_template(
			"theme://components/categories_page.html", {"page": page, "commera": sdk}
		)

		self.assertIn(self.category.title, html)
		self.assertIn("one.jpg", html)


class TestCategoriesPageTiles(ListingPageCase):
	def setUp(self):
		super().setUp()
		self.category = self.make_collection(
			"Tables & Chairs", [self.configurator], custom_listing_group="Category"
		)

	def get_tile(self, *keys):
		with keys_on("categories_page", *keys):
			page = listing.get_categories_page()
		tiles = {tile["title"]: tile for group in page["groups"] for tile in group["tiles"]}
		return page, tiles[self.category.title]

	def test_a_tile_opens_its_own_collection_even_with_an_ampersand_in_the_name(self):
		_page, tile = self.get_tile()

		self.assertEqual(
			parse_qs(urlsplit(tile["url"]).query)["category"], [self.category.route_slug], tile["url"]
		)

	def test_a_tile_keeps_the_point_of_the_picture_it_borrows(self):
		self.variant.reload()
		self.variant.append("images", {"image": "/files/listing.jpg"})
		self.variant.save(ignore_permissions=True)
		frappe.db.set_value("Style Attribute Variant", self.variant.name, "custom_image_focus", "Left")
		frappe.cache.delete_keys(FACETS_CACHE_PREFIX)

		page, tile = self.get_tile("image_focus")
		html = render_themed_template(
			"theme://components/categories_page.html", {"page": page, "commera": sdk}
		)

		self.assertEqual(tile["position"], "left center")
		self.assertIn("object-position: left center", html)


class TestThemeAddresses(ListingPageCase):
	def find_page(self):
		theme_dir = frappe.get_app_path("commera", "themes", "commera_standard")
		context = {"theme_name": "Commera Standard", "dirs": [theme_dir]}
		routes = {"routes": [], "dynamic_pages_enabled": True}
		with patch.object(theme_resolver, "get_render_theme_context", return_value=context):
			with patch.object(theme_resolver, "get_compiled_routes", return_value=routes):
				return theme_resolver.find_theme_page("categories")

	def test_with_the_key_off_the_theme_leaves_the_address_to_the_merchant(self):
		self.assertIsNone(self.find_page())

		with keys_on("categories_page"):
			self.assertEqual(self.find_page()[1], listing.CATEGORIES_TEMPLATE)

	def test_a_brand_with_a_comma_in_its_name_is_one_filter(self):
		brand = f"Maker {self.suffix}, Ltd"
		frappe.get_doc({"doctype": "Brand", "brand": brand}).insert()
		theme_dir = frappe.get_app_path("commera", "themes", "commera_standard")
		controller = theme_resolver.load_page_controller([theme_dir], "pages/products/list.html")

		self.assertEqual(controller.get_selected_filters(frappe._dict(brands=brand)).brands, [brand])
		self.assertEqual(
			controller.get_selected_filters(frappe._dict(brands="One,Two")).brands, ["One", "Two"]
		)


class TestSlideLinks(ListingPageCase):
	def test_only_a_page_of_the_site_or_a_web_address_is_linked(self):
		self.assertEqual(listing.as_link("/products"), "/products")
		self.assertEqual(listing.as_link("https://example.test/a"), "https://example.test/a")
		# A browser drops tab, CR and LF from an address: "/<tab>/host" is "//host".
		hidden = ("/\t/example.test", "/\n/example.test", "/\r/example.test")
		for value in (
			"//example.test",
			"/\\example.test",
			"javascript:alert(1)",
			"data:text/html,x",
			"",
			*hidden,
		):
			self.assertIsNone(listing.as_link(value), value)


class TestDrawnClasses(ListingPageCase):
	def test_every_class_of_the_new_blocks_is_in_the_themes_stylesheet(self):
		# The stylesheet is committed already built: a class it does not hold draws nothing.
		app = Path(frappe.get_app_path("commera"))
		css = (app / "public/themes/commera_standard/tailwind.output.css").read_text()
		classes = set()
		for name in ("slideshow.html", "categories_page.html"):
			template = (app / "themes/commera_standard/components" / name).read_text()
			for value in re.findall(r'(?<![:\w-])class="([^"{]*)"', template):
				classes.update(value.split())

		def is_drawn(name):
			selector = "." + re.sub(r"([^-\w])", r"\\\1", name)
			return re.search(re.escape(selector) + r"(?![-\w\\])", css)

		# `group` and `media` only mark an element: Tailwind draws nothing for them.
		self.assertEqual(sorted(name for name in classes - {"group", "media"} if not is_drawn(name)), [])


class TestListingMigration(MigrationCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		install_fields(*LISTING_KEYS)
		cls.created_slideshow_field = not frappe.get_meta("Item Group").has_field("slideshow")
		if cls.created_slideshow_field:
			create_custom_fields(
				{
					"Item Group": [
						{
							"fieldname": "slideshow",
							"fieldtype": "Link",
							"options": "Website Slideshow",
							"label": "Slideshow",
						}
					]
				}
			)
		frappe.db.commit()

	@classmethod
	def tearDownClass(cls):
		if cls.created_slideshow_field:
			frappe.db.rollback()
			frappe.delete_doc("Custom Field", "Item Group-slideshow", force=True)
			frappe.db.commit()
		super().tearDownClass()

	def setUp(self):
		super().setUp()
		self.publish(self.template, *self.variants)
		frappe.db.set_value("Item Group", self.item_group, "show_in_website", 1)

	def get_category_collection(self):
		return frappe.get_doc("Commera Collection", {"title": self.item_group})

	def get_website_item(self, item_code):
		return frappe.db.get_value("Website Item", {"item_code": item_code})

	def set_card_settings(self, fit, ratio):
		for field, value in (("card_image_fit", fit), ("card_image_ratio", ratio)):
			frappe.db.set_single_value("Commera Standard Settings", field, value)

	def get_card_settings(self):
		return tuple(
			frappe.db.get_single_value("Commera Standard Settings", field)
			for field in ("card_image_fit", "card_image_ratio")
		)

	def set_old_picture_settings(self, fit, ratio):
		frappe.db.set_single_value("Webshop Settings", "product_image_fit", fit)
		frappe.db.set_single_value("Webshop Settings", "product_image_aspect_ratio", ratio)

	def test_a_shop_that_showed_the_whole_picture_keeps_showing_it_in_a_square(self):
		self.set_card_settings("Crop", "Portrait")
		self.set_old_picture_settings("Contain", "3/4")

		self.run_migration("settings")
		self.assertEqual(self.get_card_settings(), ("Fit", "Square"))

		with keys_on("migration"):
			migration.rollback(["settings"])
		self.assertEqual(self.get_card_settings(), ("Crop", "Portrait"))

	def test_a_shop_that_cropped_keeps_the_shape_it_cropped_to(self):
		self.set_card_settings("Crop", "Portrait")
		self.set_old_picture_settings("Cover", "4/3")

		self.run_migration("settings")

		self.assertEqual(self.get_card_settings(), ("Crop", "Landscape"))

	def test_a_choice_already_made_in_the_theme_is_kept(self):
		self.set_card_settings("Crop", "Square")
		self.set_old_picture_settings("Cover", "3/4")

		self.run_migration("settings")

		self.assertEqual(self.get_card_settings(), ("Crop", "Square"))

	def test_the_point_of_a_picture_follows_its_page_only_with_its_key(self):
		frappe.db.set_value("Website Item", {"item_code": self.variants[0]}, "image_focus", "Top")

		self.run_migration("products", "pages")
		pages = [page.name for page in self.get_pages(self.template)]
		self.assertFalse(
			frappe.get_all("Style Attribute Variant", {"name": ["in", pages], "custom_image_focus": "Top"})
		)

		self.run_migration("pages", keys=("image_focus",))
		self.assertEqual(
			len(
				frappe.get_all(
					"Style Attribute Variant", {"name": ["in", pages], "custom_image_focus": "Top"}
				)
			),
			1,
		)

	def test_categories_keep_their_slideshow_and_are_listed_on_the_categories_page(self):
		slideshow = make_slideshow(self.suffix, SLIDES)
		frappe.db.set_value("Item Group", self.item_group, "slideshow", slideshow)

		self.run_migration("products", "categories", keys=("category_slideshow", "categories_page"))

		collection = self.get_category_collection()
		self.assertEqual(collection.custom_slideshow, slideshow)
		self.assertEqual(collection.custom_listing_group, "Category")
		self.assertTrue(frappe.db.exists("Commera Menu", {"link_type": "URL", "link_url": "/categories"}))

	def test_the_shops_own_collections_become_commera_collections(self):
		season = frappe.get_doc(
			{"doctype": "Item Collection", "collection_name": f"Fall {self.suffix}"}
		).insert(ignore_permissions=True)
		frappe.db.set_value("Website Item", {"item_code": self.variants[0]}, "neo_collection", season.name)

		self.run_migration("products", "categories", keys=("categories_page",))

		collection = frappe.get_doc("Commera Collection", {"title": season.name})
		self.assertEqual(collection.custom_listing_group, "Collection")
		configurator = frappe.db.get_value("Style Attribute Configurator", {"item_template": self.template})
		self.assertEqual([row.product for row in collection.products], [configurator])

		with keys_on("migration"):
			migration.rollback()
		self.assertFalse(frappe.db.exists("Commera Collection", {"title": season.name}))

	def test_the_slideshow_of_the_old_categories_page_moves_with_it(self):
		slideshow = make_slideshow(self.suffix, SLIDES)
		frappe.db.set_single_value("Commera Settings", "custom_categories_slideshow", None)
		frappe.db.set_single_value("Webshop Settings", "slideshow", slideshow)

		self.run_migration("settings", keys=("categories_page",))

		self.assertEqual(
			frappe.db.get_single_value("Commera Settings", "custom_categories_slideshow"), slideshow
		)
