# //// Neoffice — added file (no upstream equivalent)
"""The theme editor speaks the reader's language: the section schemas, the theme settings built from docfields, and
the check of missing translations, which reads the words written in the schemas."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.api.admin import docfields, theme_layout
from commera.localization.untranslated import get_messages


def said(text, *args, **kwargs):
	return f"said:{text}"


class TestThemeEditorLabels(IntegrationTestCase):
	def test_a_section_schema_is_said_in_the_readers_language(self):
		block = {"name": "Menu columns", "settings": [{"id": "menu", "label": "Menu", "info": "Pick one"}]}
		schema = {
			"name": "Footer",
			"category": "Footer",
			"settings": [{"id": "copyright", "label": "Copyright text"}],
			"blocks": {"menu": block},
		}

		with patch.object(theme_layout, "_", said):
			translated = theme_layout.translate_schema(schema)

		self.assertEqual(translated["name"], "said:Footer")
		self.assertEqual(translated["category"], "said:Footer")
		self.assertEqual(translated["settings"][0], {"id": "copyright", "label": "said:Copyright text"})
		menu = translated["blocks"]["menu"]
		self.assertEqual(menu["name"], "said:Menu columns")
		self.assertEqual(menu["settings"][0]["info"], "said:Pick one")
		# The schema read from the theme's file is cached: it keeps its own words.
		self.assertEqual(block["name"], "Menu columns")

	def test_a_settings_field_is_said_in_the_readers_language(self):
		docfield = frappe._dict(
			fieldname="x",
			label="Primary color",
			fieldtype="Data",
			options=None,
			description="Buttons",
			reqd=0,
		)

		with patch.object(docfields, "_", said):
			field = docfields.build_field(docfield, frappe._dict())

		self.assertEqual((field["label"], field["description"]), ("said:Primary color", "said:Buttons"))

	def test_the_choices_of_a_settings_list_are_said_and_keep_their_value(self):
		docfield = frappe._dict(
			fieldname="corners",
			label="Corners",
			fieldtype="Select",
			options="Square\nDefault",
			description=None,
			reqd=0,
		)

		with patch.object(docfields, "_", said):
			field = docfields.build_field(docfield, frappe._dict())

		self.assertEqual(field["options"], "Square\nDefault")
		self.assertEqual(field["option_labels"], {"Square": "said:Square", "Default": "said:Default"})

	def test_the_words_of_the_section_schemas_are_checked_for_missing_translations(self):
		texts = {message.text for message in get_messages()}

		self.assertLessEqual(
			{"Show reviews", "Thumbnail position", "Menu columns", "Main menu", "Search"}, texts
		)
