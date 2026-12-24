import functools  # //// Neoffice — site search guard
import importlib  # //// Neoffice — install_old_shop_guards
import posixpath  # //// Neoffice — get_asked_pages
from urllib.parse import quote, urlsplit  # //// Neoffice — see get_lowercase_address, leads_to_an_open_page

import frappe
from frappe.utils import cint, cstr, get_url  # //// Neoffice — guards
from frappe.website.page_renderers.not_found_page import NotFoundPage  # //// Neoffice — DotSegmentPage
from frappe.website.utils import build_response
from werkzeug.wrappers import Response  # //// Neoffice — see StorefrontCaseRedirect

from commera import dormant, guest_gates, shop  # //// Neoffice — guards
from commera.b2b import visitor_request  # //// Neoffice — the door of a shop for businesses
from commera.builder_themes.pages import is_builder_theme_path
from commera.localization import StorefrontLanguages, get_request_path, strip_language_prefix
from commera.localization import url as localized_url  # //// Neoffice — the way back of a closed page
from commera.localization.languages import is_rtl_language  # //// Neoffice — the language of a closed page
from commera.localization.resolver import get_route_path  # //// Neoffice — get_asked_pages
from commera.localization.routing import get_api_method, is_page_path  # //// Neoffice — API guard
from commera.roles import has_app_permission
from commera.shop_contact import get_contact  # //// Neoffice — the closed pages
from commera.webshop_catalog import takeover  # //// Neoffice — the old shop's products are not here yet

SETTINGS_DOCTYPE = "Commera Settings"

# //// Neoffice — the pages a visitor signs in on, which a shop for signed-in customers keeps open.
SIGN_IN_PATHS = frozenset({"account/login", "account/signup", "storefront-login"})
# //// Neoffice — the sheet of a gift card opens by its signed address: who receives one has no account yet.
SIGNED_PATHS = frozenset({"account/orders/gift-card"})
# //// Neoffice — where a professional asks to come in: a shop closed to visitors and reserved for them keeps it open.
ACCOUNT_REQUEST_PATH = "b2b/request"
# //// Neoffice — the pages that sell: the cart, its checkout, a cart link and the cart window's page.
BUYING_SEGMENTS = frozenset({"cart", "storefront-cart"})
# //// Neoffice — of those pages, the one that asks for a quote and those that end in a payment (asks_for_a_quote).
QUOTE_PAGE = "cart/quote"
PAYING_PAGES = frozenset({"cart/checkout", "cart/recover", "storefront-cart"})
# //// Neoffice — the lists the old shop, installed beside this one, still draws from its www folder.
OLD_SHOP_SEGMENTS = frozenset({"all-products", "brand", "occasions", "quick-order", "shop-by-category"})
# The documents it draws at an address of their own, and the field that puts them online.
OLD_SHOP_DOCTYPES = {"Website Item": "published", "Item Group": "show_in_website"}

# First segments of the storefront pages after the language prefix; sitemap*, llms.txt and feeds list the catalogue.
STOREFRONT_SEGMENTS = frozenset(
	{
		"",
		"index",
		"index.md",
		"products",
		"products.md",
		"cart",
		"account",
		"b2b",
		"page",
		"track-order",
		"storefront-cart",
		"storefront-login",
		"storefront-newsletter",  # //// Neoffice — the page the newsletter confirmation mail links to
		"og-image",
		"og_image_render",  # //// Neoffice — the files behind /og-image and /page answer at their own names too
		"shop_web_page",  # //// Neoffice — see above
		"llms.txt",
		"llms-full.txt",
		"feeds",
	}
)


def get_store_name() -> str:
	return (
		frappe.get_cached_doc(SETTINGS_DOCTYPE).store_name
		or frappe.get_cached_doc("Website Settings").app_name
		or ""
	)


def is_storefront_published() -> bool:
	from commera.storefront_cache import get_epoch_cached

	# //// Neoffice — closed too while the old shop's products wait: it would show an empty list
	if takeover.is_awaited():
		return False
	return bool(
		get_epoch_cached(
			"storefront_published",
			(),
			("shop", "prices"),
			lambda: int(bool(frappe.get_cached_doc(SETTINGS_DOCTYPE).storefront_published)),
			ttl=60,
		)
	)


