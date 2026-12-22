# //// Neoffice — added file (no upstream equivalent)
"""A long list of boxes (brands, tags, sizes) has a box to search it; a short one has none."""

from frappe.desk.doctype.tag.tag import add_tag

from commera.tests.test_custom_facets import CustomFacetsCase


class TestALongListHasALookupBox(CustomFacetsCase):
	def tag_the_first_page(self, count):
		for number in range(count):
			add_tag(f"Brandish {number:02d} {self.suffix}", "Style Attribute Variant", self.variant.name)
		self.refresh()

	def test_a_list_of_twenty_boxes_can_be_searched(self):
		self.tag_the_first_page(20)

		html = self.shop_page()

		self.assertEqual(html.count("data-facet-lookup"), 1)
		self.assertGreaterEqual(html.count("data-facet-row"), 20)
		self.assertIn(f'data-facet-text="brandish 07 {self.suffix.lower()}"', html)

	def test_a_short_list_has_no_lookup_box(self):
		self.tag_the_first_page(5)

		html = self.shop_page()

		self.assertNotIn("data-facet-lookup", html)
