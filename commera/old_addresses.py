# //// Neoffice — added file (no upstream equivalent): an address the shop used to serve leads to what replaced it.
"""Bookmarks and Google keep the webshop's addresses: each one recorded in `Commera Old Address` answers
301 with what Commera shows there. Nothing redirects until the migration, or a renamed page, records it."""

from urllib.parse import parse_qs, urlencode

import frappe
from werkzeug.wrappers import Response

from commera.localization.resolver import strip_language_prefix

DOCTYPE = "Commera Old Address"
OLD_FEED = "feeds/google.xml"
NEW_FEED = "/feeds/google-merchant.xml"
OLD_LISTING = "all-products"
LISTING = "products"
PRODUCT_PREFIX = "products/"
OLD_BRANDS = "brands/"


def remember(source: str, target: str) -> bool:
	"""`source` now leads to `target`; False when that would take a page away or lead back to itself."""
	source, target = normalize(source), "/" + normalize(target)
	in_use = normalize(target.split("?")[0])
	# The address now in use is no longer an old one, unless it carries the query that names the content.
	if "?" not in target:
		forget(in_use)
	if source in ("", in_use) or is_taken(source):
		return False
	frappe.db.set_value(DOCTYPE, {"target": "/" + source}, "target", target)
	if name := frappe.db.get_value(DOCTYPE, {"source": source}):
		frappe.db.set_value(DOCTYPE, name, "target", target)
	else:
		frappe.get_doc({"doctype": DOCTYPE, "source": source, "target": target}).insert(
			ignore_permissions=True
		)
	return True


def forget(source: str):
	frappe.db.delete(DOCTYPE, {"source": source})


def is_taken(source: str) -> bool:
	"""The listing (a default ERPNext group lives there) or the address of a published product page."""
	if source == LISTING:
		return True
	route = source.removeprefix(PRODUCT_PREFIX)
	return route != source and bool(
		frappe.db.exists("Style Attribute Variant", {"route": route, "is_published": 1})
	)


def get_recorded(path: str) -> str | None:
	return frappe.db.get_value(DOCTYPE, {"source": normalize(path)}, "target")


def normalize(path: str) -> str:
	return (path or "").strip().strip("/")


def find(path: str, query: str) -> str | None:
	"""Where `path?query` leads now, or None when it is not a recorded old address."""
	path = normalize(path)
	if not (target := get_recorded(path)):
		return None
	if path == OLD_LISTING:
		return listing_address(parse_qs(query))
	# The feed's token travels in the query: Frappe's own redirects would drop it.
	return f"{target}?{query}" if path == OLD_FEED and query else target


def listing_address(query: dict) -> str:
	wanted = {}
	if search := query.get("search"):
		wanted["search"] = search[0]
	try:
		brands = frappe.parse_json(query.get("field_filters", ["{}"])[0]).get("brand")
	except (ValueError, AttributeError):
		brands = None
	if brands:
		wanted["brands"] = ",".join(str(brand) for brand in brands)
	return "/products?" + urlencode(wanted) if wanted else "/products"


class OldAddressRenderer:
	def __init__(self, path, http_status_code=None):
		self.path = path
		self.target = None

	def can_render(self):
		request = getattr(frappe.local, "request", None)
		if not request or request.method not in ("GET", "HEAD"):
			return False
		query = frappe.safe_decode(request.query_string)
		self.target = find(request.path, query)
		if not self.target:
			language, rest = strip_language_prefix(normalize(request.path))
			if language and (target := find(rest, query)):
				self.target = f"/{normalize(request.path).split('/')[0]}{target}"
		return bool(self.target)

	def render(self):
		return Response(status=301, headers={"Location": self.target})


def record_route_change(doc, method=None):
	"""A published page takes its address back, and keeps answering at the one it leaves."""
	if doc.is_published and doc.route:
		forget(PRODUCT_PREFIX + doc.route)
	before = doc.get_doc_before_save()
	if before and before.is_published and before.route and doc.route and before.route != doc.route:
		remember(PRODUCT_PREFIX + before.route, f"/{PRODUCT_PREFIX}{doc.route}")