def get_closure() -> str | None:
	"""Why this request gets a closed page: "unpublished", "maintenance", "login" (signed-in customers only) or None.
	//// Neoffice — the last two are the merchant's choices (guest_gates.py); upstream knows "unpublished" alone."""
	if not is_storefront_published() and (frappe.session.user == "Guest" or not has_app_permission()):
		return "unpublished"
	return guest_gates.get_closure()


def is_storefront_hidden() -> bool:
	"""The storefront is closed to this user: not open yet, in maintenance, or for signed-in customers only."""
	return get_closure() is not None


def guard_api_request():
	"""auth_hooks: a closed shop, hidden prices and quote mode refuse a visitor on the API too (//// Neoffice — upstream
	closes the pages only). Runs after the API key check: an integration signed in by key is not a visitor."""
	method = get_api_method()
	kind = guest_gates.get_method_class(method)
	if kind in (None, guest_gates.OPEN):
		return
	if reason := get_closure():
		guest_gates.refuse(reason)
	if kind == guest_gates.BUYING and not guest_gates.confirms_a_quote(method):
		# //// Neoffice — quote requests, or a catalogue only. A cart that is a request stays open.
		if guest_gates.takes_no_order() and not guest_gates.fills_a_request(method):
			guest_gates.refuse(guest_gates.get_buying_mode())
		if guest_gates.hides_prices():
			guest_gates.refuse("prices")
		# //// Neoffice — a shop for businesses sells to no visitor (shop.py).
		if shop.refuses_visitor_orders():
			guest_gates.refuse("business")


def guard_site_search(web_search):
	"""//// Neoffice — the website's own search (/search, frappe.www.search) lists published categories and brands by
	route; a closed shop does not let a visitor read them there. Wraps frappe's `web_search`."""

	@functools.wraps(web_search)
	def search_without_the_closed_shop(*args, **kwargs):
		results = web_search(*args, **kwargs)
		if get_closure() is None:
			return results
		return [row for row in results if not is_storefront_path(cstr(row.get("route")))]

	search_without_the_closed_shop.closes_the_shop = True
	return search_without_the_closed_shop


def install_site_search_guard():
	"""before_request: wrap the website search once per process. frappe.www.search imported `web_search` by name, so
	the page (/search?q=) and the method (get_search_results) both read the module's own copy."""
	try:
		import frappe.www.search as site_search
	except ImportError:  # //// Neoffice — Frappe 16 has no website search: nothing to guard there
		site_search = None
	if site_search and not getattr(site_search.web_search, "closes_the_shop", False):
		site_search.web_search = guard_site_search(site_search.web_search)
	install_old_shop_guards()


def install_old_shop_guards():
	"""//// Neoffice — two renderers of the old shop answer before any of ours, and step aside on a site that runs
	Commera. Its /llms.txt names the categories and brands with their counts: not where the shop is closed. Its
	maintenance page reads the old settings, which nobody opens again: Commera has its own (guest_gates.py). The veil
	over the whole website stays the old shop's."""
	for module, renderer, steps_aside in (
		# //// Neoffice — the old shop goes on answering while its products wait to be taken over
		(
			"webshop.webshop.seo.llms",
			"LlmsTxtRenderer",
			lambda page: get_closure() is not None and not takeover.is_awaited(),
		),
		(
			"webshop.webshop.page_renderers.maintenance_renderer",
			"MaintenancePageRenderer",
			lambda page: page.get_maintenance_mode() == "Webshop Only",
		),
	):
		try:
			install_guard(getattr(importlib.import_module(module), renderer), steps_aside)
		except ImportError:
			continue


def install_guard(renderer, steps_aside):
	"""//// Neoffice — wrap a renderer of the old shop once per process; a site where Commera sleeps keeps it whole."""
	can_render = renderer.can_render
	if getattr(can_render, "closes_the_shop", False):
		return

	@functools.wraps(can_render)
	def can_render_beside_commera(self):  # //// Neoffice
		return not (dormant.is_active() and steps_aside(self)) and can_render(self)

	can_render_beside_commera.closes_the_shop = True
	renderer.can_render = can_render_beside_commera  # //// Neoffice


