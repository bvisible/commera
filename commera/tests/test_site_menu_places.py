# //// Neoffice — added file (no upstream equivalent)
"""The shop's two menu places on a bench whose Builder has no site menus (the Builder upstream)."""

from contextlib import contextmanager
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.api.admin.theme import build_menu_group, save_menu_slots
from commera.commera_ecommerce.doctype.commera_menu import site_menus
from commera.commera_ecommerce.doctype.commera_menu.commera_menu import (
	FOOTER,
	HEADER,
	MENU_DOCTYPE,
	SLOT_FIELDS,
	THEME_SETTINGS,
	create_menu,
)
from commera.commera_ecommerce.doctype.commera_menu.legacy_menus import add_default_menus
from commera.commera_ecommerce.doctype.commera_menu.menu_links import clear_menu_tree_cache


class TestShopMenuPlaces(IntegrationTestCase):
	def setUp(self):
		self.tag = frappe.generate_hash(length=6)
		frappe.db.savepoint("shop_menu_places")
		self.addCleanup(self.put_everything_back)

	def put_everything_back(self):
		frappe.db.rollback(save_point="shop_menu_places")
		# the meta and the settings are cached outside the transaction
		frappe.clear_cache(doctype=THEME_SETTINGS)
		frappe.clear_document_cache(THEME_SETTINGS, THEME_SETTINGS)
		clear_menu_tree_cache()

	@contextmanager
	def without_site_menus(self):
		"""This bench as the Builder upstream leaves it: its places pointed again, as an install or a migrate does."""
		# a bench without site menus never put one in a place: what an install on ours left there is put aside
		frappe.db.set_single_value(THEME_SETTINGS, {"header_menu": None, "footer_menu": None})
		frappe.clear_document_cache(THEME_SETTINGS, THEME_SETTINGS)
		with patch.object(site_menus, "has_site_menus", return_value=False):
			site_menus.point_places_at_menus()
			yield

	def places(self):
		meta = frappe.get_meta(THEME_SETTINGS, cached=False)
		return {field: meta.get_field(field).options for field in SLOT_FIELDS.values()}

	def test_the_places_link_to_the_shops_menus_where_the_builder_has_no_site_menus(self):
		with self.without_site_menus():
			self.assertEqual(self.places(), {"header_menu": MENU_DOCTYPE, "footer_menu": MENU_DOCTYPE})

		site_menus.point_places_at_menus()
		expected = "Site Menu" if frappe.db.exists("DocType", "Site Menu") else MENU_DOCTYPE
		self.assertEqual(self.places(), {"header_menu": expected, "footer_menu": expected})

	def test_a_menu_of_the_shop_stays_in_its_place_and_the_settings_still_save(self):
		with self.without_site_menus():
			menu = create_menu(f"Places {self.tag}", HEADER).name
			frappe.db.set_single_value(THEME_SETTINGS, "header_menu", menu)
			frappe.clear_document_cache(THEME_SETTINGS, THEME_SETTINGS)
			frappe.get_doc(THEME_SETTINGS).save()

			self.assertEqual(frappe.db.get_single_value(THEME_SETTINGS, "header_menu"), menu)

	def test_the_theme_screen_offers_the_shops_menus_each_to_its_place(self):
		header = create_menu(f"Places header {self.tag}", HEADER).name
		footer = create_menu(f"Places footer {self.tag}", FOOTER).name

		with self.without_site_menus():
			offered = {field["fieldname"]: field["option_labels"] for field in build_menu_group()["fields"]}

		self.assertIn(header, offered["header_menu"])
		self.assertNotIn(footer, offered["header_menu"])
		self.assertIn(footer, offered["footer_menu"])
		self.assertNotIn(header, offered["footer_menu"])

	def test_a_place_takes_a_menu_of_its_own_type_only(self):
		header = create_menu(f"Places header {self.tag}", HEADER).name

		with self.without_site_menus():
			self.assertTrue(site_menus.is_site_menu(header, HEADER))
			self.assertFalse(site_menus.is_site_menu(header, FOOTER))
			self.assertFalse(site_menus.is_site_menu(f"No such menu {self.tag}", HEADER))
			save_menu_slots({"header_menu": header})
			self.assertEqual(frappe.db.get_single_value(THEME_SETTINGS, "header_menu"), header)
			with self.assertRaises(frappe.ValidationError):
				save_menu_slots({"footer_menu": header})

	def test_a_menu_of_a_site_is_offered_with_the_name_of_its_site(self):
		rows = [
			frappe._dict(name="a", title="Main menu", website_profile="Shop site"),
			frappe._dict(name="b", title="Main menu", website_profile=None),
		]
		with (
			patch.object(site_menus, "has_site_menus", return_value=True),
			patch.object(site_menus.frappe, "get_all", return_value=rows),
		):
			offered = {menu.name: menu.title for menu in site_menus.site_menus("Header")}

		self.assertEqual(offered, {"a": "Main menu (Shop site)", "b": "Main menu"})

	def test_the_default_menus_take_the_places_where_there_are_no_site_menus(self):
		frappe.db.set_single_value(THEME_SETTINGS, {"header_menu": None, "footer_menu": None})
		frappe.clear_document_cache(THEME_SETTINGS, THEME_SETTINGS)

		with self.without_site_menus():
			add_default_menus()

		for field in SLOT_FIELDS.values():
			with self.subTest(field=field):
				place = frappe.db.get_single_value(THEME_SETTINGS, field)
				self.assertTrue(frappe.db.exists(MENU_DOCTYPE, place), place)

	def test_the_header_place_says_the_sites_own_header_comes_first(self):
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		frappe.local.lang = "en"

		fields = {field["fieldname"]: field for field in build_menu_group()["fields"]}

		self.assertIn("no header of its own", fields["header_menu"]["description"])
		self.assertNotIn("no header of its own", fields["footer_menu"]["description"])
