import frappe
from frappe.query_builder.functions import Coalesce, NullIf

from commera.search.build import enqueue_full_rebuild

CATEGORY = "Commera Collection"
LEGACY_TITLE_COLUMNS = ("display_name", "category_name")


def execute():
	add_titles()
	move_title_translations()


def add_titles():
	if not frappe.db.count(CATEGORY, {"title": ("is", "not set")}):
		return

	category = frappe.qb.DocType(CATEGORY)
	untitled = category.title.isnull() | (category.title == "")
	sources = [
		NullIf(getattr(category, column), "")
		for column in LEGACY_TITLE_COLUMNS
		if frappe.db.has_column(CATEGORY, column)
	]
	frappe.qb.update(category).set(category.title, Coalesce(*sources, category.name)).where(untitled).run()
	frappe.clear_document_cache(CATEGORY)
	enqueue_full_rebuild(deduplicate=True)


def move_title_translations():
	# //// Neoffice — the doctype is named "Commera Content Translation" here: upstream's "Content Translation" collides with another app's on a site (b3e6b363).
	translation = frappe.qb.DocType("Commera Content Translation")
	(
		frappe.qb.update(translation)
		.set(translation.reference_field, "title")
		.where((translation.reference_doctype == CATEGORY) & (translation.reference_field == "display_name"))
	).run()
