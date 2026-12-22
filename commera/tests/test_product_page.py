# //// Neoffice — added file (no upstream equivalent)

# The product page: what it says of the chosen size, its pictures and films, and the promises under its price.

import re
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.tests import UnitTestCase

from commera.sdk import catalog
from commera.shop_themes.sections import get_section
from commera.tests.test_webshop_content import CONTENT_PARTS
from commera.tests.test_webshop_storefront_pages import render_section
from commera.tests.webshop_catalog_support import IsolatedOnboarding
from commera.webshop_catalog import product_page
from commera.webshop_catalog.fields import install_fields
from commera.webshop_catalog.product_page import describe_product_page, get_embed_address, get_stock_line
from commera.webshop_catalog.quantities import get_measured_units

THEME = Path(frappe.get_app_path("commera"), "themes", "commera_standard")
STYLESHEET = Path(frappe.get_app_path("commera"), "public/themes/commera_standard/tailwind.output.css")
MACROS = ("product_gallery", "product_lightbox", "product_buy", "product_parts")
PRODUCT_PAGE = "commera.webshop_catalog.product_page"


def get_size(**values):
	return {"price": 28, "available": True, "quantity_available": 12, **values}


class TestStockLine(UnitTestCase):
	def setUp(self):
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		frappe.local.lang = "en"

	def say(self, size, unit=None, **settings):
		line = get_stock_line(size, settings, unit)
		return line and (line["text"], line["short"], line["tone"])

	def test_a_size_in_stock_says_so_without_its_quantity(self):
		self.assertEqual(self.say(get_size()), ("In stock", "In stock", "green"))

	def test_the_exact_quantity_is_the_merchants_choice(self):
		shown = {"stock_display": "exact_quantity"}

		self.assertEqual(self.say(get_size(), **shown), ("In stock: 12 pieces", "In stock: 12", "green"))
		self.assertEqual(self.say(get_size(), "Meter", **shown)[0], "In stock: 12 Meter")
		one = self.say(get_size(quantity_available=1), low_stock=0, **shown)
		self.assertEqual(one[0], "In stock: 1 piece")

	def test_the_last_pieces_are_announced_even_where_the_quantity_is_not(self):
		self.assertEqual(self.say(get_size(quantity_available=3))[::2], ("Only 3 pieces left", "amber"))
		self.assertEqual(self.say(get_size(quantity_available=1))[0], "Only 1 piece left")
		self.assertEqual(self.say(get_size(quantity_available=4))[0], "In stock")
		self.assertEqual(self.say(get_size(quantity_available=9), low_stock=10)[0], "Only 9 pieces left")
		self.assertEqual(self.say(get_size(quantity_available=2), low_stock=0)[0], "In stock")

	def test_a_line_that_gives_the_count_says_so(self):
		"""The page then leaves out the sentence of a quantity the stock cannot give: it would say the count twice."""
		for size, settings, counted in (
			(get_size(quantity_available=3), {}, True),
			(get_size(), {"stock_display": "exact_quantity"}, True),
			(get_size(), {}, False),
			({**get_size(), "available": False}, {}, False),
		):
			with self.subTest(size=size, settings=settings):
				self.assertEqual(bool(get_stock_line(size, settings).get("counted")), counted)

	def test_half_a_metre_left_is_not_rounded_down_to_none(self):
		self.assertEqual(self.say(get_size(quantity_available=0.5), "Meter")[0], "Only 0.50 Meter left")
		self.assertEqual(
			self.say(get_size(quantity_available=2.5), "Meter", low_stock=1, stock_display="exact_quantity")[
				0
			],
			"In stock: 2.50 Meter",
		)

	def test_part_of_a_piece_is_never_announced_as_none_left(self):
		self.assertIsNone(self.say(get_size(quantity_available=0.5)))

	def test_a_hidden_stock_still_says_what_is_sold_out(self):
		hidden = {"stock_display": "nothing"}

		self.assertIsNone(self.say(get_size(quantity_available=2), **hidden))
		self.assertEqual(self.say(get_size(available=False), **hidden)[0], "Sold out")

	def test_a_size_on_backorder_says_when_it_ships(self):
		text, short, tone = self.say(get_size(backorder=True, quantity_available=None))

		self.assertEqual((text, tone), ("On backorder: it ships when it is back in stock.", "amber"))
		self.assertEqual(short, "On backorder")

	def test_no_stock_is_claimed_where_nothing_counts_it(self):
		self.assertIsNone(self.say(get_size(quantity_available=None)))
		self.assertIsNone(self.say(get_size(price=None, available=False)))
		self.assertIsNone(self.say(get_size(price_on_request=True)))


