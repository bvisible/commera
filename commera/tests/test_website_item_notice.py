# //// Neoffice — added file (no upstream equivalent)

# The product screen of the dashboard says the product follows its Website Item, so a seller does not
# edit here what the Website Item takes back.

import frappe

from commera.api.admin.catalog import get_product
from commera.tests.test_website_item_follow import FollowCase
from commera.webshop_catalog import migration


class TestTheProductScreenNamesItsWebsiteItem(FollowCase):
	def get_website_item(self, product=None):
		return get_product(product or self.plain)["website_item"]

	def test_a_product_that_follows_its_website_item_names_it(self):
		# Every product has a Website Item: it is named when it says something of its own.
		self.publish(self.plain, short_description="Solid oak")
		self.sync(self.plain)

		name = frappe.db.get_value("Website Item", {"item_code": self.plain}, "name")
		self.assertEqual(self.get_website_item(), name)

	def test_a_website_item_with_nothing_of_its_own_is_not_named(self):
		self.publish(self.plain)
		self.sync(self.plain)

		self.assertIsNone(self.get_website_item())

	def test_a_template_names_the_website_item_of_its_variant_when_it_has_none(self):
		self.publish(*self.variants, short_description="Solid oak")
		# The webshop may give the template its own when a variant is published: this case is the one without.
		frappe.db.delete("Website Item", {"item_code": self.template})
		self.sync(self.template)

		# Website Items are named by the database: which variant's comes first is not the order of the variants.
		names = frappe.get_all(
			"Website Item", filters={"item_code": ["in", self.variants], "published": 1}, pluck="name"
		)
		self.assertEqual(self.get_website_item(product=self.template), min(names))

	def test_an_empty_website_item_of_the_template_takes_nothing_from_its_variants(self):
		self.publish(*self.variants, short_description="Solid oak")
		if not frappe.db.exists("Website Item", {"item_code": self.template}):
			self.publish(self.template)
		self.sync(self.template)

		names = frappe.get_all(
			"Website Item", filters={"item_code": ["in", self.variants], "published": 1}, pluck="name"
		)
		row = migration.get_website_rows([self.template])[self.template]
		self.assertEqual(row["short_description"], "Solid oak")
		self.assertEqual(self.get_website_item(product=self.template), min(names))

	def test_the_specifications_written_on_a_variant_reach_the_product(self):
		self.publish(*self.variants)
		if not frappe.db.exists("Website Item", {"item_code": self.template}):
			self.publish(self.template)
		names = frappe.get_all(
			"Website Item", filters={"item_code": ["in", self.variants], "published": 1}, pluck="name"
		)
		sheet = frappe.get_doc("Website Item", min(names))
		sheet.append("website_specifications", {"label": "Wood", "description": "Oak"})
		sheet.save()
		self.sync(self.template)

		row = migration.get_website_rows([self.template])[self.template]
		self.assertEqual([line.label for line in row["children"]["website_specifications"]], ["Wood"])

	def test_what_the_template_says_is_not_replaced_by_its_variants(self):
		self.publish(*self.variants, short_description="Solid oak")
		if not frappe.db.exists("Website Item", {"item_code": self.template}):
			self.publish(self.template)
		frappe.db.set_value("Website Item", {"item_code": self.template}, "short_description", "The range")
		self.sync(self.template)

		row = migration.get_website_rows([self.template])[self.template]
		self.assertEqual(row["short_description"], "The range")

	def test_a_product_whose_website_item_is_taken_off_names_none(self):
		self.publish(self.plain)
		self.sync(self.plain)
		self.take_off(self.plain)

		self.assertIsNone(self.get_website_item())
