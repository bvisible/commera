# //// Neoffice — added file (no upstream equivalent)

# The contents the webshop had and Commera had no place for: a short and a long description, the item's
# specifications, and videos, tabs and offers. Each part has its own key; off, the page is upstream's.

import re
from pathlib import Path

import frappe

from commera.sdk import catalog
from commera.tests.test_webshop_storefront_pages import render_section
from commera.tests.webshop_catalog_support import IsolatedOnboarding, keys_on
from commera.webshop_catalog.fields import install_fields

CONTENT_KEYS = ("descriptions", "specifications", "videos", "tabs", "offers")


class ContentCase(IsolatedOnboarding):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		install_fields(*CONTENT_KEYS)
		frappe.db.commit()

	def setUp(self):
		super().setUp()
		frappe.local.lang = "en"
		frappe.db.set_value("Style Attribute Variant", self.variant.name, "is_published", 1)
		self.item = frappe.get_doc("Item", self.item_template)

	def save_item(self, **values):
		self.item.update(values)
		self.item.save()
		frappe.clear_document_cache("Item", self.item.name)

	def add_block(self, block_type, **values):
		self.item.append("custom_product_blocks", {"block_type": block_type, **values})
		self.item.save()
		frappe.clear_document_cache("Item", self.item.name)

	def get_product(self):
		return catalog.get_product(self.variant.route)

	def get_content(self, *keys):
		with keys_on(*keys):
			return self.get_product().get("content", {})


class TestDescriptions(ContentCase):
	def test_the_long_description_replaces_the_item_description_on_the_page(self):
		self.save_item(description="Plain text", custom_long_description="<p>The long story</p>")

		with keys_on("descriptions"):
			product = self.get_product()

		self.assertIn("The long story", product["description_html"])

	def test_the_short_description_is_part_of_the_content(self):
		self.save_item(custom_short_description="One line")

		self.assertEqual(self.get_content("descriptions")["short_description"], "One line")

	def test_without_a_long_description_the_page_keeps_the_item_description(self):
		self.save_item(description="Plain text")

		with keys_on("descriptions"):
			product = self.get_product()

		self.assertIn("Plain text", product["description_html"])

	def test_with_the_key_off_the_page_is_upstreams(self):
		self.save_item(
			description="Plain text",
			custom_long_description="<p>The long story</p>",
			custom_short_description="One line",
		)

		product = self.get_product()

		self.assertIn("Plain text", product["description_html"])
		self.assertNotIn("The long story", product["description_html"])
		self.assertNotIn("content", product)


class TestSpecifications(ContentCase):
	def setUp(self):
		super().setUp()
		self.item.append("website_specifications", {"label": "Weight", "description": "2 kg"})
		self.item.append("website_specifications", {"label": "Material", "description": "Oak"})
		self.item.save()
		frappe.clear_document_cache("Item", self.item.name)

	def test_the_items_own_specifications_are_listed(self):
		content = self.get_content("specifications")

		self.assertEqual(
			content["specifications"],
			[{"label": "Weight", "value": "2 kg"}, {"label": "Material", "value": "Oak"}],
		)

	def test_with_the_key_off_there_are_none(self):
		self.assertNotIn("content", self.get_product())


class TestBlocks(ContentCase):
	def setUp(self):
		super().setUp()
		self.add_block("Video", title="Unboxing", url="https://videos.example.test/unboxing")
		self.add_block("Video", title="Poster only", poster="/files/poster.jpg")
		self.add_block("Tab", title="Care", content="<p>Wash cold</p>")
		self.add_block("Offer", title="Free shipping", subtitle="Over 100", content="Until Sunday")

	def test_each_block_type_follows_its_own_key(self):
		self.assertEqual(list(self.get_content("videos")), ["videos"])
		self.assertEqual(list(self.get_content("tabs")), ["tabs"])
		self.assertEqual(list(self.get_content("offers")), ["offers"])

	def test_a_video_without_a_source_is_left_out(self):
		videos = self.get_content("videos")["videos"]

		self.assertEqual([video["title"] for video in videos], ["Unboxing"])
		self.assertEqual(videos[0]["url"], "https://videos.example.test/unboxing")

	def test_a_tab_and_an_offer_carry_their_text(self):
		self.assertEqual(self.get_content("tabs")["tabs"], [{"title": "Care", "content": "<p>Wash cold</p>"}])
		self.assertEqual(
			self.get_content("offers")["offers"],
			[{"title": "Free shipping", "subtitle": "Over 100", "content": "Until Sunday"}],
		)

	def test_with_the_keys_off_there_are_none(self):
		self.assertNotIn("content", self.get_product())


