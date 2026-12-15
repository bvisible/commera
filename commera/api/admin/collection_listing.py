# //// Neoffice — added file (no upstream equivalent)
"""A collection's slideshow and its place on the categories page, for the dashboard's collection window."""

import frappe

from commera.webshop_catalog import listing

# (name in the answer, field of the collection)
CHOICES = (
	("slideshow", listing.SLIDESHOW_FIELD),
	("listing_group", listing.GROUP_FIELD),
)


@frappe.whitelist()
def get_settings(collection: str) -> dict:
	"""What the window offers and what the collection holds; {} on a site that has neither field."""
	frappe.has_permission(listing.COLLECTION, ptype="read", doc=collection, throw=True)
	settings = {
		name: frappe.db.get_value(listing.COLLECTION, collection, field) or ""
		for name, field in get_offered_fields().items()
	}
	if "slideshow" in settings:
		settings["slideshows"] = frappe.get_all("Website Slideshow", pluck="name", order_by="name")
	return settings


@frappe.whitelist(methods=["POST"])
def save_settings(collection: str, slideshow: str | None = None, listing_group: str | None = None) -> dict:
	"""Writes what was sent, for the fields this site has; an empty string clears a choice."""
	frappe.has_permission(listing.COLLECTION, ptype="write", doc=collection, throw=True)
	sent = {"slideshow": slideshow, "listing_group": listing_group}
	changes = {field: sent[name] for name, field in get_offered_fields().items() if sent[name] is not None}
	if changes:
		doc = frappe.get_doc(listing.COLLECTION, collection)
		doc.update(changes)
		doc.save()
	return get_settings(collection)


def get_offered_fields() -> dict[str, str]:
	return {name: field for name, field in CHOICES if listing.has_field(listing.COLLECTION, field)}