class TestRating(UnitTestCase):
	def test_the_average_is_written_in_the_language_of_the_reader(self):
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		for language, text in (("en", "4.8"), ("fr", "4,8"), ("de", "4,8"), ("ar", "4.8"), ("xx", "4.8")):
			frappe.local.lang = language
			self.assertEqual(product_page.get_rating_text({"average": 4.8, "count": 12}), text, language)
		self.assertEqual(product_page.get_rating_text(None), "")


class TestFilmAddress(UnitTestCase):
	def test_a_film_is_played_from_the_address_that_sets_no_cookie(self):
		wanted = "https://www.youtube-nocookie.com/embed/dQw4w9WgXcQ?autoplay=1&rel=0"
		for address in (
			"https://www.youtube.com/watch?v=dQw4w9WgXcQ&t=12",
			"https://youtu.be/dQw4w9WgXcQ?si=abc",
			"https://m.youtube.com/shorts/dQw4w9WgXcQ",
		):
			self.assertEqual(get_embed_address(address), wanted)
		vimeo = "https://player.vimeo.com/video/76979871?dnt=1&autoplay=1"
		self.assertEqual(get_embed_address("https://vimeo.com/channels/staff/76979871"), vimeo)

	def test_any_other_page_opens_on_its_own(self):
		for address in (
			"https://films.example.test/watch?v=dQw4w9WgXcQ",
			"https://youtube.com.example.test/watch?v=dQw4w9WgXcQ",
			"https://www.youtube.com/@a-shop",
			'https://youtu.be/"onload=alert(1)',
			None,
		):
			self.assertIsNone(get_embed_address(address))


class PageCase(IsolatedOnboarding):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		install_fields(*CONTENT_PARTS)
		frappe.db.commit()

	def setUp(self):
		super().setUp()
		frappe.local.lang = "en"
		frappe.db.set_value("Style Attribute Variant", self.variant.name, "is_published", 1)
		self.item = frappe.get_doc("Item", self.item_template)
		self.first, self.second = self.size_item_codes
		for item_code in self.size_item_codes:
			self.set_price(item_code, 28)

	def get_product(self, **values):
		return {**catalog.get_product(self.variant.route), **values}

	def describe(self, product=None, **settings):
		shown = {"show_reference": 1, "show_barcode": 1, "show_manufacturer_code": 1, **settings}
		return describe_product_page(product or self.get_product(), shown)

	def add_barcode(self, item_code, barcode, barcode_type=""):
		row = frappe.new_doc("Item Barcode", parent_doc=frappe.get_doc("Item", item_code))
		row.update({"parentfield": "barcodes", "barcode": barcode, "barcode_type": barcode_type})
		row.db_insert()


class TestReferences(PageCase):
	def test_each_size_has_its_own_references(self):
		self.add_barcode(self.first, "SHELF-12")
		self.add_barcode(self.first, "7612345678900", "EAN")
		frappe.db.set_value("Item", self.second, "default_manufacturer_part_no", "MF-2")

		sizes = self.describe()["sizes"]

		first, second = sizes[self.first]["references"], sizes[self.second]["references"]
		self.assertEqual(first, {"code": self.first, "barcode": "7612345678900"})
		self.assertEqual(second, {"code": self.second, "manufacturer_code": "MF-2"})

	def test_the_merchant_hides_the_ones_he_does_not_want(self):
		self.add_barcode(self.first, "7612345678900", "EAN")

		sizes = self.describe(show_reference=0)["sizes"]

		self.assertEqual(sizes[self.first]["references"], {"barcode": "7612345678900"})
		self.assertEqual(sizes[self.second]["references"], {})