def is_storefront_path(path: str) -> bool:
	"""A language-prefixed page path, a storefront page or a page of the active theme.
	The theme test takes the path as is: the renderer keeps the prefix of /ar/private/x too."""
	path = "/" + path.strip("/")
	language, rest = strip_language_prefix(path, include_unpublished=True)
	if language and is_page_path(rest):
		return True
	segment = path.strip("/").split("/", 1)[0]
	return segment in STOREFRONT_SEGMENTS or segment.startswith("sitemap") or has_theme_page(path)


def is_open_path(path: str) -> bool:
	"""//// Neoffice — a page a shop for signed-in customers keeps for its visitor, in any language: where he signs in or
	signs up, one its address signs for, and in a shop for businesses where he asks for an account."""
	_language, rest = strip_language_prefix("/" + path.strip("/"), include_unpublished=True)
	open_paths = SIGN_IN_PATHS | SIGNED_PATHS
	if shop.is_business_only():
		open_paths |= {ACCOUNT_REQUEST_PATH}
	return (rest or path).strip("/") in open_paths


def stays_open(pages: set[str]) -> bool:
	"""//// Neoffice — whether a shop for signed-in customers answers a visitor at an address, read as `pages`: a page kept
	open, or the website around the shop, so who asks for an account reads the terms and the contact in his language."""
	shop_pages = set(filter(is_shop_page, pages))
	return all(map(is_open_path, shop_pages)) or is_website_page(pages)


def takes_account_requests() -> bool:
	"""//// Neoffice — whether a visitor of this shop finds the page where a professional asks for an account."""
	closure = get_closure()
	return closure is None or (closure == "login" and shop.is_business_only())


def keep_open_links(items: list[dict]) -> list[dict]:
	"""//// Neoffice — the entries of a menu whose page opens to this visitor: a closed shop names none of its categories."""
	kept = []
	for item in items:
		links = keep_open_links(item["items"])
		opens = bool(item["url"]) and leads_to_an_open_page(item["url"])
		if opens or links:
			kept.append({**item, "url": item["url"] if opens else None, "items": links})
	return kept


def leads_to_an_open_page(url: str) -> bool:
	address = urlsplit(url)
	if address.netloc and address.netloc != urlsplit(get_url()).netloc:
		return True
	page = "/" + posixpath.normpath("/" + address.path.strip("/")).removesuffix(".html").strip("/")
	return stays_open({page}) and not is_old_shop_page(page)


def get_asked_pages(endpoint: str) -> set[str]:
	"""//// Neoffice — the page of this request as each renderer reads it: the address asked, the same without its
	language, and `endpoint`, what frappe made of it. They drop a space, a backslash, a "./" or an ".html" the address
	carries: judged as it is typed, "/products%20" was no page of the shop, and the list was drawn all the same."""
	paths = [endpoint]
	if getattr(frappe.local, "request", None):
		paths += [get_request_path(), get_route_path()]
	cleaned = (posixpath.normpath("/" + cstr(path).strip("/\\ ")).removesuffix(".html") for path in paths)
	return {"/" + path.strip("/\\ ") for path in cleaned}


def is_shop_page(page: str) -> bool:
	"""//// Neoffice — a page of the shop, whatever its capitals."""
	return any(is_storefront_path(path) or is_builder_theme_path(path) for path in {page, page.lower()})


def is_old_shop_page(page: str) -> bool:
	"""//// Neoffice — a list, a category or a product the old shop still draws, at the address it always had."""
	from commera import listed_addresses  # it imports this module

	route = page.strip("/")
	if not listed_addresses.is_webshop_installed():
		return False
	if route.split("/", 1)[0] in OLD_SHOP_SEGMENTS:
		# A page the site wrote at that address is drawn before the old shop's.
		return not frappe.db.exists("Web Page", {"route": route, "published": 1})
	return any(
		frappe.db.exists("DocType", doctype)
		and all(map(frappe.get_meta(doctype).has_field, ("route", online)))
		and frappe.db.exists(doctype, {"route": route, online: 1})
		for doctype, online in OLD_SHOP_DOCTYPES.items()
	)


def is_website_page(pages: set[str]) -> bool:
	"""//// Neoffice — a page of the website around the shop (its terms of sale, its contact, the request of an account)
	asked in a language of the shop. For upstream the prefix alone makes it a page of the shop; a shop for signed-in
	customers answers it as it answers the same page without the prefix."""
	for page in pages:
		language, rest = strip_language_prefix(page)
		if language and is_page_path(rest):
			others = (pages - {page}) | {rest}
			return not (any(map(is_shop_page, others)) or has_theme_page(rest, language.code))
	return False


