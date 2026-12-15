# //// Neoffice — added file (no upstream equivalent)

# The product screen of the dashboard says the product follows its Website Item, so a seller does not
# edit here what the Website Item takes back.

import frappe

from commera.api.admin.catalog import get_product
from commera.tests.test_website_item_follow import FollowCase
from commera.tests.webshop_catalog_support import keys_on


class TestTheProductScreenNamesItsWebsiteItem(FollowCase):
	def get_website_item(self, *keys, product=None):
		with keys_on(*keys):
			return get_product(product or self.plain)["website_item"]

	def test_a_product_that_follows_its_website_item_names_it(self):
		self.publish(self.plain)
		self.sync(self.plain)

		name = frappe.db.get_value("Website Item", {"item_code": self.plain}, "name")
		self.assertEqual(self.get_website_item("website_item_sync"), name)

	def test_a_template_names_the_website_item_of_its_variant_when_it_has_none(self):
		self.publish(*self.variants)
		self.sync(self.template)

		name = frappe.db.get_value("Website Item", {"item_code": self.variants[0]}, "name")
		self.assertEqual(self.get_website_item("website_item_sync", product=self.template), name)

	def test_a_product_whose_website_item_is_taken_off_names_none(self):
		self.publish(self.plain)
		self.sync(self.plain)
		self.take_off(self.plain)

		self.assertIsNone(self.get_website_item("website_item_sync"))

	def test_with_the_key_off_no_website_item_is_named(self):
		self.publish(self.plain)
		self.sync(self.plain)

		self.assertIsNone(self.get_website_item())