class TestPageOfTwoStocks(PageCase):
	def test_each_stock_has_its_own_line(self):
		product = self.get_product()
		product["variants"][0].update(
			available=True,
			sources=[
				{"warehouse": "Store", "available": True, "quantity_available": 20},
				{"warehouse": "Supplier", "available": False, "quantity_available": 0},
			],
		)

		sources = self.describe(product)["sources"]

		self.assertEqual(sources[f"{self.first}|Store"]["text"], "In stock")
		self.assertEqual(sources[f"{self.first}|Supplier"]["text"], "Sold out")


class TestUnits(PageCase):
	def test_a_piece_is_a_piece_whatever_the_site_calls_it(self):
		frappe.db.set_value("UOM", "Nos", "must_be_whole_number", 0)
		frappe.db.set_single_value("Stock Settings", "stock_uom", "Meter")

		self.assertEqual(get_measured_units([self.first]), {})

	def test_what_is_measured_keeps_its_unit(self):
		frappe.db.set_single_value("Stock Settings", "stock_uom", "Nos")
		frappe.db.set_value("UOM", "Meter", "must_be_whole_number", 0)
		frappe.db.set_value("Item", self.first, "stock_uom", "Meter")

		self.assertEqual(get_measured_units([self.first, self.second]), {self.first: "Meter"})


class TestPictures(PageCase):
	def test_a_phone_never_loads_the_large_pictures(self):
		photo = self.describe(self.get_product(images=["/files/carafe.jpg"]))["photos"][0]

		self.assertIn("960w", photo["phone"])
		self.assertNotIn("1280w", photo["phone"])
		self.assertIn("1280w", photo["desktop"])
		self.assertNotIn("1920w", photo["desktop"])
		self.assertIn("width=1920", photo["full"])

	def test_a_picture_the_shop_does_not_resize_is_served_as_it_is(self):
		address = "https://pictures.example.test/carafe.jpg"

		photo = self.describe(self.get_product(images=[address]))["photos"][0]

		self.assertIsNone(photo["phone"])
		self.assertEqual((photo["fallback"], photo["full"]), (address, address))

	def test_the_still_of_a_film_is_reduced_like_a_photo(self):
		film = {
			"title": "",
			"url": "https://youtu.be/abcdefghijk",
			"poster": "/files/still.jpg",
			"is_file": False,
		}

		video = self.describe(self.get_product(content={"videos": [film]}))["videos"][0]

		self.assertIn("width=160", video["thumbnail"])
		self.assertIn("width=960", video["poster"])
		# A film without a still of its own takes the first photo's.
		bare = self.get_product(images=["/files/carafe.jpg"], content={"videos": [{**film, "poster": None}]})
		self.assertIn("carafe.jpg", self.describe(bare)["videos"][0]["poster"])


class TestFreeDeliveryPromise(PageCase):
	def test_nothing_is_promised_where_nothing_is_sold(self):
		with patch(f"{PRODUCT_PAGE}.get_product_threshold", return_value=100.0) as get_threshold:
			self.assertEqual(self.describe(show_free_delivery=1)["free_delivery_from"], 100)
			self.assertIsNone(self.describe(show_free_delivery=0)["free_delivery_from"])
			for flag in ("price_on_request", "prices_hidden", "quote_mode"):
				product = self.get_product(**{flag: True})
				self.assertIsNone(self.describe(product, show_free_delivery=1)["free_delivery_from"])

		self.assertEqual(get_threshold.call_count, 1)


