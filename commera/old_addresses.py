# //// Neoffice — added file (no upstream equivalent): an address the shop used to serve leads to what replaced it.
"""Each webshop address recorded in `Commera Old Address` answers 301 with what Commera shows there; a Google feed answers
the feed itself, at the address Google was given. Nothing moves until the migration, or a renamed page, records it."""

from urllib.parse import parse_qs, urlencode

import frappe
from frappe import _
from frappe.utils import get_url
from werkzeug.wrappers import Response

from commera.localization.resolver import strip_language_prefix

DOCTYPE = "Commera Old Address"
PAGE = "Style Attribute Variant"
CONFIGURATOR = "Style Attribute Configurator"
OLD_FEED = "feeds/google.xml"
NEW_FEED = "/feeds/google-merchant.xml"
# //// Neoffice — the old shop also wrote a feed for each additional language: feeds/google-fr.xml
OLD_FEED_PREFIX = "feeds/google-"
OLD_LISTING = "all-products"
# //// Neoffice — the old shop's other pages, and the address of what replaced each
OLD_SEARCH = "product_search"
OLD_THANK_YOU = "thank-you"
OLD_REVIEWS = "customer-reviews"
LISTING = "products"
PRODUCT_PREFIX = "products/"
OLD_BRANDS = "brands/"
# The desk, the login and the files answer at these: a redirect there would lock people out.
RESERVED_SEGMENTS = frozenset({"api", "app", "assets", "files", "login", "private", "update-password"})


def remember(source: str, target: str) -> bool:
	"""`source` now leads to `target`; False when that would take a page away or lead back to itself."""
	source, target = normalize(source), "/" + normalize(target)
	in_use = normalize(target.split("?")[0])
	# The address now in use is no longer an old one, unless it carries the query that names the content.
	if "?" not in target:
		forget(in_use)
	if source in ("", in_use) or is_taken(source) or is_reserved(source):
		return False
	frappe.db.set_value(DOCTYPE, {"target": "/" + source}, "target", target)
	if name := frappe.db.get_value(DOCTYPE, {"source": source}):
		frappe.db.set_value(DOCTYPE, name, "target", target)
	else:
		frappe.get_doc({"doctype": DOCTYPE, "source": source, "target": target}).insert(
			ignore_permissions=True
		)
	return True


def is_reserved(source: str) -> bool:
	return source.split("/")[0] in RESERVED_SEGMENTS


def clean_source(value: str) -> str:
	"""A path of this site without its query: a redirect is matched on nothing else."""
	source = normalize(strip_site(value))
	if not source or "?" in source or not source.isprintable():
		frappe.throw(_("The old address is a page of this site, without anything after a question mark."))
	if is_reserved(source):
		frappe.throw(_("{0} cannot be redirected: the system answers there.").format(source))
	return source


def clean_target(value: str) -> str:
	target = strip_site(value)
	if not target.isprintable():
		frappe.throw(_("Where it leads cannot hold a line break."))
	return target if "://" in target else "/" + target.lstrip("/")


def strip_site(value: str) -> str:
	return (value or "").strip().removeprefix(get_url().rstrip("/"))


def check_no_loop(source: str, target: str):
	seen = {source}
	while target and "://" not in target:
		path = normalize(target.split("?")[0])
		if path in seen:
			frappe.throw(_("This redirect would send the visitor round in circles."))
		seen.add(path)
		target = get_recorded(path)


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


def find(path: str, query: str, get_target=None) -> str | None:
	"""Where `path?query` leads now, or None when it is not a recorded old address."""
	path = normalize(path)
	# `get_target` lets a caller that asks for many addresses (a sitemap) read the table once.
	if not (target := (get_target or get_recorded)(path)):
		return None
	if path in (OLD_LISTING, OLD_SEARCH):
		return listing_address(parse_qs(query))
	# //// Neoffice — the order a payment came back for, and the product a list of reviews was about
	if path == OLD_THANK_YOU:
		return confirmation_address(target, parse_qs(query))
	if path == OLD_REVIEWS:
		return reviews_address(target, parse_qs(query))
	# The feed's token travels in the query: Frappe's own redirects would drop it.
	return f"{target}?{query}" if is_old_feed(path) and query else target


def is_old_feed(path: str) -> bool:
	return path == OLD_FEED or path.startswith(OLD_FEED_PREFIX)


def listing_address(query: dict) -> str:
	wanted = {}
	# //// Neoffice — the search page of the old shop named the words `q` too
	if search := query.get("search") or query.get("q"):
		wanted["search"] = search[0]
	try:
		brands = frappe.parse_json(query.get("field_filters", ["{}"])[0]).get("brand")
	except (ValueError, AttributeError):
		brands = None
	if isinstance(brands, list) and brands:
		wanted["brands"] = ",".join(str(brand) for brand in brands)
	return "/products?" + urlencode(wanted) if wanted else "/products"


