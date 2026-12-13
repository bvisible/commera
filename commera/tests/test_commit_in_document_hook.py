# //// Neoffice — added file (no upstream equivalent)
"""A commit made inside a document event hook does nothing, as in Frappe 16, so it cannot keep what earlier tests made.
Payments-core commits in `on_submit`; on Frappe 15 that kept a whole test class and broke the 404 page of later suites."""

from unittest.mock import patch

import frappe
from frappe.desk.doctype.note.note import Note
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

		with self.secondary_connection():
			self.assertFalse(frappe.db.exists("Note", note.name))

	def test_a_commit_in_the_documents_own_method_is_kept(self):
		after_insert = patch.object(Note, "after_insert", commit_from_a_hook, create=True)
		after_insert.start()
		self.addCleanup(after_insert.stop)
		self.addCleanup(delete_the_notes)

		note = frappe.get_doc({"doctype": "Note", "title": TITLE}).insert(ignore_permissions=True)

		with self.secondary_connection():
			self.assertTrue(frappe.db.exists("Note", note.name))