class TestPageHtml(PageCase):
	def render(self, product=None, **settings):
		with patch(f"{PRODUCT_PAGE}.get_product_threshold", return_value=100.0):
			return render_section(product or self.get_product(), **settings)

	def test_the_brand_has_a_setting_of_its_own_whatever_the_cards_show(self):
		product = self.get_product(vendor="Atelier Exemple")

		self.assertIn("<bdi>Atelier Exemple</bdi>", self.render(product, show_brand=1))
		self.assertNotIn("<bdi>Atelier Exemple</bdi>", self.render(product, show_brand=0))

	def test_the_page_says_the_reference_the_stock_and_the_promises_before_its_script_runs(self):
		frappe.db.set_single_value("Commera Settings", "return_period", 30)
		frappe.db.set_single_value("Commera Settings", "custom_delivery_delay", "2 to 4 working days")
		self.forget_settings()
		product = self.get_product(selected_variant_id=self.first)
		product["variants"][0].update(available=True, quantity_available=2)

		html = self.render(product, show_reference=1, show_free_delivery=1)

		self.assertIn(f">Ref. {self.first}</span>", html)
		self.assertIn(">Only 2 pieces left</span>", html)
		promises = html[html.index("Free delivery from") :]
		self.assertIn("100.00", promises[:200])
		self.assertIn("Delivered to you in 2 to 4 working days", promises)
		self.assertIn("Returns within 30 days", promises)

	def test_the_count_is_not_said_twice_and_a_reference_keeps_its_letters(self):
		html = self.render(show_reference=1)

		self.assertIn("at_stock_limit && !stock?.counted", html)
		# The font joins "2x4" into a multiplication sign: a reference is copied as it is written.
		self.assertRegex(html, r"""x-show="get_reference\('code'\)" class="[^"]*no-contextual""")

	def test_a_text_of_the_merchant_is_never_read_as_html(self):
		text = "<b>Oak</b>"
		block = frappe._dict(
			type="promise", editor_attributes="", settings=frappe._dict(icon="shield", text=text)
		)

		html = self.render(self.get_product(title=text), blocks=[block])

		self.assertIn("&lt;b&gt;Oak&lt;/b&gt;", html)
		self.assertNotIn(text, html[html.index("<ul") :])

	def test_a_film_is_the_last_picture_and_asks_nothing_before_it_is_started(self):
		self.item.append(
			"custom_product_blocks",
			{"block_type": "Video", "title": "The carafe", "url": "https://youtu.be/dQw4w9WgXcQ"},
		)
		self.item.save()
		frappe.clear_document_cache("Item", self.item.name)

		html = self.render(self.get_product(images=["/files/carafe.jpg"]))

		self.assertIn('aria-label="Play the video: The carafe"', html)
		self.assertIn('aria-label="Video 1"', html)
		start = html.index("<iframe")
		self.assertIn("<template x-if", html[start - 200 : start])
		# the button it replaces leaves the page with the focus
		self.assertIn("$el.focus()", html[start : start + 80])
		self.assertIn("</span> / 2</p>", html)

	def test_the_full_screen_view_is_there_only_for_a_photo(self):
		with_photo = self.render(self.get_product(images=["/files/carafe.jpg"]))
		without = self.render(self.get_product(images=[]))

		self.assertIn('role="dialog"', with_photo)
		self.assertIn('aria-label="Enlarge the photo"', with_photo)
		self.assertNotIn('role="dialog"', without)
		self.assertNotIn("Enlarge the photo", without)

	def test_a_photo_shown_whole_takes_the_whole_frame(self):
		html = self.render(self.get_product(images=["/files/zz-front.jpg", "/files/zz-back.jpg"]))
		photos = [tag for tag in re.findall(r"<img[^>]*>", html) if "zz-" in tag]

		self.assertGreaterEqual(len(photos), 4)  # the two large ones and their thumbnails
		for photo in photos:
			self.assertIn("object-contain", photo)
			self.assertNotRegex(photo, r"[ \"]p[xytb]?-")

	def test_only_a_photo_taken_on_white_takes_the_grey_of_its_frame(self):
		front, room = "/files/zz-front.jpg", "/files/zz-room.jpg"
		with patch(f"{PRODUCT_PAGE}.has_white_ground", side_effect=lambda path: path == front):
			html = self.render(self.get_product(images=[front, room]))

		photos = [tag for tag in re.findall(r"<img[^>]*>", html) if "zz-" in tag]
		blended = {tag for tag in photos if "mix-blend-multiply" in tag}

		self.assertTrue(blended)
		self.assertEqual(blended, {tag for tag in photos if "zz-front" in tag})

	def test_the_price_a_shop_hides_is_nowhere_on_the_page(self):
		product = self.get_product(prices_hidden=True, price=None)
		for variant in product["variants"]:
			variant["price"] = None

		html = self.render(product, show_free_delivery=1)

		self.assertNotIn("Free delivery", html)
		self.assertNotIn("28.00", html)
		self.assertNotIn("add_to_cart()", html)
		self.assertIn("data-buy-bar", html)

	def test_every_panel_shows_that_it_opens(self):
		self.item.append("website_specifications", {"label": "Weight", "description": "2 kg"})
		self.item.append(
			"custom_product_blocks", {"block_type": "Tab", "title": "Care", "content": "<p>Wash cold</p>"}
		)
		self.item.append("custom_product_blocks", {"block_type": "Offer", "title": "Free shipping"})
		self.item.save()
		frappe.clear_document_cache("Item", self.item.name)
		care = frappe._dict(title="Shipping & returns", text="Within two days")
		block = frappe._dict(type="collapsible", editor_attributes="", settings=care)

		html = self.render(blocks=[block])

		for panel in ("specifications", "tab-1", "offers", "block-1"):
			self.assertIn(f"is_open('{panel}') && 'rotate-180'", html)
			self.assertIn(f'aria-controls="panel-{panel}"', html)
			self.assertIn(f'id="panel-{panel}"', html)