def confirmation_address(target: str, query: dict) -> str:
	"""A payment came back to `/thank-you?sales_order=…`: the same order, on the shop's confirmation page."""
	if not (order := query.get("sales_order")):
		return target
	return f"/account/orders/confirmation?{urlencode({'order_id': order[0]})}"


def reviews_address(target: str, query: dict) -> str:
	"""`/customer-reviews?web_item=…` listed the reviews of one product: they sit on its page now."""
	item = (query.get("web_item") or [""])[0]
	if not (item and frappe.db.exists("DocType", "Website Item")):
		return target
	route = frappe.db.get_value("Website Item", item, "route")
	return (route and get_recorded(route)) or target


def serve_the_old_feeds():
	"""before_request hook. The webshop's feed renderer answers its own addresses before ours (a 404 for any token but
	its own), and Merchant Center is not told to follow a redirect: a recorded feed address is answered by the feed itself."""
	request = getattr(frappe.local, "request", None)
	if not request or "/feeds/google" not in request.path or request.method not in ("GET", "HEAD"):
		return
	path = normalize(request.path)
	if is_old_feed(path) and path != normalize(NEW_FEED):
		if not (target := get_recorded(path)):
			return
		path = normalize(target.split("?")[0])
	language, _separator, rest = path.partition("/")
	if rest == normalize(NEW_FEED) and speak_profile_language(language):
		path = rest
	from commera.localization.routing import set_request_path

	# The query, token included, stays on the request: only the page that answers changes.
	set_request_path(request, f"/{path}")


def speak_profile_language(code: str) -> bool:
	"""Whether `code` is a language of the website profile: the theme reads none before `/feeds`, so the feed is given
	it here, as the theme gives it to a page."""
	from commera import merchant_feed_languages

	if code not in merchant_feed_languages.get_languages():
		return False
	frappe.local.content_language = frappe.local.lang = code
	frappe.local.language_prefix = f"/{code}"
	return True


class OldAddressRenderer:
	def __init__(self, path, http_status_code=None):
		self.path = path
		self.target = None

	def can_render(self):
		# Every method: a 404 answered to a POST is remembered by address and would hide the redirect.
		if not (request := getattr(frappe.local, "request", None)):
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


def follow_deleted_page(doc, method=None):
	"""after_delete of a product page: its addresses lead to another page of the same product, and go when it has none.
	A page taken off sale keeps them: it may come back."""
	if not doc.route:
		return
	kept = frappe.get_all(
		PAGE, {"item_style": doc.item_style, "route": ["is", "set"], "is_published": 1}, pluck="route"
	)
	if kept and doc.is_published:
		remember(PRODUCT_PREFIX + doc.route, page_address(kept[0]))
	elif kept:
		frappe.db.set_value(DOCTYPE, {"target": page_address(doc.route)}, "target", page_address(kept[0]))
	else:
		frappe.db.delete(DOCTYPE, {"target": page_address(doc.route)})


def page_address(route: str) -> str:
	return f"/{PRODUCT_PREFIX}{route}"


def note_pages_before_merge(doc, method=None, old=None, new=None, merge=False):
	"""before_rename of an Item: once merged, nothing says any more which pages were those of the item that leaves."""
	if not merge:
		return
	frappe.flags.commera_merged_pages = frappe.get_all(PAGE, {"item_style": old}, pluck="name")
	leaving, kept = (frappe.db.get_value(CONFIGURATOR, {"item_template": item}) for item in (old, new))
	if leaving and kept:
		# A product has one configurator, and the database refuses the second: the pages go under the one kept.
		frappe.db.set_value(PAGE, {"configurator": leaving}, "configurator", kept)
		frappe.delete_doc(CONFIGURATOR, leaving, force=True, ignore_permissions=True)


def follow_merged_item(doc, method=None, old=None, new=None, merge=False):
	"""after_rename of an Item merged into another: a page of the item that leaves which sells nothing more than one of
	the item kept is taken off sale, and its addresses lead to that one. A page that sells something else stays."""
	merged = frappe.flags.pop("commera_merged_pages", None) if merge else None
	if not merged:
		return
	kept = frappe.get_all(
		PAGE,
		{"item_style": new, "name": ["not in", merged], "is_published": 1, "route": ["is", "set"]},
		["name", "route"],
	)
	for name in merged:
		sold = get_items_sold(name)
		if not (same := next((page for page in kept if sold <= get_items_sold(page.name)), None)):
			continue
		page = frappe.get_doc(PAGE, name)
		if page.is_published:
			page.is_published = 0
			page.save(ignore_permissions=True)
		if page.route:
			remember(PRODUCT_PREFIX + page.route, page_address(same.route))


def get_items_sold(page: str) -> set[str]:
	return set(frappe.get_all("Color Size Item", {"parent": page, "parenttype": PAGE}, pluck="item_code"))
