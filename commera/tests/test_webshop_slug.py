# //// Neoffice — added file (no upstream equivalent)

# The address of a product page made from the product's name, as the webshop did, instead of its item code.
# Off without its key: the route stays the item code and the option, as upstream makes it.

import frappe

from commera.tests.webshop_catalog_support import IsolatedOnboarding, keys_on


class TestSlugFromName(IsolatedOnboarding):
	def make_page(self, display_name, route=None):
		page = frappe.new_doc("Style Attribute Variant")
		page.configurator = self.variant.configurator
		page.item_style = self.item_template
		page.attribute_value = frappe.generate_hash(length=6).upper()
		page.display_name = display_name
		if route:
			page.route = route
		page.append("sizes", {"size": "L", "item_code": self.size_item_codes[0]})
		page.insert()
		return page

	def test_without_the_key_the_route_is_the_item_code_and_the_option(self):
		page = self.make_page("Blue Shirt")

		self.assertEqual(page.route, page.scrub(page.name))
		self.assertNotIn("blue-shirt", page.route)

	def test_with_the_key_the_route_is_the_name_of_the_product(self):
		with keys_on("slug_from_name"):
			page = self.make_page("Blue Shirt")

		self.assertEqual(page.route, "blue-shirt")

	def test_two_products_with_the_same_name_get_two_routes(self):
		with keys_on("slug_from_name"):
			first = self.make_page("Same Name")
			second = self.make_page("Same Name")
			third = self.make_page("Same Name")

		self.assertEqual(
			[first.route, second.route, third.route], ["same-name", "same-name-2", "same-name-3"]
		)

	def test_a_name_with_signs_and_spaces_becomes_a_clean_slug(self):
		with keys_on("slug_from_name"):
			page = self.make_page("  Rock & Roll / 100% cotton!  ")

		self.assertRegex(page.route, r"^[a-z0-9-]+$")
		self.assertIn("rock", page.route)
		self.assertIn("cotton", page.route)

	def test_a_route_set_by_hand_is_kept(self):
		with keys_on("slug_from_name"):
			page = self.make_page("Blue Shirt", route="my-own-address")

		self.assertEqual(page.route, "my-own-address")

	def test_a_name_that_makes_no_slug_keeps_the_upstream_route(self):
		with keys_on("slug_from_name"):
			page = self.make_page("***")

		self.assertEqual(page.route, page.scrub(page.name))

	def test_saving_again_does_not_move_the_address(self):
		with keys_on("slug_from_name"):
			page = self.make_page("Blue Shirt")
			page.display_name = "Navy Shirt"
			page.save()

		self.assertEqual(page.route, "blue-shirt")
