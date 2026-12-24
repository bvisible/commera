# //// Neoffice — added file (no upstream equivalent)

# The labels and descriptions of the webshop parts' custom fields are read by the merchant on the desk: the
# extractor yields them and the POT holds them, so the translators get them.

import io

from babel.messages.pofile import read_po
from frappe.tests import IntegrationTestCase

from commera.localization.gettext_extractors import extract_field_labels
from commera.localization.neo_untranslated import POT_FILE
from commera.webshop_catalog import fields


def field_texts() -> set[str]:
	return {
		definition[key]
		for by_doctype in fields.FIELDS.values()
		for definitions in by_doctype.values()
		for definition in definitions
		for key in ("label", "description")
		if definition.get(key)
	}


class TestFieldLabels(IntegrationTestCase):
	def test_the_extractor_yields_every_label_and_description(self):
		with open(fields.__file__, "rb") as source:
			content = io.BytesIO(source.read())
		content.name = fields.__file__

		found = {
			message for _line, _function, message, _comments in extract_field_labels(content, [], [], {})
		}

		self.assertEqual(sorted(field_texts() - found), [])

	def test_the_pot_holds_every_label_and_description(self):
		with open(POT_FILE, "rb") as pot:
			known = {message.id for message in read_po(pot)}

		self.assertEqual(
			sorted(field_texts() - known),
			[],
			"Run `bench generate-pot-file --app commera` and translate the new strings.",
		)