class TestTheme(UnitTestCase):
	def test_every_class_of_the_page_is_in_the_themes_stylesheet(self):
		# The stylesheet is committed already built: a class it does not hold draws nothing.
		css = STYLESHEET.read_text()
		classes = set()
		for part in (*(f"components/macros/{macro}" for macro in MACROS), "sections/main_product"):
			template = (THEME / f"{part}.html").read_text()
			for value in re.findall(r'(?<![:\w-])class="([^"]*)"', template):
				classes.update(re.sub(r"{{.*?}}|{%.*?%}", " ", value).split())

		def is_drawn(name):
			selector = "." + re.sub(r"([^-\w])", r"\\\1", name)
			return re.search(re.escape(selector) + r"(?![-\w\\])", css)

		self.assertGreater(len(classes), 100)
		undrawn = {"group/gallery", "contents"}
		self.assertEqual(sorted(name for name in classes - undrawn if not is_drawn(name)), [])

	def test_every_icon_the_merchant_can_pick_is_drawn(self):
		schema = frappe.parse_json((THEME / "sections/main_product.json").read_text())
		offered = next(s for s in schema["blocks"]["promise"]["settings"] if s["id"] == "icon")["options"]
		buy = (THEME / "components/macros/product_buy.html").read_text()
		named = frappe.parse_json(re.search(r"promise_icons = ({.*?}) %}", buy).group(1))
		icons = (THEME / "components/macros/icons.html").read_text()

		self.assertEqual(sorted(named), sorted(offered))
		self.assertEqual([icon for icon in named.values() if f'"{icon}": ' not in icons], [])

	def test_a_shop_that_saved_its_page_before_shows_the_references(self):
		schema = frappe.parse_json((THEME / "sections/main_product.json").read_text())
		saved = {"id": "main", "type": "main_product", "settings": {"show_quantity": 1}}

		settings = get_section({**schema, "type": "main_product"}, saved, {"settings_doctype": None}, False)

		for setting in (*product_page.REFERENCE_SETTINGS.values(), "show_brand", "show_free_delivery"):
			self.assertTrue(settings.settings[setting])
		self.assertEqual(settings.settings["stock_display"], "in_stock")
		self.assertEqual(settings.settings["low_stock"], product_page.LOW_STOCK)
