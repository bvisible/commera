# //// Neoffice — added file (no upstream equivalent)
"""The files of the photos added to a page (Style Attribute Variant)."""

import frappe


def attach_added(page, file_urls: list[str]) -> None:
	"""Each photo gets a File of its own: the record it was taken from can be deleted, and the photo stays. Frappe attaches the
	files of a document's own fields; those of a table's rows since version 16 only: the check keeps one."""
	for file_url in file_urls:
		filters = {
			"file_url": file_url,
			"attached_to_doctype": page.doctype,
			"attached_to_name": page.name,
		}
		if not frappe.db.exists("File", filters):
			frappe.get_doc({"doctype": "File", **filters}).insert(ignore_permissions=True)
