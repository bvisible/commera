# //// Neoffice — added file (no upstream equivalent)
"""Who may change the two settings that place the shop's filters ("Filters Layout", "Filters Shown"),
and what the list of filters does with whatever a merchant types into a free text box."""

import frappe

try:
	from frappe.tests.roles import as_role
except ImportError:  # a frappe without the persona helper: the role tests are skipped
	as_role = None

from commera.tests.test_filter_layout import EVERY_FILTER, set_shown_filters
from commera.tests.webshop_catalog_support import IsolatedOnboarding
from commera.webshop_catalog import filter_layout
from commera.webshop_catalog.fields import install_fields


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
