# //// Neoffice — added file (no upstream equivalent)

# The contents the webshop had and Commera had no place for: a short and a long description, the item's
# specifications, and videos, tabs and offers. A part that holds nothing adds nothing to the page.


import frappe

from commera.sdk import catalog
from commera.tests.shop_sheet_support import say, use_sheets
from commera.tests.test_webshop_storefront_pages import render_section
from commera.tests.webshop_catalog_support import IsolatedOnboarding


class ContentCase(IsolatedOnboarding):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		use_sheets(cls)

	def setUp(self):
		super().setUp()
		frappe.local.lang = "en"
		frappe.db.set_value("Style Attribute Variant", self.variant.name, "is_published", 1)

	def say(self, **said):
		say(self.item_template, **said)

	def describe_item(self, text):
		item = frappe.get_doc("Item", self.item_template)
		item.description = text
		item.save()
		frappe.clear_document_cache("Item", item.name)

	def get_product(self):
		return catalog.get_product(self.variant.route)

	def get_content(self):
		return self.get_product().get("content", {})


class TestDescriptions(ContentCase):
	def test_the_long_description_replaces_the_item_description_on_the_page(self):
		self.describe_item("Plain text")
		self.say(web_long_description="<p>The long story</p>")

		product = self.get_product()

		self.assertIn("The long story", product["description_html"])

	def test_the_short_description_is_part_of_the_content(self):
		self.say(short_description="One line")

		self.assertEqual(self.get_content()["short_description"], "One line")

	def test_without_a_long_description_the_page_keeps_the_item_description(self):
		self.describe_item("Plain text")

		product = self.get_product()

		self.assertIn("Plain text", product["description_html"])


class TestSpecifications(ContentCase):
	def setUp(self):
		super().setUp()
		rows = [{"label": "Weight", "description": "2 kg"}, {"label": "Material", "description": "Oak"}]
		self.say(website_specifications=rows)

	def test_the_items_own_specifications_are_listed(self):
		content = self.get_content()

		self.assertEqual(
			content["specifications"],
			[{"label": "Weight", "value": "2 kg"}, {"label": "Material", "value": "Oak"}],
		)


class TestBlocks(ContentCase):
	def setUp(self):
		super().setUp()
		self.say(
			videos=[
				{"title": "Unboxing", "source": "YouTube", "url": "https://videos.example.test/unboxing"},
				{"title": "Poster only", "source": "YouTube", "poster": "/files/poster.jpg"},
			],
			tabs=[{"label": "Care", "content": "<p>Wash cold</p>"}],
			offers=[
				{
					"offer_title": "Free shipping",
					"offer_subtitle": "Over 100",
					"offer_details": "Until Sunday",
				}
			],
		)

	def test_a_video_without_a_source_is_left_out(self):
		videos = self.get_content()["videos"]

		self.assertEqual([video["title"] for video in videos], ["Unboxing"])
		self.assertEqual(videos[0]["url"], "https://videos.example.test/unboxing")

	def test_a_tab_and_an_offer_carry_their_text(self):
		self.assertEqual(self.get_content()["tabs"], [{"title": "Care", "content": "<p>Wash cold</p>"}])
		self.assertEqual(
			self.get_content()["offers"],
			[{"title": "Free shipping", "subtitle": "Over 100", "content": "Until Sunday"}],
		)


class TestThePage(ContentCase):
	def setUp(self):
		super().setUp()
		self.say(
			short_description="One line",
			website_specifications=[{"label": "Weight", "description": "2 kg"}],
			videos=[
				{"title": "Unboxing", "source": "YouTube", "url": "https://videos.example.test/unboxing"}
			],
			tabs=[{"label": "Care", "content": "<p>Wash cold</p>"}],
			offers=[{"offer_title": "Free shipping", "offer_details": "Until Sunday"}],
		)

	def test_the_default_theme_shows_every_part(self):
		html = render_section(self.get_product())

		for text in ("One line", "Weight", "2 kg", "Unboxing", "https://videos.example.test/unboxing"):
			self.assertIn(text, html)
		for text in ("Care", "Wash cold", "Free shipping", "Until Sunday"):
			self.assertIn(text, html)


# A quote closes an HTML attribute: what follows it would be read as a new one.
QUOTE = '" onload="x=1'
# Harmless text that must still reach the page as text.
TEXT = 'A & "B"'
ESCAPED = "A &amp; &#34;B&#34;"


class TestHostileValues(ContentCase):
	def render(self):
		return render_section(self.get_product())

	def test_a_quote_in_a_video_stays_inside_its_attribute(self):
		video = {"title": "24" + QUOTE, "url": "https://a.example.test/v" + QUOTE, "poster": "/files/p.png"}
		self.say(videos=[{"source": "YouTube", **video}])

		self.assertNotIn(QUOTE, self.render())

	def test_a_script_address_is_never_a_link(self):
		hostile = {"title": "From a file", "file": "javascript:x=1", "poster": "javascript:x=2"}
		web = {"title": "From the web", "url": "https://a.example.test/v", "poster": "data:x,y"}
		self.say(videos=[{"source": "Hosted file", **hostile}, {"source": "YouTube", **web}])

		html = self.render()

		for scheme in ("javascript:", "data:x"):
			self.assertNotIn(scheme, html)
		self.assertNotIn("From a file", html)
		self.assertIn("From the web", html)

	def test_a_merchants_plain_texts_are_shown_as_text(self):
		self.say(
			short_description="Short " + TEXT,
			website_specifications=[{"label": "Label " + TEXT, "description": "2 kg"}],
			tabs=[{"label": "Tab " + TEXT, "content": "<p>Wash cold</p>"}],
			offers=[{"offer_title": "Offer " + TEXT, "offer_subtitle": "Under " + TEXT}],
		)

		html = self.render()

		for start in ("Short ", "Label ", "Tab ", "Offer ", "Under "):
			self.assertIn(start + ESCAPED, html)
			self.assertNotIn(start + TEXT, html)
