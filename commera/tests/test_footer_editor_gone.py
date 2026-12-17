# //// Neoffice — added file (no upstream equivalent): what the footer editor's removal leaves, and what it keeps.
"""The footer editor of the shop settings is gone, the site editor holds the footer; its documents stay for the update that copies them."""

import json
from pathlib import Path

import frappe
from frappe.tests import IntegrationTestCase

from commera import hooks
from commera.commera_ecommerce.doctype.commera_menu import legacy_menus

PACKAGE = Path(__file__).resolve().parent.parent
SETTINGS = PACKAGE / "commera_ecommerce/doctype/commera_settings/commera_settings.json"
SPACES = ("sidebar", "workspace")


class TestFooterEditorGone(IntegrationTestCase):
	def test_the_settings_form_loads_no_footer_editor_script(self):
		self.assertNotIn("footer_manager", json.dumps(hooks.doctype_js))
		self.assertFalse((PACKAGE / "public/js/extends/footer_manager.js").exists())

	def test_the_editor_calls_of_the_settings_are_gone(self):
		self.assertFalse(
			(PACKAGE / "commera_ecommerce/doctype/commera_settings/footer/footer_preview.py").exists()
		)

	def test_the_settings_has_no_footer_editor_field(self):
		fields = {field["fieldname"] for field in json.loads(SETTINGS.read_text())["fields"]}

		self.assertNotIn("footer_editor", fields)
		# the hidden table stays: the update that copies the old columns into the site's menus reads it
		self.assertIn("footer_sections", fields)

	def test_no_space_offers_the_old_footer_sections(self):
		for kind in SPACES:
			path = PACKAGE / f"commera_ecommerce/{kind}/commera_ecommerce/commera_ecommerce.json"
			self.assertNotIn("Footer Section Config", path.read_text(), kind)

	def test_the_old_documents_stay_for_the_update_that_copies_them(self):
		self.assertEqual(legacy_menus.SECTION, "Footer Section Config")
		self.assertTrue(frappe.db.exists("DocType", legacy_menus.SECTION))
