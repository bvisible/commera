# //// Neoffice — added file (no upstream equivalent)
"""The long text, the specifications, the tabs and the offers of a product page are printed as HTML: they are cleaned as
upstream cleans the description, for a text written straight to the database (an import, a migration)."""

from frappe.tests import IntegrationTestCase

from commera.sdk import neo_catalog

ATTACK = '<p class="lead">Wool <b>blend</b></p><script>alert(1)</script><img src="x" onerror="alert(1)">'


class TestProductTextsAreClean(IntegrationTestCase):
	def assert_clean(self, html):
		self.assertIn('<p class="lead">Wool <b>blend</b></p>', html)
		self.assertNotIn("<script", html)
		self.assertNotIn("onerror", html)

	def test_the_long_text_keeps_its_formatting_and_loses_its_scripts(self):
		self.assert_clean(neo_catalog.clean_html(ATTACK))

	def test_a_product_without_a_long_text_has_none(self):
		self.assertFalse(neo_catalog.clean_html(None))

	def test_every_part_printed_as_html_is_cleaned(self):
		content = neo_catalog.clean_content(
			{
				"short_description": "Plain",
				"specifications": [{"label": "Fabric", "value": ATTACK}],
				"tabs": [{"title": "Care", "content": ATTACK}],
				"offers": [{"title": "Three for two", "subtitle": "", "content": ATTACK}],
			}
		)

		for part, key in (("specifications", "value"), ("tabs", "content"), ("offers", "content")):
			with self.subTest(part=part):
				self.assert_clean(content[part][0][key])