# //// Neoffice — `language_code`: the page as a prefix asks for it (is_website_page). Upstream reads the default alone.
def has_theme_page(path: str, language_code: str | None = None) -> bool:
	"""A page of the active theme at `path` in the default language, which has no prefix."""
	from commera.shop_themes.theme_resolver import find_theme_page

	# //// Neoffice — see above
	language_code = language_code or StorefrontLanguages.load().default.code
	return find_theme_page(path.strip("/"), language_code) is not None


def has_site_pages() -> bool:
	"""//// Neoffice — the website has pages of its own to list. site_sitemap imports this module."""
	from commera.site_sitemap import get_site_links

	return bool(get_site_links())


def get_closed_page_context(reason: str | None) -> dict:
	"""What every closed page shows of the shop. //// Neoffice — its own function: the dashboard's refusal is one of them
	(commera/www/commera.py)."""
	website_settings = frappe.get_cached_doc("Website Settings")
	return {
		"store_name": get_store_name(),
		"logo": website_settings.banner_image,
		"favicon": website_settings.favicon,
		"reason": reason,
		"contact": {},  # the page reads it for every reason
		# //// Neoffice — upstream's page says "en" whatever the language it is written in.
		"language": frappe.local.lang,
		"direction": "rtl" if is_rtl_language(frappe.local.lang) else "ltr",
	}


# //// Neoffice — what get_buying_closure answers: the pages that sell are closed, not the shop.
BUYING_REASONS = frozenset({"quote", "catalogue", "prices", "business"})


def render_closed_page(path: str, reason: str | None):
	"""The one page a closed shop, a shop in maintenance and a shop that does not sell here answer with.
	//// Neoffice — upstream has the "not open yet" page alone; the reasons after it are ours (guest_gates.py)."""
	# //// Neoffice — a visitor of a shop in maintenance goes to the sign-in page when the merchant asked for it.
	if (
		reason == "maintenance"
		and frappe.session.user == "Guest"
		and cint(guest_gates.get_rule(guest_gates.MAINTENANCE_TO_LOGIN))  # //// Neoffice
	):
		frappe.local.flags.redirect_location = "/login"
		raise frappe.Redirect
	maintenance = guest_gates.get_maintenance_context() if reason == "maintenance" else {}
	# //// Neoffice — prices shown to nobody: signing in would change nothing, the page gives the shop's contact.
	no_price = reason == "prices" and guest_gates.shows_no_price()
	html = frappe.get_template("templates/storefront_private.html").render(
		{
			# //// Neoffice — the shop's name, logo and icon: what stood here moved to its own function.
			**get_closed_page_context(reason),
			"maintenance": maintenance,
			# //// Neoffice — whom to ask, for a quote request and for prices shown to nobody.
			"no_price": no_price,
			"contact": get_contact() if reason in ("quote", "catalogue") or no_price else {},
			"next": get_request_path() or path,
			# //// Neoffice — only the buying is closed: the products are still there to look at.
			"products_url": localized_url("/products") if reason in BUYING_REASONS else None,
			# //// Neoffice — where a business asks for its account, the page the sign-in of such a shop leads to as well.
			"account_request_url": localized_url(f"/{ACCOUNT_REQUEST_PATH}")
			if shop.is_business_only() and takes_account_requests() and visitor_request.can_request_account()
			else "",
		},
	)
	# "login" and "prices" are a 403 (the page exists, for someone else), "quote" and "catalogue" a 404 (no such page here),
	# "maintenance" a 503 for as long as asked, "unpublished" a 503 for a day.
	# //// Neoffice — "business": closed to the visitor of a shop for businesses.
	status = {"login": 403, "prices": 403, "business": 403, "quote": 404, "catalogue": 404}.get(reason, 503)
	headers = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex"}
	if status == 503:
		headers["Retry-After"] = str(maintenance.get("retry_after", 86400))
	return build_response(path, html, status, headers)


class DotSegmentPage(NotFoundPage):
	"""//// Neoffice — added. No page has a ".." in its address, and a browser never sends one. The router looks for the
	file it leads to: "/feeds/../products/list" drew the list, and every gate read another address than the one drawn."""

	def __init__(self, path, http_status_code=None):
		# Made for every page of the site: what the 404 needs is read only when it is drawn.
		self.path = path

	def can_render(self):
		return any(".." in cstr(path).split("/") for path in (get_request_path(), self.path))

	def render(self):
		super().__init__(self.path)
		return super().render()


