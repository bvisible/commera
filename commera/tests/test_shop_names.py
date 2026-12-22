# //// Neoffice — added file (no upstream equivalent). The shops that methods, options, listings and carts name.
"""A payment method or a delivery option reserved for a shop names it as text. The shop is a Website Profile of the theme,
which can be renamed and deleted: the rows follow the rename, and a shop that is named cannot be deleted."""

import frappe
from frappe.tests import IntegrationTestCase

from commera import shop_names
from commera.commera_b2b.method_rules import SHOPS_FIELD, replace_rows

ACCOUNT_SETTINGS = "On Account Payment Settings"
TRANSFER_SETTINGS = "Transfer Before Shipping Payment Settings"
OLD, NEW = "ZZ Old Shop", "ZZ New Shop"
LISTING_PARENT = "ZZ Shop Names Variant"


def shops_of(settings_doctype: str) -> list[str]:
	"""What the shop reads: the cached settings, as `is_offered` takes them."""
	return [row.website_profile for row in frappe.get_cached_doc(settings_doctype).get(SHOPS_FIELD) or []]


def name_shops(settings_doctype: str, *names: str):
	replace_rows(settings_doctype, SHOPS_FIELD, "Commera Shop Link", "website_profile", list(names))
	frappe.clear_document_cache(settings_doctype, settings_doctype)


def make_cart(user: str, shop: str) -> str:
	name = frappe.generate_hash(length=10)
	frappe.get_doc({"doctype": "Commera Cart", "name": name, "user": user, "shop": shop}).db_insert()
	return name


def make_listing(shop: str) -> str:
	name = frappe.generate_hash(length=10)
	frappe.get_doc(
		{
			"doctype": "Commera Shop Listing",
			"name": name,
			"idx": 1,
			"parent": LISTING_PARENT,
			"parenttype": "Style Attribute Variant",
			"parentfield": "custom_shops",
			"shop": shop,
		}
	).db_insert()
	return name


def shop_of(doctype: str, name: str) -> str | None:
	return frappe.db.get_value(doctype, name, "shop")


class TestShopNames(IntegrationTestCase):
	def setUp(self):
		self.clear()
		self.addCleanup(self.clear)

	def clear(self):
		for settings_doctype in (ACCOUNT_SETTINGS, TRANSFER_SETTINGS):
			frappe.db.delete("Commera Shop Link", {"parent": settings_doctype})
			frappe.clear_document_cache(settings_doctype, settings_doctype)
		frappe.db.delete("Commera Shop Listing", {"parent": LISTING_PARENT})
		frappe.db.delete("Commera Cart", {"shop": ("in", (OLD, NEW))})

	def rename(self, merge: bool = False):
		shop_names.follow_the_rename(frappe._dict(name=NEW), "after_rename", OLD, NEW, merge)

	def test_a_renamed_shop_keeps_the_methods_that_were_reserved_for_it(self):
		name_shops(ACCOUNT_SETTINGS, OLD)
		name_shops(TRANSFER_SETTINGS, OLD, "ZZ Other Shop")
		# Both settings are cached with the old name: the rename has to drop them, or the method stays reserved for OLD.
		self.assertEqual(shops_of(ACCOUNT_SETTINGS), [OLD])
		self.assertEqual(shops_of(TRANSFER_SETTINGS), [OLD, "ZZ Other Shop"])

		self.rename()

		self.assertEqual(shops_of(ACCOUNT_SETTINGS), [NEW])
		self.assertEqual(shops_of(TRANSFER_SETTINGS), [NEW, "ZZ Other Shop"])

	def test_a_renamed_shop_keeps_its_listings_and_its_shoppers_carts(self):
		listing, cart = make_listing(OLD), make_cart("Administrator", OLD)
		other_listing = make_listing("ZZ Other Shop")

		self.rename()

		self.assertEqual(shop_of("Commera Shop Listing", listing), NEW)
		self.assertEqual(shop_of("Commera Cart", cart), NEW)
		self.assertEqual(shop_of("Commera Shop Listing", other_listing), "ZZ Other Shop")

	def test_a_rename_does_not_change_the_shops_that_were_not_renamed(self):
		name_shops(ACCOUNT_SETTINGS, "ZZ Other Shop")

		self.rename()

		self.assertEqual(shops_of(ACCOUNT_SETTINGS), ["ZZ Other Shop"])

	def test_a_merge_names_the_surviving_shop_once_and_keeps_the_cart_it_already_had(self):
		name_shops(ACCOUNT_SETTINGS, OLD, NEW)
		self.assertEqual(shops_of(ACCOUNT_SETTINGS), [OLD, NEW])
		kept, merged = make_cart("Administrator", NEW), make_cart("Administrator", OLD)
		guest = make_cart(None, OLD)

		self.rename(merge=True)

		self.assertEqual(shops_of(ACCOUNT_SETTINGS), [NEW])
		self.assertEqual(shop_of("Commera Cart", kept), NEW)
		self.assertEqual(shop_of("Commera Cart", merged), OLD, "one cart a shopper in the surviving shop")
		self.assertEqual(shop_of("Commera Cart", guest), NEW)

	def test_a_shop_a_method_or_an_option_names_cannot_be_deleted(self):
		name_shops(ACCOUNT_SETTINGS, OLD)

		with self.assertRaises(frappe.LinkExistsError) as raised:
			shop_names.refuse_while_cited(frappe._dict(name=OLD))

		self.assertIn(ACCOUNT_SETTINGS, str(raised.exception))
		self.assertEqual(
			shops_of(ACCOUNT_SETTINGS), [OLD], "the row stays: a method without a shop is public"
		)

	def test_a_shop_nothing_names_is_deleted_as_before(self):
		name_shops(ACCOUNT_SETTINGS, "ZZ Other Shop")
		make_cart("Administrator", OLD)

		shop_names.refuse_while_cited(frappe._dict(name=OLD))

	def test_the_theme_shop_calls_both_on_its_rename_and_its_deletion(self):
		hooks = frappe.get_hooks("doc_events").get("Website Profile") or {}

		self.assertIn("commera.shop_names.follow_the_rename", hooks.get("after_rename") or [])
		self.assertIn("commera.shop_names.refuse_while_cited", hooks.get("on_trash") or [])

	def theme_shop(self):
		"""A shop of the theme that is only built, never saved: Frappe runs its events with the signature it gives them."""
		if not frappe.db.exists("DocType", "Website Profile"):
			self.skipTest("This site has no Website Profile: the theme is not installed.")
		return frappe.get_doc({"doctype": "Website Profile", "name": NEW, "title": NEW})

	def test_frappe_hands_the_rename_to_commera_with_the_old_and_the_new_name(self):
		name_shops(ACCOUNT_SETTINGS, OLD)
		self.assertEqual(shops_of(ACCOUNT_SETTINGS), [OLD])
		shop = self.theme_shop()

		shop.run_method("after_rename", OLD, NEW, False)

		self.assertEqual(shops_of(ACCOUNT_SETTINGS), [NEW])

	def test_frappe_asks_commera_before_it_deletes_a_shop(self):
		name_shops(ACCOUNT_SETTINGS, NEW)

		with self.assertRaises(frappe.LinkExistsError):
			self.theme_shop().run_method("on_trash")
