# //// Neoffice — added file (no upstream equivalent)

# A colour a seller gave an option value is drawn as a round dot: on the product page, in the colour filter.
# An image keeps precedence over the colour; a value with no swatch stays a text chip.

import re

import frappe
from frappe.tests import IntegrationTestCase

from commera import sdk
from commera.shop_themes.render import render_themed_template
from commera.tests.test_webshop_storefront_pages import StorefrontPageCase, render_section
from commera.webshop_catalog import filter_layout

BURGUNDY = "#8B1E2D"
IMAGE = "/files/denim.png"


def chips_of(html):
	"""The colour chips of a product page, by value name: (the opening tag, what it holds)."""
	found = {}
	for tag, inner in re.findall(r'(<a [^>]*class="chip"[^>]*>)(.*?)</a>', html, re.S):
		found[re.search(r"<bdi>(.*?)</bdi>", inner).group(1)] = (tag, inner)
	return found


def colour_value(name, swatch, **state):
	return {
		"name": name,
		"handle": name.lower(),
		"selected": False,
		"available": True,
		"swatch": swatch,
	} | state


class TestColourDotOnTheProductPage(StorefrontPageCase):
	def chips(self, *values):
		product = self.get_product()
		product["options"] = [{"name": "Colour", "values": list(values)}]
		return chips_of(render_section(product))

	def test_a_colour_only_swatch_is_a_dot_of_that_colour_before_the_name(self):
		chips = self.chips(colour_value("Burgundy", {"color": BURGUNDY, "image": None}))

		_tag, inner = chips["Burgundy"]
		self.assertIn(f"background-color: {BURGUNDY}", inner)
		self.assertEqual(inner.count("rounded-full"), 1)  # one dot, nothing else round
		self.assertLess(inner.index("background-color"), inner.index("<bdi>Burgundy</bdi>"))
		self.assertIn('aria-hidden="true"', inner)  # the name beside it is what a screen reader says

	def test_two_colours_each_have_their_own_dot(self):
		chips = self.chips(
			colour_value("Burgundy", {"color": BURGUNDY, "image": None}),
			colour_value("Sand", {"color": "#E2D2B8", "image": None}),
		)

		self.assertIn("background-color: #8B1E2D", chips["Burgundy"][1])
		self.assertIn("background-color: #E2D2B8", chips["Sand"][1])
		self.assertEqual(sum(inner.count("background-color") for _tag, inner in chips.values()), 2)

	def test_an_image_swatch_keeps_precedence_over_the_colour(self):
		chips = self.chips(colour_value("Denim", {"color": BURGUNDY, "image": IMAGE}))

		_tag, inner = chips["Denim"]
		self.assertIn("<img", inner)
		self.assertNotIn("background-color", inner)

	def test_a_value_with_no_swatch_stays_a_text_chip(self):
		chips = self.chips(
			colour_value("Plain", None),
			colour_value("Empty", {"color": None, "image": None}),
			colour_value("Blank", {"color": "  ", "image": None}),
		)

		for name in ("Plain", "Empty", "Blank"):
			with self.subTest(name=name):
				self.assertEqual(chips[name][1].strip(), f"<bdi>{name}</bdi>")

	def test_a_colour_that_is_not_a_hex_number_is_never_written_into_the_page(self):
		# The colour is typed by a seller: free text must not reach a style attribute.
		bad = (
			"red",
			"#12",
			"#GGGGGG",
			"#8B1E2D;background-image:url(//tracker.test/a.png)",
			'#8B1E2D" onmouseover="alert(1)',
			"url(//tracker.test/a.png)",
		)
		html = ""
		for index, colour in enumerate(bad):
			html += str(self.chips(colour_value(f"Bad{index}", {"color": colour, "image": None})))

		self.assertNotIn("background-color", html)
		self.assertNotIn("tracker.test", html)
		self.assertNotIn("onmouseover", html)

	def test_hex_colours_of_every_length_a_colour_picker_writes_are_drawn(self):
		for colour in ("#abc", "#aabbcc", "#AABBCC80", "#abcd"):
			with self.subTest(colour=colour):
				chips = self.chips(colour_value("Any", {"color": colour, "image": None}))
				self.assertIn(f"background-color: {colour}", chips["Any"][1])

	def test_the_chip_keeps_its_state_with_the_dot(self):
		chips = self.chips(
			colour_value("Burgundy", {"color": BURGUNDY, "image": None}, selected=True),
			colour_value("Sand", {"color": "#E2D2B8", "image": None}, available=False),
		)

		selected_tag, selected_inner = chips["Burgundy"]
		self.assertIn('aria-current="page"', selected_tag)
		self.assertNotIn("aria-disabled", selected_tag)
		self.assertIn("background-color", selected_inner)
		sold_out_tag, sold_out_inner = chips["Sand"]
		self.assertIn('aria-disabled="true"', sold_out_tag)
		self.assertNotIn("aria-current", sold_out_tag)
		self.assertIn("background-color", sold_out_inner)


class TestColourDotInTheFilter(IntegrationTestCase):
	def filter_rows(self, swatches):
		facets = {
			"sizes": [],
			"colors": [
				{"value": "Burgundy", "count": 3},
				{"value": "Denim", "count": 2},
				{"value": "Plain", "count": 1},
			],
			"brands": [],
			"tags": [],
			"condition": [],
			"price": {"min": 0, "max": 0, "currency": "CHF"},
		}
		groups = filter_layout.get_facet_groups(facets)
		context = {
			"commera": sdk,
			"section": frappe._dict(settings=frappe._dict(show_filters=1, columns="3")),
			# //// Neoffice — what the page controller adds for the filters (pages/products/list.py).
			"filters_layout": "top",
			"filters_layout_flags": filter_layout.get_layout_flags("top"),
			"facet_groups": groups,
			"filter_items": filter_layout.get_filter_items(groups),
			"listing": {
				"facets": facets,
				"products": [],
				"page": 1,
			},
			"selected": frappe._dict(sizes=[], colors=[], brands=[], tags=[], min=None, max=None),
			"chips": [],
			"swatches": swatches,
			"theme": frappe._dict(),
			"query": "",
			"last_page": 1,
			"page_url": lambda page: "/products",
		}
		html = render_themed_template("theme://components/product_grid.html", context)
		rows = re.findall(r'<label\b[^>]*class="flex min-h-10[^>]*>(.*?)</label>', html, re.S)
		return {re.search(r"<bdi>(.*?)</bdi>", row).group(1): row for row in rows if 'name="colors"' in row}

	def test_a_colour_of_the_filter_has_its_dot_before_its_name(self):
		rows = self.filter_rows({"Burgundy": {"color": BURGUNDY, "image": None}})

		row = rows["Burgundy"]
		self.assertIn(f"background-color: {BURGUNDY}", row)
		self.assertLess(row.index("background-color"), row.index("<bdi>Burgundy</bdi>"))
		self.assertGreater(row.index("background-color"), row.index('name="colors"'))

	def test_the_filter_keeps_the_image_before_the_colour_and_a_text_row_without_a_swatch(self):
		rows = self.filter_rows({"Denim": {"color": BURGUNDY, "image": IMAGE}})

		self.assertIn("<img", rows["Denim"])
		self.assertNotIn("background-color", rows["Denim"])
		self.assertNotIn("background-color", rows["Plain"])
		self.assertNotIn("<img", rows["Plain"])

	def test_a_list_page_without_a_swatch_map_still_renders(self):
		rows = self.filter_rows(None)

		self.assertEqual(set(rows), {"Burgundy", "Denim", "Plain"})
		self.assertNotIn("background-color", "".join(rows.values()))
