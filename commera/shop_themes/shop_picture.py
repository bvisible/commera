# //// Neoffice — added file (no upstream equivalent)
"""The picture a shop shows of its theme is what a visitor reads. Upstream draws the page, and lets its scripts ask, as the
person who takes the picture: their name stood in the header and their cart beside it, in a file anybody may open."""

from contextlib import contextmanager

import frappe
from markupsafe import Markup

FIELDS = ("thumbnail", "thumbnail_dark")
MEMORY = "commera_"  # how every key of ours starts in the browser: the last searches, the products seen

# Read before the page, in the merchant's own browser: no script finds who is signed in, nor what this device has looked at.
# Nor does one ask for a cart (`cart_store.init`, scripts/storefront.js): a shop not open yet refuses it to a visitor.
VISITOR_HTML = Markup(
	"""<script>
	document.documentElement.dataset.cart = 'closed';
	Object.defineProperty(document, 'cookie', { configurable: true, get: () => '', set() {} });
	((ask) => {
		window.fetch = (address, options) => ask(address, { ...options, credentials: 'omit' });
	})(window.fetch);
	((read) => {
		Storage.prototype.getItem = function (key) {
			return String(key).startsWith('%s') ? null : read.call(this, key);
		};
	})(Storage.prototype.getItem);
</script>"""
	% MEMORY
)


def is_drawn() -> bool:
	"""This request draws the page of a picture: the shop is shown open, as it will be read once it is."""
	return bool(getattr(frappe.local, "commera_shop_picture", False))


@contextmanager
def as_visitor():
	"""Draw a page as somebody who is not signed in reads it, and hand over what its head holds for that. Only the page the
	editor asks with a draft stays the merchant's: without one, it is only opened to be photographed."""
	if getattr(frappe.local, "theme_editor_preview", None):
		yield ""
		return

	from commera.platform.session import system_user_session
	from commera.storefront.cache import ALL_DOMAINS

	form = frappe.local.form_dict
	# What a visitor is served is kept for the next one: the page of a theme that is not live, or of a shop shown open
	# before it is, must not be. A request that wrote to the shop skips what is kept in the same way.
	written = getattr(frappe.local, "_commera_sf_dirty_domains", None)
	with system_user_session("Guest"):
		frappe.local.form_dict = form
		frappe.local._commera_sf_dirty_domains = set(ALL_DOMAINS)
		frappe.local._commera_sf_request_memo = None  # read a moment ago for the merchant
		frappe.local.commera_shop_picture = True
		try:
			yield VISITOR_HTML
		finally:
			frappe.local.commera_shop_picture = False
			frappe.local._commera_sf_request_memo = None
			frappe.local._commera_sf_dirty_domains = written or set()


def forget_pictures() -> int:
	"""Take away the pictures the shop took of its themes: the next opening of Home, or of the themes, takes them again.
	One a person put there by hand stays: its file does not carry the name `save_thumbnail` gives."""
	taken = [
		picture
		for picture in frappe.get_all(
			"File",
			filters={"attached_to_doctype": "Shop Theme", "attached_to_field": ("in", FIELDS)},
			fields=["name", "file_name", "file_url", "attached_to_name", "attached_to_field"],
		)
		if picture.file_name.startswith(
			f"{frappe.scrub(picture.attached_to_name)}-{picture.attached_to_field}-"
		)
	]
	for picture in taken:
		theme, field = picture.attached_to_name, picture.attached_to_field
		if frappe.db.get_value("Shop Theme", theme, field) == picture.file_url:
			frappe.db.set_value("Shop Theme", theme, field, None, update_modified=False)
		frappe.delete_doc("File", picture.name, ignore_permissions=True, ignore_missing=True)
	return len(taken)
