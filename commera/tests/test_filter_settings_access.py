# //// Neoffice — added file (no upstream equivalent)
"""Who may change the two settings that place the shop's filters ("Filters Layout", "Filters Shown"),
and what the list of filters does with whatever a merchant types into a free text box."""

import os

import frappe
from frappe.core.doctype.user_permission.test_user_permission import create_user

try:
	from frappe.tests.roles import as_role
except ImportError:  # a frappe without the persona helper: the role tests are skipped
	as_role = None

from commera import neoffice_settings
from commera.api.admin import settings as settings_api
from commera.platform.roles import COMMERA_ADMIN, add_commera_roles
from commera.tests.test_filter_layout import EVERY_FILTER, set_shown_filters
from commera.tests.webshop_catalog_support import IsolatedOnboarding
from commera.webshop_catalog import filter_layout
from commera.webshop_catalog.fields import install_fields

SHOP_OWNER = "filter-settings-shop-owner@example.com"


class TestFilterSettingsAccess(IsolatedOnboarding):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		install_fields("listing")
		frappe.db.commit()

	def setUp(self):
		super().setUp()
		self.addCleanup(set_shown_filters, "")
		if as_role is None:
			self.skipTest("this frappe has no as_role")

	def test_a_visitor_reads_and_changes_neither_setting(self):
		with as_role("Guest"):
			self.assertFalse(frappe.has_permission("Commera Settings", "read"))
			self.assertFalse(frappe.has_permission("Commera Settings", "write"))
			with self.assertRaises(frappe.PermissionError):
				frappe.get_doc("Commera Settings").check_permission("write")

	def test_a_seller_cannot_change_how_the_shop_shows_its_filters(self):
		with as_role("sales_user"):
			self.assertFalse(frappe.has_permission("Commera Settings", "write"))
			with self.assertRaises(frappe.PermissionError):
				frappe.get_doc("Commera Settings").check_permission("write")


class TestTheShopOwnerSetsAndFindsTheFilters(IsolatedOnboarding):
	"""The role made for the owner of the shop is enough to set how the shop shows its lists, the screen says
	the choices in the owner's language, and the gear of the website space leads there."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		install_fields("listing")
		frappe.db.commit()

	def make_shop_owner(self):
		"""A site made new: the role's row on Commera Settings is the one add_commera_roles writes."""
		frappe.db.delete("Custom DocPerm", {"parent": "Commera Settings", "role": COMMERA_ADMIN})
		add_commera_roles()
		create_user(SHOP_OWNER, COMMERA_ADMIN)
		frappe.clear_cache(user=SHOP_OWNER)

	def test_a_commera_admin_alone_saves_how_the_shop_shows_its_filters(self):
		if as_role is None:
			self.skipTest("this frappe has no as_role")
		self.make_shop_owner()
		self.assertEqual(
			sorted(set(frappe.get_roles(SHOP_OWNER)) & {"System Manager", "Website Manager"}), []
		)

		with as_role(SHOP_OWNER):
			saved = settings_api.save_advanced_settings(
				custom_filters_layout="Filters on the side", custom_shown_filters="Price\nBrand"
			)

		self.assertEqual(saved["custom_filters_layout"], "Filters on the side")
		self.assertEqual(saved["custom_shown_filters"], "Price\nBrand")

	def test_the_shop_owner_gets_no_wider_right_on_the_settings_than_to_write_them(self):
		self.make_shop_owner()

		for ptype in ("create", "delete", "submit", "cancel"):
			self.assertFalse(frappe.has_permission("Commera Settings", ptype, user=SHOP_OWNER), ptype)

	def test_the_advanced_tab_says_the_choices_of_a_list_in_the_language_of_the_reader(self):
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		frappe.local.lang = "fr"

		groups = settings_api.get_advanced_settings()["groups"]

		field = next(f for g in groups for f in g["fields"] if f["fieldname"] == "custom_filters_layout")
		self.assertEqual(field["options"].split("\n"), list(filter_layout.LAYOUT_OPTIONS))
		self.assertEqual(
			field["option_labels"],
			{
				"Filters on top": "Filtres en haut",
				"Filters on the side and on top": "Filtres sur le côté et en haut",
				"Filters on the side": "Filtres sur le côté",
				"Filters in a drawer": "Filtres dans un tiroir",
			},
		)

	def test_the_gear_of_the_website_space_leads_to_the_settings_of_the_product_list(self):
		for doctype in ("Website Profile", "Website Item"):
			with self.subTest(doctype=doctype):
				sections = neoffice_settings.document_settings_sections(doctype)

				self.assertEqual([section["key"] for section in sections], ["shop_product_list"])
				action = sections[0]["actions"][0]
				self.assertEqual(action["kind"], "open")
				self.assertTrue(
					os.path.exists(
						frappe.get_app_path("commera", "public", "js", "neoffice_shop_settings.js")
					)
				)
				self.assertEqual(action["script"], "/assets/commera/js/neoffice_shop_settings.js")

	def test_the_gear_offers_nothing_on_another_kind_of_document_nor_to_a_visitor(self):
		self.assertEqual(neoffice_settings.document_settings_sections("Sales Invoice"), [])
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user("Guest")

		self.assertEqual(neoffice_settings.document_settings_sections("Website Profile"), [])

	def test_the_theme_reads_the_gear_through_the_hook_the_app_declares(self):
		self.assertIn(
			"commera.neoffice_settings.document_settings_sections",
			frappe.get_hooks("neoffice_document_settings_sections"),
		)

	def test_the_script_of_the_gear_opens_the_settings_of_the_shop_on_its_page(self):
		path = frappe.get_app_path("commera", "public", "js", "neoffice_shop_settings.js")
		with open(path, encoding="utf-8") as script:
			text = script.read()

		for door, address in (
			("open_product_list_settings", "/commera/settings/advanced"),
			("open_shop_themes", "/commera/storefront/theme"),
		):
			self.assertIn(door, text)
			self.assertIn(address, text)


class TestFiltersShownWhateverIsTyped(IsolatedOnboarding):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		install_fields("listing")
		frappe.db.commit()

	def setUp(self):
		super().setUp()
		self.addCleanup(set_shown_filters, "")

	def test_commas_semicolons_and_new_lines_all_separate_filters(self):
		set_shown_filters("Prix, Marque; Taille\ntaille\nTAILLE")

		self.assertEqual(filter_layout.get_shown_filters(), ["price", "brands", "sizes"])

	def test_markup_a_very_long_line_and_an_emoji_are_unknown_words_not_errors(self):
		junk = ["<script>alert(1)</script>", "x" * 400, "😀 Prix", "{{ 7*7 }}", "Marque'; DROP TABLE x;--"]
		set_shown_filters("\n".join(junk))

		self.assertEqual(filter_layout.get_shown_filters(), EVERY_FILTER)

	def test_only_blanks_shows_every_filter(self):
		set_shown_filters("  \n\t\n ")

		self.assertEqual(filter_layout.get_shown_filters(), EVERY_FILTER)

	def test_a_known_word_among_junk_is_kept_in_its_place(self):
		set_shown_filters("???\nGrösse\n😀\nPreis")

		self.assertEqual(filter_layout.get_shown_filters(), ["sizes", "price"])
