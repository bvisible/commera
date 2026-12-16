# //// Neoffice — added file (no upstream equivalent)
"""A theme's own default text reads in the language of the page; a text the merchant wrote stays as written."""

import frappe
from frappe.tests import IntegrationTestCase
from markupsafe import escape

from commera.shop_themes.sections import get_setting_value

TITLE = {"id": "title", "type": "text", "default": "Theme default heading"}


class TestThemeDefaultTexts(IntegrationTestCase):
	def setUp(self):
		filters = {"language": "fr", "source_text": TITLE["default"]}
		if not frappe.db.exists("Translation", filters):
			row = {"doctype": "Translation", **filters, "translated_text": "Titre du thème"}
			frappe.get_doc(row).insert(ignore_permissions=True)
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		frappe.local.lang = "fr"

	def test_a_default_left_as_it_is_reads_in_the_page_language(self):
		self.assertEqual(get_setting_value(TITLE, TITLE["default"], None), escape("Titre du thème"))

	def test_a_text_the_merchant_wrote_stays_as_written(self):
		self.assertEqual(get_setting_value(TITLE, "Our own & only", None), escape("Our own & only"))
