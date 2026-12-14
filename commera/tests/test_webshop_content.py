# //// Neoffice — added file (no upstream equivalent)

# The contents the webshop had and Commera had no place for: a short and a long description, the item's
# specifications, and videos, tabs and offers. Each part has its own key; off, the page is upstream's.

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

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
		# The webshop brings this field to Item; a bench without it gets a stand-in.
		create_custom_fields(
			{
				"Item": [
					{
						"fieldname": "website_specifications",
						"fieldtype": "Table",
						"options": "Item Website Specification",
						"label": "Website Specifications",
						"insert_after": "description",
					}
				]
			}
		)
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
