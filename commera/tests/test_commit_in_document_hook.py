# //// Neoffice — added file (no upstream equivalent)
"""A commit made inside a document event hook does nothing, as in Frappe 16, so it cannot keep what earlier tests made.
Payments-core commits in `on_submit`; on Frappe 15 that kept a whole test class and broke the 404 page of later suites."""

from unittest.mock import patch

import frappe
from frappe.desk.doctype.note.note import Note
from frappe.realtime import clear_realtime_log
from frappe.tests import IntegrationTestCase

TITLE = "ZZ commit in a hook"


def commit_from_a_hook(doc, method=None):
	frappe.db.commit()


def delete_the_notes():
	frappe.db.delete("Note", {"title": TITLE})
	frappe.db.commit()


class TestCommitInDocumentHook(IntegrationTestCase):
	def test_a_commit_in_a_document_event_keeps_nothing(self):
		hooks = {**frappe.get_doc_hooks(), "Note": {"after_insert": [f"{__name__}.commit_from_a_hook"]}}
		hooks_patch = patch.object(frappe.local, "doc_events_hooks", hooks)
		hooks_patch.start()
		self.addCleanup(hooks_patch.stop)
		self.addCleanup(delete_the_notes)

		note = frappe.get_doc({"doctype": "Note", "title": TITLE}).insert(ignore_permissions=True)

		self.assertFalse(self.is_there_on_another_connection(note.name))

	def test_a_commit_in_the_documents_own_method_is_kept(self):
		after_insert = patch.object(Note, "after_insert", commit_from_a_hook, create=True)
		after_insert.start()
		self.addCleanup(after_insert.stop)
		self.addCleanup(delete_the_notes)

		note = frappe.get_doc({"doctype": "Note", "title": TITLE}).insert(ignore_permissions=True)

		self.assertTrue(self.is_there_on_another_connection(note.name))

	def is_there_on_another_connection(self, name):
		with self.secondary_connection():
			there = frappe.db.exists("Note", name)
		# Frappe stays on the second connection, and what empties the list of screen messages stays on the first: the list
		# grew until the end of the suite, and every save read it whole (up to nine times slower).
		clear_realtime_log()
		return there
