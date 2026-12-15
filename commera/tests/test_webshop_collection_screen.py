# //// Neoffice — added file (no upstream equivalent)

# A merchant (Commera Admin, never System Manager) keeps the shop's collections, and chooses a collection's
# slideshow and its place on the categories page from the dashboard.

import frappe
from frappe.core.doctype.user_permission.test_user_permission import create_user

from commera.api.admin import catalog as catalog_admin
from commera.api.admin import collection_listing
from commera.tests.test_webshop_listing import SLIDES, ListingPageCase, make_slideshow

MERCHANT = "listing-merchant@example.com"
COLLECTION = "Commera Collection"


class CollectionScreenCase(ListingPageCase):
	def setUp(self):
		super().setUp()
		create_user(MERCHANT, "Commera Admin")
		self.collection = self.make_collection("Screen", [self.configurator])
		self.addCleanup(frappe.set_user, "Administrator")


class TestMerchantCollections(CollectionScreenCase):
	def test_a_merchant_creates_renames_and_deletes_a_collection(self):
		frappe.set_user(MERCHANT)

		created = catalog_admin.create_collection(f"Merchant {self.suffix}")
		catalog_admin.rename_collection(created["name"], f"Renamed {self.suffix}")
		title = frappe.db.get_value(COLLECTION, created["name"], "title")
		catalog_admin.delete_collection(created["name"])

		self.assertEqual(title, f"Renamed {self.suffix}")
		self.assertFalse(frappe.db.exists(COLLECTION, created["name"]))


class TestCollectionChoices(CollectionScreenCase):
	def test_a_merchant_chooses_and_clears_both(self):
		slideshow = make_slideshow(self.suffix, SLIDES)
		frappe.set_user(MERCHANT)

		offered = collection_listing.get_settings(self.collection.name)
		saved = collection_listing.save_settings(
			self.collection.name, slideshow=slideshow, listing_group="Category"
		)
		cleared = collection_listing.save_settings(self.collection.name, slideshow="")

		self.assertEqual((offered["slideshow"], offered["listing_group"]), ("", ""))
		self.assertIn(slideshow, offered["slideshows"])
		self.assertEqual((saved["slideshow"], saved["listing_group"]), (slideshow, "Category"))
		# Only what was sent changes.
		self.assertEqual((cleared["slideshow"], cleared["listing_group"]), ("", "Category"))

	def test_a_shopper_can_neither_read_nor_change_them(self):
		frappe.set_user("Guest")

		with self.assertRaises(frappe.PermissionError):
			collection_listing.get_settings(self.collection.name)
		with self.assertRaises(frappe.PermissionError):
			collection_listing.save_settings(self.collection.name, listing_group="Category")
