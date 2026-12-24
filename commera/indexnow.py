# //// Neoffice — added file (no upstream equivalent): IndexNow, by which Bing and a few other engines hear that a page
# //// changed instead of waiting for their next visit. Google takes no part in it and reads the sitemap.
"""Tell search engines which product pages are new, changed or gone.

- Off until the merchant turns it on (Settings → Analytics & pixels): nothing leaves a shop that never asked.
- A page saved, published, repriced or withdrawn is noted, and so is an item whose stock moved; every few minutes one
  request per shop sends what piled up (indexnow_sending.py). The notes are sets, so a page saved ten times is sent once.
- The key is served at `/<key>.txt` by every shop: that is how an engine knows the message comes from the site it names.
"""

import frappe
from frappe.utils import cint, create_batch, cstr
from frappe.website.page_renderers.base_renderer import BaseRenderer
from werkzeug.wrappers import Response

from commera import shop

SETTINGS = "Commera Settings"
ON = "custom_indexnow_on"
KEY = "custom_indexnow_key"
# What piled up since the last request: the names of pages, the addresses that left, the items whose stock moved.
PAGES, GONE, MOVED = "commera:indexnow:pages", "commera:indexnow:gone", "commera:indexnow:moved"
NAMES_PER_READ = 1000


def get_settings() -> dict:
	settings = frappe.get_cached_doc(SETTINGS)
	return {"on": bool(cint(settings.get(ON))), "key": cstr(settings.get(KEY)).strip()}


def get_active_key() -> str | None:
	settings = get_settings()
	return settings["key"] or None if settings["on"] else None


def switch(on: bool):
	"""The first time it is turned on the shop gets its key, which it keeps."""
	if on and not get_settings()["key"]:
		frappe.db.set_single_value(SETTINGS, KEY, frappe.generate_hash(length=32))
	frappe.db.set_single_value(SETTINGS, ON, int(on))


# What changed


def note(kept_in: str, values) -> None:
	values = {cstr(value) for value in values if value}
	if values and get_active_key():
		frappe.cache.sadd(kept_in, *sorted(values))


def note_pages(names) -> None:
	"""Pages that are new or changed. Which of them are online is read when they are sent."""
	note(PAGES, names)


def note_records(doctype: str, names) -> None:
	"""What the shop's own search must read again (search/sync.py), when it is a page."""
	if doctype == shop.PAGE:
		note_pages(names)


def note_withdrawn(names) -> None:
	"""Pages that were online and are no longer: an engine should come and see it."""
	names = list(names)
	if not names or not get_active_key():
		return
	for chunk in create_batch(names, NAMES_PER_READ):
		note(GONE, frappe.get_all(shop.PAGE, filters={"name": ["in", chunk]}, pluck="route"))


def on_page_update(doc, method=None):
	"""A page taken off sale, and the address a page leaves, which now answers with a redirection."""
	before = doc.get_doc_before_save()
	if before and before.is_published and (not doc.is_published or before.route != doc.route):
		note(GONE, [before.route])


def on_page_trash(doc, method=None):
	if doc.is_published:
		note(GONE, [doc.route])


def on_stock_ledger_entry(doc, method=None):
	note(MOVED, [doc.item_code])


def on_sales_order(doc, method=None):
	"""An order holds stock, or gives it back, without a line in the stock ledger."""
	note(MOVED, [row.item_code for row in doc.get("items")])


class KeyRenderer(BaseRenderer):
	"""/<key>.txt, on every shop."""

	def can_render(self):
		if not self.path.endswith(".txt"):
			return False
		key = get_active_key()
		return bool(key) and self.path == f"{key}.txt"

	def render(self):
		return Response(get_active_key(), content_type="text/plain; charset=utf-8")
