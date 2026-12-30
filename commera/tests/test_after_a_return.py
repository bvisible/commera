# //// Neoffice — added file (no upstream equivalent)
"""The order's page once the goods are back: it opens the record of the return, and its activity goes on with what was asked
of the supplier. The ERP is played here; both apps for real: test_desk_return_window."""

from unittest.mock import patch

import frappe
from frappe.tests import UnitTestCase

from commera.orders import after_return

DISPUTE = {
	"title": "In dispute with the supplier",
	"facts": ["Damaged"],
	"doctype": "Supplier Dispute",
	"name": "DSP-1",
	"at": "2026-12-28 11:40:00",
}
ANSWERS = {"DN-RET-1": {"record": "CRT-1", "steps": [DISPUTE]}}


def tell(return_note):
	return ANSWERS.get(return_note)


class TestAfterAReturn(UnitTestCase):
	def play(self, hooks=(f"{__name__}.tell",), notes=("DN-RET-1", "DN-RET-2")):
		self.enterContext(patch.object(after_return.frappe, "get_hooks", return_value=list(hooks)))
		self.enterContext(patch.object(after_return.frappe, "get_all", return_value=list(notes)))

	def test_the_activity_goes_on_with_what_was_asked_of_the_supplier(self):
		self.play()
		[event] = after_return.describe_events("SO-1")
		self.assertEqual(
			(event["text"], event["detail"]), ("In dispute with the supplier", "DSP-1 · Damaged")
		)
		self.assertEqual((event["at"], event["id"]), (DISPUTE["at"], "supplier:0:DSP-1"))

	def test_two_steps_of_one_document_are_two_lines(self):
		self.play()
		with patch.dict(ANSWERS, {"DN-RET-1": {"record": "CRT-1", "steps": [DISPUTE, DISPUTE]}}):
			ids = [event["id"] for event in after_return.describe_events("SO-1")]
		self.assertEqual(len(ids), len(set(ids)))

	def test_an_erp_that_fails_leaves_the_order_open(self):
		self.play()
		with (
			patch.dict(ANSWERS, clear=True),
			patch.object(after_return.frappe, "get_attr", side_effect=AttributeError("no such column")),
			patch.object(after_return.frappe, "log_error") as logged,
		):
			self.assertEqual(after_return.describe_events("SO-1"), [])
		self.assertTrue(logged.called)

	def test_a_return_opens_its_record_and_a_draft_stays_a_draft(self):
		self.play()
		rows = [("DN-RET-1", 1), ("DN-RET-1", 0), ("DN-RET-2", 1)]
		notes = [frappe._dict(name=name, docstatus=docstatus) for name, docstatus in rows]
		self.assertEqual([note.record for note in after_return.name_records(notes)], ["CRT-1", None, None])

	def test_a_store_whose_erp_says_nothing_reads_nothing_more(self):
		self.play(hooks=())
		self.assertEqual(after_return.describe_events("SO-1"), [])
		[note] = after_return.name_records([frappe._dict(name="DN-RET-1", docstatus=1)])
		self.assertIsNone(note.record)
