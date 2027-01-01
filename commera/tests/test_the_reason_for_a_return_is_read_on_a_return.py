# //// Neoffice — added file (no upstream equivalent)
"""A line delivered gives no reason for a return: upstream's default wrote « Other » on each, and the desk showed it."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.patches import clear_the_reason_nobody_gave as clearing
from commera.setup.customizations import create_customizations

LINE = "Delivery Note Item"
FIELDS = ("custom_reason_for_return", "custom_return_remarks")


class TestTheReasonForAReturn(IntegrationTestCase):
	def test_a_line_starts_without_a_reason(self):
		create_customizations()
		self.assertFalse(frappe.get_meta(LINE).get_field("custom_reason_for_return").default)
		self.assertFalse(frappe.new_doc(LINE).custom_reason_for_return)
		[column] = [
			row
			for row in frappe.db.sql(f"show columns from `tab{LINE}`", as_dict=True)
			if row.Field == FIELDS[0]
		]
		self.assertFalse(column.Default, "the table itself would write it")

	def test_the_desk_shows_both_fields_on_a_return_that_has_them_only(self):
		create_customizations()
		for fieldname in FIELDS:
			with self.subTest(field=fieldname):
				shown_when = frappe.get_meta(LINE).get_field(fieldname).depends_on
				self.assertEqual(shown_when, f"eval:parent.is_return && doc.{fieldname}")


class TestTheReasonsAlreadyWritten(IntegrationTestCase):
	def setUp(self):
		self.sold = self.write_line(is_return=0, reason="Other")
		self.returned = self.write_line(is_return=1, reason="Other")
		self.said = self.write_line(is_return=1, reason="Wrong size")

	def write_line(self, is_return: int, reason: str) -> str:
		"""The two rows as a table holds them: what the patch reads, without a stock or a customer."""
		note = frappe.get_doc(
			{"doctype": "Delivery Note", "name": frappe.generate_hash(), "is_return": is_return}
		)
		note.db_insert()
		line = frappe.get_doc(
			{"doctype": LINE, "name": frappe.generate_hash(), "custom_reason_for_return": reason}
		)
		line.update({"parent": note.name, "parenttype": note.doctype, "parentfield": "items", "idx": 1})
		line.db_insert()
		return line.name

	def read(self, *lines: str) -> list:
		return [frappe.db.get_value(LINE, line, "custom_reason_for_return") for line in lines]

	def test_the_one_nobody_gave_is_taken_out(self):
		with patch.object(clearing, "is_offered", return_value=False):
			clearing.execute()
		self.assertEqual(self.read(self.sold, self.returned, self.said), [None, None, "Wrong size"])

	def test_a_shop_that_offers_it_keeps_it_on_its_returns(self):
		with patch.object(clearing, "is_offered", return_value=True):
			clearing.execute()
		self.assertEqual(self.read(self.sold, self.returned, self.said), [None, "Other", "Wrong size"])

	def test_a_shop_offers_it_when_its_settings_list_it(self):
		settings = frappe.get_doc("Commera Settings")
		for reasons, offered in ((["Wrong size"], False), (["Wrong size", "Other"], True)):
			frappe.db.delete("Return Reason", {"parent": settings.name})
			for idx, reason in enumerate(reasons, start=1):
				row = {
					"doctype": "Return Reason",
					"display_name": reason,
					"idx": idx,
					"name": frappe.generate_hash(),
				}
				place = {
					"parent": settings.name,
					"parenttype": settings.doctype,
					"parentfield": "reason_for_return",
				}
				frappe.get_doc({**row, **place}).db_insert()
			self.assertEqual(clearing.is_offered(), offered, reasons)
