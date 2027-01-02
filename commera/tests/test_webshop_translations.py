# //// Neoffice — added file (no upstream equivalent)

# The labels, descriptions and choices of our custom fields are read by the merchant on the desk, on an invoice, an order, a
# customer: the extractor yields them and the POT holds them, so the translators get them. Each module that defines fields is
# named in babel_extractors.csv: five were not, and a hundred labels stood in English on French documents (01.01.2027).

import io
from pathlib import Path

import frappe
from babel.messages.pofile import read_po
from frappe.tests import IntegrationTestCase

from commera.localization.gettext_extractors import extract_field_labels, field_words
from commera.localization.neo_untranslated import LOCALE_DIR, POT_FILE, get_left_empty
from commera.setup.customizations import MODULES
from commera.webshop_catalog import fields

EXTRACTORS_FILE = Path(frappe.get_app_source_path("commera"), "babel_extractors.csv")


class TestFieldLabels(IntegrationTestCase):
	def test_the_extractor_yields_every_word_of_a_field(self):
		declared = EXTRACTORS_FILE.read_text()
		for module in (*MODULES, fields):
			with self.subTest(module.__name__):
				path = Path(module.__file__)
				content = io.BytesIO(path.read_bytes())
				content.name = str(path)
				found = {
					message
					for _line, _function, message, _comments in extract_field_labels(content, [], [], {})
				}

				self.assertEqual(sorted(field_words(module) - found), [])
				self.assertGreater(len(found), 0)
				self.assertIn(f"{module.__name__.replace('.', '/')}.py,", declared)

	def test_a_label_made_in_a_loop_and_the_choices_of_a_list_are_words(self):
		words = set().union(*(field_words(module) for module in MODULES))

		self.assertLessEqual({"Billing Address Asked For", "Paid By Gift Card", "Out For Delivery"}, words)

	def test_the_pot_holds_every_word_of_a_field_and_french_says_it(self):
		with open(POT_FILE, "rb") as pot:
			known = {message.id for message in read_po(pot)}
		with open(LOCALE_DIR / "fr.po", "rb") as po:
			french = {message.id for message in read_po(po) if message.string and not message.context}
		texts = set().union(*(field_words(module) for module in (*MODULES, fields)))

		self.assertEqual(
			sorted(texts - known),
			[],
			"Run `bench generate-pot-file --app commera` and translate the new strings.",
		)
		self.assertEqual(sorted(texts - french - get_left_empty("fr")), [])

	def test_the_tracking_of_a_document_is_said_under_its_name(self):
		"""The bare word is left empty, for the other apps: the section stood in English on an order (02.01.2027)."""
		with open(LOCALE_DIR / "fr.po", "rb") as po:
			french = {(message.id, message.context) for message in read_po(po) if message.string}
		documents = {
			doctype
			for module in MODULES
			for by_doctype in (
				module.FIELDS.values() if hasattr(module, "FIELDS") else [module.CUSTOM_FIELDS]
			)
			for doctypes, fields_of_it in by_doctype.items()
			for doctype in ([doctypes] if isinstance(doctypes, str) else doctypes)
			for field in fields_of_it
			if field.get("label") == "Tracking" and not field.get("hidden")
		}

		self.assertIn("Shipment", documents)
		self.assertEqual({doctype for doctype in documents if ("Tracking", doctype) not in french}, set())
