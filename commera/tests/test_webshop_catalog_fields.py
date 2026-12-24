# //// Neoffice — added file (no upstream equivalent)

# The custom fields of the webshop migration parts, installed on every site where Commera is awake.

from unittest.mock import patch

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.tests import IntegrationTestCase

from commera.webshop_catalog import fields as catalog_fields
from commera.webshop_catalog.fields import (
	get_fields,
	install_active_fields,
	install_fields,
	is_ours,
	remove_fields,
)


def has_custom_field(doctype, fieldname):
	return bool(frappe.db.exists("Custom Field", {"dt": doctype, "fieldname": fieldname}))


class TestWebshopCatalogFields(IntegrationTestCase):
	def setUp(self):
		remove_fields("backorder")

	def tearDown(self):
		install_fields("backorder")

	def test_every_part_gets_its_fields_on_migrate(self):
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

	def test_a_migrate_gives_the_item_its_condition(self):
		install_active_fields()

		field = frappe.get_meta("Item").get_field("item_condition")
		self.assertEqual(field.options, "New\nRefurbished\nSecond-hand")
		self.assertEqual(field.default, "New")


GROUP_FIELDS = ("exclude_from_google_shopping", "google_product_category")


def keep_group_values(test):
	"""What the categories hold in the old shop's two fields comes back after the test: the site may be a shared one."""
	present = [name for name in GROUP_FIELDS if frappe.get_meta("Item Group").has_field(name)]
	if present:
		rows = frappe.get_all("Item Group", fields=["name", *present], limit_page_length=0)
		test.addCleanup(put_group_values_back, rows, present)


def put_group_values_back(rows, present):
	for row in rows:
		values = {name: row[name] for name in present if row[name]}
		if values:
			frappe.db.set_value("Item Group", row.name, values, update_modified=False)


class TestTheGroupFieldsOfTheOldShop(IntegrationTestCase):
	def setUp(self):
		keep_group_values(self)
		for name in GROUP_FIELDS:
			keep_field(self, "Item Group", name)
			drop_field("Item Group", name)

	def tearDown(self):
		for name in GROUP_FIELDS:
			drop_field("Item Group", name)
		install_fields("google_feed")

	def test_a_site_that_never_had_the_old_shop_gets_the_two_fields_under_the_same_names(self):
		install_fields("google_feed")

		meta = frappe.get_meta("Item Group")
		self.assertEqual(meta.get_field("exclude_from_google_shopping").fieldtype, "Check")
		self.assertEqual(meta.get_field("google_product_category").fieldtype, "Data")
		self.assertTrue(is_ours("Item Group", "google_product_category"))

	def test_the_fields_the_old_shop_made_are_left_with_what_they_hold(self):
		create_custom_fields(
			{
				"Item Group": [
					{"fieldname": "google_product_category", "fieldtype": "Data", "label": "Category"}
				]
			}
		)
		group = frappe.get_all("Item Group", limit=1, pluck="name")[0]
		frappe.db.set_value("Item Group", group, "google_product_category", "Apparel & Accessories")

		install_fields("google_feed")

		self.assertFalse(is_ours("Item Group", "google_product_category"))
		self.assertEqual(frappe.get_meta("Item Group").get_field("google_product_category").label, "Category")
		self.assertEqual(
			frappe.db.get_value("Item Group", group, "google_product_category"), "Apparel & Accessories"
		)

	def test_the_two_fields_stay_when_the_part_is_taken_away_from_a_site_that_got_them_from_the_old_shop(
		self,
	):
		create_custom_fields(
			{"Item Group": [{"fieldname": "exclude_from_google_shopping", "fieldtype": "Check"}]}
		)

		install_fields("google_feed")
		remove_fields("google_feed")

		self.assertTrue(has_custom_field("Item Group", "exclude_from_google_shopping"))


# //// Neoffice — what the webshop's installation gave a site, and Commera or the theme's screens still read.
READ_WITHOUT_THE_WEBSHOP = {
	"Item Group": {"show_in_website": "Check", "weightage": "Int"},
	"Brand": {"seo_title": "Data", "seo_description": "Small Text"},
	"Payment Gateway Account": {
		"checkout_title": "Data",
		"checkout_description": "Small Text",
		"logo": "Attach Image",
	},
}


class TestTheFieldsTheOldShopInstalled(IntegrationTestCase):
	"""A site that never had the webshop gets every field of its installation that is still read."""

	def test_commera_makes_them_itself(self):
		made = {
			doctype: {field["fieldname"]: field["fieldtype"] for field in fields}
			for doctype, fields in get_fields().items()
		}
		for doctype, fields in READ_WITHOUT_THE_WEBSHOP.items():
			for fieldname, fieldtype in fields.items():
				with self.subTest(doctype=doctype, fieldname=fieldname):
					self.assertEqual(made.get(doctype, {}).get(fieldname), fieldtype)

	def test_the_site_of_the_tests_has_them(self):
		for doctype, fields in READ_WITHOUT_THE_WEBSHOP.items():
			for fieldname, fieldtype in fields.items():
				with self.subTest(doctype=doctype, fieldname=fieldname):
					field = frappe.get_meta(doctype).get_field(fieldname)
					self.assertEqual(field and field.fieldtype, fieldtype)
					self.assertTrue(frappe.db.has_column(doctype, fieldname))


class TestTheSwitchHidesNoCategory(IntegrationTestCase):
	"""The switch « on the shop » is off by default: the categories a shop already shows are switched on when it
	comes, and never again."""

	def install(self, *, had_the_column):
		with (
			patch.object(catalog_fields, "create_custom_fields") as create,
			patch.object(catalog_fields, "is_someone_elses", return_value=False),
			patch.object(frappe.db, "exists", return_value=True),
			patch.object(frappe.db, "has_column", return_value=had_the_column),
			patch.object(frappe.db, "set_value") as write,
		):
			install_fields("category_switch")
		self.assertTrue(create.called)
		return write

	def test_the_categories_already_there_stay_on_the_shop(self):
		write = self.install(had_the_column=False)

		self.assertEqual(write.call_count, 1)
		self.assertEqual(write.call_args.args[0], "Item Group")
		self.assertEqual(write.call_args.args[2:], ("show_in_website", 1))

	def test_a_category_the_merchant_hid_stays_hidden_at_the_next_migrate(self):
		self.assertFalse(self.install(had_the_column=True).called)