class TestThePage(ContentCase):
	def setUp(self):
		super().setUp()
		self.save_item(custom_short_description="One line")
		self.item.append("website_specifications", {"label": "Weight", "description": "2 kg"})
		self.add_block("Video", title="Unboxing", url="https://videos.example.test/unboxing")
		self.add_block("Tab", title="Care", content="<p>Wash cold</p>")
		self.add_block("Offer", title="Free shipping", content="Until Sunday")

	def render(self, *keys):
		with keys_on(*keys):
			return render_section(self.get_product())

	def test_the_default_theme_shows_every_part_that_is_on(self):
		html = self.render(*CONTENT_KEYS)

		for text in ("One line", "Weight", "2 kg", "Unboxing", "https://videos.example.test/unboxing"):
			self.assertIn(text, html)
		for text in ("Care", "Wash cold", "Free shipping", "Until Sunday"):
			self.assertIn(text, html)

	def test_a_part_that_is_off_is_not_shown(self):
		html = self.render("tabs")

		self.assertIn("Wash cold", html)
		self.assertNotIn("One line", html)
		self.assertNotIn("Unboxing", html)
		self.assertNotIn("Until Sunday", html)
		self.assertNotIn("2 kg", html)

	def test_with_the_keys_off_the_page_has_no_extra_panel(self):
		html = self.render()

		self.assertNotIn("Wash cold", html)
		self.assertNotIn('data-accordion-key="tab-', html)


# A quote closes an HTML attribute: what follows it would be read as a new one.
QUOTE = '" onload="x=1'
# Harmless text that must still reach the page as text.
TEXT = 'A & "B"'
ESCAPED = "A &amp; &#34;B&#34;"


class TestHostileValues(ContentCase):
	def render(self):
		with keys_on(*CONTENT_KEYS):
			return render_section(self.get_product())

	def test_a_quote_in_a_video_stays_inside_its_attribute(self):
		self.add_block(
			"Video", title="24" + QUOTE, url="https://a.example.test/v" + QUOTE, poster="/files/p.png"
		)

		self.assertNotIn(QUOTE, self.render())

	def test_a_script_address_is_never_a_link(self):
		self.add_block("Video", title="From a file", file="javascript:x=1", poster="javascript:x=2")
		self.add_block("Video", title="From the web", url="https://a.example.test/v", poster="data:x,y")

		html = self.render()

		for scheme in ("javascript:", "data:x"):
			self.assertNotIn(scheme, html)
		self.assertNotIn("From a file", html)
		self.assertIn("From the web", html)

	def test_a_merchants_plain_texts_are_shown_as_text(self):
		self.save_item(custom_short_description="Short " + TEXT)
		self.item.append("website_specifications", {"label": "Label " + TEXT, "description": "2 kg"})
		self.add_block("Tab", title="Tab " + TEXT, content="<p>Wash cold</p>")
		self.add_block("Offer", title="Offer " + TEXT, subtitle="Under " + TEXT)

		html = self.render()

		for start in ("Short ", "Label ", "Tab ", "Offer ", "Under "):
			self.assertIn(start + ESCAPED, html)
			self.assertNotIn(start + TEXT, html)


class TestPanels(ContentCase):
	def test_every_panel_shows_that_it_opens(self):
		self.item.append("website_specifications", {"label": "Weight", "description": "2 kg"})
		self.add_block("Video", title="Unboxing", url="https://videos.example.test/unboxing")
		self.add_block("Tab", title="Care", content="<p>Wash cold</p>")
		self.add_block("Offer", title="Free shipping")

		with keys_on(*CONTENT_KEYS):
			html = render_section(self.get_product())

		for panel in ("specifications", "tab-1", "offers", "videos"):
			self.assertIn(f"open === '{panel}' && 'rotate-180'", html)

	def test_every_class_of_the_added_blocks_is_in_the_themes_stylesheet(self):
		# The stylesheet is committed already built: a class it does not hold draws nothing.
		app = Path(frappe.get_app_path("commera"))
		template = (app / "themes/commera_standard/components/macros/product_extras.html").read_text()
		css = (app / "public/themes/commera_standard/tailwind.output.css").read_text()
		classes = set()
		for value in re.findall(r'(?<![:\w-])class="([^"{]*)"', template):
			classes.update(value.split())

		def is_drawn(name):
			selector = "." + re.sub(r"([^-\w])", r"\\\1", name)
			return re.search(re.escape(selector) + r"(?![-\w\\])", css)

		self.assertEqual(sorted(name for name in classes if not is_drawn(name)), [])
