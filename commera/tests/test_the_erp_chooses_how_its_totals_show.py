# //// Neoffice — added file (no upstream equivalent)
"""How a document shows its rounded total and its amount in words is the client's choice in the ERP (Global Defaults): the shop
writes none of it, and what it once wrote goes back to that choice."""

from unittest.mock import patch

import frappe
from erpnext.setup.doctype.global_defaults import global_defaults
from frappe.custom.doctype.property_setter.property_setter import make_property_setter
from frappe.tests import IntegrationTestCase

from commera.patches import give_the_totals_back_to_the_erp as repair
from commera.setup import customizations

DEFAULTS = "Global Defaults"
IN_WORDS, ROUNDED = "disable_in_words", "disable_rounded_total"


class TestTheErpChoosesHowItsTotalsShow(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for doctype in (*repair.DOCTYPES, "Sales Invoice"):
			cls.addClassCleanup(frappe.clear_cache, doctype=doctype)

	def choose(self, *hidden):
		"""The client's choice, laid on the documents by the ERP's own functions, as a save of its form does."""
		for choice in (IN_WORDS, ROUNDED):
			frappe.db.set_single_value(DEFAULTS, choice, int(choice in hidden))
		frappe.clear_document_cache(DEFAULTS, DEFAULTS)
		defaults = frappe.get_doc(DEFAULTS)
		defaults.toggle_rounded_total()
		defaults.toggle_in_words()

	def read(self, doctypes=repair.DOCTYPES) -> dict[tuple, str]:
		filters = {
			"doc_type": ["in", doctypes],
			"field_name": ["in", list(repair.CHOICES)],
			"property": ["in", ("hidden", "print_hide")],
		}
		rows = frappe.get_all(
			"Property Setter", filters=filters, fields=["doc_type", "field_name", "property", "value"]
		)
		return {(row.doc_type, row.field_name, row.property): row.value for row in rows}

	def write_as_the_shop_did(self):
		for doctype in repair.DOCTYPES:
			for field in repair.CHOICES:
				make_property_setter(
					doctype, field, "hidden", "0", "Check", validate_fields_for_doctype=False
				)
				hides = "1" if field == "base_rounded_total" else "0"
				make_property_setter(
					doctype, field, "print_hide", hides, "Check", validate_fields_for_doctype=False
				)

	def test_no_part_of_the_shop_writes_a_setting_the_erp_writes(self):
		written = set()

		def note(doctype, fieldname, setting, *_args, **_kwargs):
			written.add((doctype, fieldname, setting))

		with patch.object(global_defaults, "make_property_setter", side_effect=note):
			self.choose()
		declared = {
			(setter["doctype"], setter["fieldname"], setter["property"])
			for module in customizations.MODULES
			for setter in module.PROPERTY_SETTERS
		}

		self.assertIn(("Sales Order", "in_words", "hidden"), written)
		self.assertEqual(declared & written, set())

	def test_neither_a_migrate_nor_the_removal_of_the_shop_changes_the_choice(self):
		self.choose(IN_WORDS, ROUNDED)
		chosen = self.read()
		self.assertEqual(set(chosen.values()), {"1"})

		with patch.object(customizations, "create_custom_fields"):
			customizations.create_customizations()
		self.assertEqual(self.read(), chosen)

		with patch.object(customizations, "delete_custom_fields"):
			customizations.delete_customizations()
		self.assertEqual(self.read(), chosen)

	def test_what_the_shop_wrote_goes_back_to_what_the_erp_would_write(self):
		for hidden in ((IN_WORDS,), (ROUNDED,), (IN_WORDS, ROUNDED), ()):
			with self.subTest(hidden=hidden):
				self.choose(*hidden)
				chosen = self.read()
				self.write_as_the_shop_did()

				repair.execute()

				self.assertEqual(self.read(), chosen)

	def test_a_setting_a_person_made_stays_and_so_do_the_other_documents(self):
		self.choose(IN_WORDS)
		self.write_as_the_shop_did()
		make_property_setter("Quotation", "in_words", "print_hide", "0", "Check", is_system_generated=False)
		make_property_setter("Sales Invoice", "in_words", "hidden", "0", "Check")

		repair.execute()

		found = self.read(("Quotation", "Sales Invoice"))
		self.assertEqual(found["Quotation", "in_words", "print_hide"], "0")
		self.assertEqual(found["Quotation", "in_words", "hidden"], "1")
		self.assertEqual(found["Sales Invoice", "in_words", "hidden"], "0")
