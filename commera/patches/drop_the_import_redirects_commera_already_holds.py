# //// Neoffice — added file (no upstream equivalent): the import used to write each old address twice.
"""Upstream's importer wrote the old addresses of a shop in Website Settings, and the migration writes them in Commera Old
Address. Frappe answers the first ones first, without the language of the page: they go where the second ones exist."""

import re

import frappe
from frappe.utils import get_datetime
from frappe.website.utils import clear_website_cache

from commera import old_addresses
from commera.webshop_catalog import migration

ROW = "Website Route Redirect"
SETTINGS = "Website Settings"
# Where the journal keeps the rows taken away, whole, to put them back by hand.
KEPT = "taken_from_website_settings"


def execute():
	journal = migration.get_journal()
	if not (rows := get_rows_written_twice(journal)):
		return
	kept = journal.setdefault("redirects", {}).setdefault(KEPT, [])
	kept.extend({**row, "creation": str(row.creation), "modified": str(row.modified)} for row in rows)
	migration.save_journal(journal)
	frappe.db.delete(ROW, {"name": ["in", [row.name for row in rows]]})
	frappe.clear_document_cache(SETTINGS)
	clear_website_cache()


def get_rows_written_twice(journal: dict) -> list[dict]:
	"""The rows the import wrote, by its journal, that lead where our own record of the same address leads."""
	# Frappe gives a row typed in a form the creation of its document; the import gave its rows the time of its run. A site
	# whose settings have no creation (they were made by the installation) cannot tell the two apart: it keeps them all.
	first_saved = frappe.db.get_singles_dict(SETTINGS).get("creation")
	if not first_saved:
		return []
	first_saved = get_datetime(first_saved)
	imported = get_imported_addresses(journal)
	typed = get_rows_typed_in_the_settings()
	return [
		row
		for row in frappe.get_all(
			ROW, filters={"parent": SETTINGS}, fields=["*"], order_by="idx asc", limit_page_length=0
		)
		if row.name not in typed and row.creation != first_saved and imported.get(row.source) == row.target
	]


def get_imported_addresses(journal: dict) -> dict[str, str]:
	"""Source, as the import wrote it, and target of each recorded address the journal says the import dealt with."""
	recorded = set(journal.get("redirects", {}).get("created", {}).get(old_addresses.DOCTYPE, []))
	# The address a Website Item had before the import moved its page.
	former = {
		old_addresses.normalize(item.get("route"))
		for item in journal.get("pages", {}).get("website_items", {}).values()
	}
	return {
		escape(row.source): row.target
		for row in frappe.get_all(
			old_addresses.DOCTYPE, fields=["name", "source", "target"], limit_page_length=0
		)
		if row.name in recorded or row.source in former
	}


def escape(path: str) -> str:
	"""As the import wrote a source: Frappe reads it as a regular expression."""
	return re.escape(path).replace("\\-", "-")


def get_rows_typed_in_the_settings() -> set[str]:
	"""The rows a person added or changed: the history of Website Settings names them, the import left none there."""
	typed = set()
	for data in frappe.get_all(
		"Version",
		filters={"ref_doctype": SETTINGS, "data": ["like", "%route_redirects%"]},
		pluck="data",
		limit_page_length=0,
	):
		change = frappe.parse_json(data)
		typed |= {row["name"] for field, row in change.get("added") or [] if field == "route_redirects"}
		typed |= {row[2] for row in change.get("row_changed") or [] if row[0] == "route_redirects"}
	return typed
