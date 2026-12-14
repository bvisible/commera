# //// Neoffice — added file (no upstream equivalent)

# The custom fields of the webshop migration parts exist only on a site that has switched the part on.

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.tests import IntegrationTestCase

from commera.tests.webshop_catalog_support import keys_on
from commera.webshop_catalog.fields import (
	FIELDS,
	get_fields,
	install_active_fields,
	install_fields,
	is_ours,
	remove_fields,
)
from commera.webshop_catalog.keys import KEYS


def has_custom_field(doctype, fieldname):
	return bool(frappe.db.exists("Custom Field", {"dt": doctype, "fieldname": fieldname}))


class TestWebshopCatalogFields(IntegrationTestCase):
	def setUp(self):
		remove_fields("backorder")

	def tearDown(self):
		install_fields("backorder")

	def test_a_site_with_no_key_on_gets_no_field(self):
		install_active_fields()

		self.assertFalse(has_custom_field("Item", "custom_on_backorder"))
		self.assertFalse(has_custom_field("Commera Settings", "custom_allow_items_not_in_stock"))

	def test_a_part_switched_on_gets_its_fields_on_migrate(self):
		with keys_on("backorder"):
			install_active_fields()

		self.assertTrue(has_custom_field("Item", "custom_on_backorder"))
		self.assertTrue(has_custom_field("Commera Settings", "custom_allow_items_not_in_stock"))

	def test_installing_twice_changes_nothing(self):
		install_fields("backorder")
		install_fields("backorder")

		self.assertEqual(
			frappe.db.count("Custom Field", {"dt": "Item", "fieldname": "custom_on_backorder"}), 1
		)

	def test_removing_a_part_takes_its_fields_away(self):
		install_fields("backorder")
		remove_fields("backorder")

		self.assertFalse(has_custom_field("Item", "custom_on_backorder"))

	def test_every_part_with_fields_is_a_known_key(self):
		self.assertLessEqual(set(FIELDS), set(KEYS))

	def test_an_unknown_part_is_refused(self):
		with self.assertRaises(KeyError):
			get_fields("not_a_part")


def drop_field(doctype, fieldname):
	"""Take a field away whoever made it, as a site that never had it."""
	name = frappe.db.get_value("Custom Field", {"dt": doctype, "fieldname": fieldname})
	if name:
		frappe.delete_doc("Custom Field", name, force=True)
	frappe.clear_cache(doctype=doctype)


def keep_field(test, doctype, fieldname):
	"""Put another app's field back after the test: the site may be a shared one, with the webshop on it."""
	name = frappe.db.get_value("Custom Field", {"dt": doctype, "fieldname": fieldname})
	if name and not is_ours(doctype, fieldname):
		test.addCleanup(put_back, frappe.copy_doc(frappe.get_doc("Custom Field", name)))


def put_back(field):
	drop_field(field.dt, field.fieldname)
	field.insert(ignore_permissions=True)


def section_of(doctype, fieldname) -> str | None:
	meta = frappe.get_meta(doctype)
	names = [field.fieldname for field in meta.fields]
	for name in reversed(names[: names.index(fieldname)]):
		if meta.get_field(name).fieldtype in ("Section Break", "Tab Break"):
			return name


class TestFieldsOfOthers(IntegrationTestCase):
	def setUp(self):
		keep_field(self, "Website Slideshow Item", "image_alt")
		drop_field("Website Slideshow Item", "image_alt")
		create_custom_fields(
			{
				"Website Slideshow Item": [
					{
						"fieldname": "image_alt",
						"fieldtype": "Small Text",
						"label": "Another app's text",
						"insert_after": "image",
					}
				]
			}
		)

	def tearDown(self):
		drop_field("Website Slideshow Item", "image_alt")
		install_fields("image_alt")

	def test_a_field_another_app_made_is_left_as_it_is(self):
		install_fields("image_alt")

		self.assertEqual(
			frappe.get_meta("Website Slideshow Item").get_field("image_alt").label, "Another app's text"
		)

	def test_a_field_another_app_made_survives_the_removal_of_the_part(self):
		install_fields("image_alt")
		remove_fields("image_alt")

		self.assertTrue(has_custom_field("Website Slideshow Item", "image_alt"))


class TestFieldPlaces(IntegrationTestCase):
	def test_an_item_with_no_specification_table_gets_one(self):
		keep_field(self, "Item", "website_specifications")
		drop_field("Item", "website_specifications")

		install_fields("specifications")

		field = frappe.get_meta("Item").get_field("website_specifications")
		self.assertIsNotNone(field)
		self.assertEqual((field.fieldtype, field.options), ("Table", "Item Website Specification"))

	def test_the_content_fields_follow_the_order_of_the_page(self):
		for fieldname in (
			"custom_short_description",
			"custom_long_description",
			"website_specifications",
			"custom_product_blocks",
		):
			keep_field(self, "Item", fieldname)
			drop_field("Item", fieldname)

		install_fields("descriptions", "specifications", "videos")

		wanted = [
			"custom_short_description",
			"custom_long_description",
			"website_specifications",
			"custom_product_blocks",
		]
		order = [field.fieldname for field in frappe.get_meta("Item").fields]
		self.assertEqual([name for name in order if name in wanted], wanted)

	def test_allowing_empty_shelves_is_not_folded_away_with_the_promises(self):
		install_fields("backorder", "trust_items")

		self.assertNotEqual(
			section_of("Commera Settings", "custom_allow_items_not_in_stock"), "custom_promises_section"
		)

	def test_the_promises_section_holds_only_the_promises(self):
		install_fields("trust_items")

		meta = frappe.get_meta("Commera Settings")
		names = [field.fieldname for field in meta.fields]
		# A hidden field (the migration journal) may sit there: the merchant never sees it.
		after = [
			meta.get_field(name)
			for name in names[names.index("custom_trust_items") + 1 :]
			if not meta.get_field(name).hidden
		]
		self.assertIn(after[0].fieldtype, ("Section Break", "Tab Break"))


class TestSecondHandField(IntegrationTestCase):
	"""A site that never had the webshop gets the field its second-hand units are read from."""

	def setUp(self):
		keep_field(self, "Item", "item_condition")
		drop_field("Item", "item_condition")

	def test_the_key_off_adds_nothing(self):
		install_active_fields()

		self.assertFalse(frappe.get_meta("Item").has_field("item_condition"))

	def test_the_key_on_gives_the_item_its_condition(self):
		with keys_on("second_hand"):
			install_active_fields()

		field = frappe.get_meta("Item").get_field("item_condition")
		self.assertEqual(field.options, "New\nRefurbished\nSecond-hand")
		self.assertEqual(field.default, "New")
