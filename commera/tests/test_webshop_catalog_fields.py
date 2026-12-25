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

		self.assertTrue(has_custom_field("Commera Settings", "custom_allow_items_not_in_stock"))

	def test_installing_twice_changes_nothing(self):
		install_fields("backorder")
		install_fields("backorder")

		made = {"dt": "Commera Settings", "fieldname": "custom_allow_items_not_in_stock"}
		self.assertEqual(frappe.db.count("Custom Field", made), 1)

	def test_removing_a_part_takes_its_fields_away(self):
		install_fields("backorder")
		remove_fields("backorder")

		self.assertFalse(has_custom_field("Commera Settings", "custom_allow_items_not_in_stock"))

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


class TestATypeThatPointsNowhereGetsNoField(IntegrationTestCase):
	"""ERPNext's Payment Gateway Account links to the Payments app: without it, any new field on the account was refused,
	and the shop could not be installed."""

	def install_without(self, missing):
		exists = frappe.db.exists

		def there(doctype, name=None, *args, **kwargs):
			return None if (doctype, name) == ("DocType", missing) else exists(doctype, name, *args, **kwargs)

		with (
			patch.object(catalog_fields, "create_custom_fields") as create,
			patch.object(frappe.db, "exists", side_effect=there),
		):
			install_fields("payment_tiles", "brand_page")
		return create.call_args.args[0]

	def test_the_other_types_still_get_theirs(self):
		made = self.install_without("Payment Gateway")

		self.assertNotIn("Payment Gateway Account", made)
		self.assertIn("Brand", made)

	def test_with_the_payments_app_the_account_gets_them(self):
		self.assertIn("Payment Gateway Account", self.install_without("No Such Type"))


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