class PrivateStorefrontPage:
	def __init__(self, path, http_status_code=None):
		self.path = path

	def can_render(self):
		# //// Neoffice — upstream judges the address as it is typed: see get_asked_pages.
		closure = get_closure()
		if closure is None:
			return False
		# //// Neoffice — a shop not taken over yet leaves the website's home and the sitemaps as they were.
		if closure == "unpublished" and takeover.keeps(self.path):
			return False
		pages = get_asked_pages(self.path)
		# //// Neoffice — the pages of the old shop too. Not while this one is not open yet: the old one may still sell.
		if closure != "unpublished" and any(map(is_old_shop_page, pages)):
			return True
		if not any(map(is_shop_page, pages)) or (closure == "login" and stays_open(pages)):
			return False
		# //// Neoffice — a website beside a closed shop keeps its sitemap (site_sitemap.py).
		return not (all(page.startswith("/sitemap") for page in pages) and has_site_pages())

	def render(self):
		return render_closed_page(self.path, get_closure())


def get_buying_closure() -> str | None:
	"""Why the pages that sell are closed to this request: "quote" (requests, no orders), "catalogue" (products to look at) or
	"prices" (a visitor may not see what he would pay). //// Neoffice"""
	if guest_gates.takes_no_order():
		return guest_gates.get_buying_mode()
	if guest_gates.hides_prices():
		return "prices"
	# //// Neoffice — see guard_api_request.
	if shop.refuses_visitor_orders():
		return "business"
	return None


def get_buying_page(path: str) -> str:
	"""//// Neoffice — the address without its language: "cart/checkout"."""
	_language, rest = strip_language_prefix("/" + path.strip("/"), include_unpublished=True)
	return (rest or path).strip("/")


def is_buying_path(path: str) -> bool:
	return get_buying_page(path).split("/", 1)[0] in BUYING_SEGMENTS


def asks_for_a_quote(path: str) -> bool:
	"""//// Neoffice — where nothing is sold, the page that asks for a quote stays, and the cart that is the request."""
	from commera.b2b.quote_requests import may_request

	page = get_buying_page(path)
	if page == QUOTE_PAGE:
		return may_request()
	return page not in PAYING_PAGES and guest_gates.has_request_cart()


# //// Neoffice — the pages of the shop typed with capitals (/PRODUCTS, /Products/x) were answered by the old shop's
# //// own pages, with prices, a cart and none of the gates: they go to the address the shop serves.
CASED_SEGMENTS = STOREFRONT_SEGMENTS - {"", "index"}


def get_lowercase_address() -> str | None:
	"""Where a page request whose first segment has capitals goes, or None."""
	request = getattr(frappe.local, "request", None)
	if not request or request.method not in ("GET", "HEAD"):
		return None
	first, slash, rest = request.path.lstrip("/").partition("/")
	if first == first.lower() or first.lower() not in CASED_SEGMENTS:
		return None
	query = frappe.safe_decode(request.query_string)
	address = quote(f"/{first.lower()}{slash}{rest}")
	return f"{address}?{query}" if query else address


class StorefrontCaseRedirect:
	"""//// Neoffice — added (guest_gates.py): see CASED_SEGMENTS."""

	def __init__(self, path, http_status_code=None):
		self.path = path

	def can_render(self):
		return get_lowercase_address() is not None

	def render(self):
		return Response(status=301, headers={"Location": get_lowercase_address()})


class ClosedBuyingPage:
	"""//// Neoffice — added (guest_gates.py): the cart, the checkout and a cart link of a shop that takes quote
	requests, or whose prices a visitor may not see, say so instead of pricing what the visitor holds."""

	def __init__(self, path, http_status_code=None):
		self.path = path

	def can_render(self):
		# //// Neoffice — every reading of the address: "/cart%20" drew the cart of a shop that takes no order.
		pages = {page.lower() for page in get_asked_pages(self.path) if is_buying_path(page.lower())}
		if not pages or get_buying_closure() is None:
			return False
		return not all(asks_for_a_quote(page) for page in pages)

	def render(self):
		return render_closed_page(self.path, get_buying_closure())
