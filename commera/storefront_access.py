import functools  # //// Neoffice — site search guard
from urllib.parse import quote  # //// Neoffice — see get_lowercase_address

import frappe
from frappe.utils import cint, cstr  # //// Neoffice — guards
from frappe.website.utils import build_response
from werkzeug.wrappers import Response  # //// Neoffice — see StorefrontCaseRedirect

from commera import guest_gates, shop  # //// Neoffice — guards
from commera.builder_themes.pages import is_builder_theme_path
from commera.localization import StorefrontLanguages, get_request_path, strip_language_prefix
from commera.localization.routing import get_api_method, is_page_path  # //// Neoffice — API guard
from commera.roles import has_app_permission

SETTINGS_DOCTYPE = "Commera Settings"

# //// Neoffice — the pages a visitor signs in on, which a shop for signed-in customers keeps open.
SIGN_IN_PATHS = frozenset({"account/login", "account/signup", "storefront-login"})
# //// Neoffice — the pages that sell: the cart, its checkout, a cart link and the cart window's page.
BUYING_SEGMENTS = frozenset({"cart", "storefront-cart"})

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
	//// Neoffice — the last two read the webshop's settings (guest_gates.py); upstream knows "unpublished" alone."""
	if not is_storefront_published() and (frappe.session.user == "Guest" or not has_app_permission()):
		return "unpublished"
	return guest_gates.get_closure()


def is_storefront_hidden() -> bool:
	"""The storefront is closed to this user: not open yet, in maintenance, or for signed-in customers only."""
	return get_closure() is not None


def guard_api_request():
	"""auth_hooks: a closed shop, hidden prices and quote mode refuse a visitor on the API too (//// Neoffice — upstream
	closes the pages only). Runs after the API key check: an integration signed in by key is not a visitor."""
	kind = guest_gates.get_method_class(get_api_method())
	if kind in (None, guest_gates.OPEN):
		return
	if reason := get_closure():
		guest_gates.refuse(reason)
	if kind == guest_gates.BUYING:
		if guest_gates.is_quote_mode():
			guest_gates.refuse("quote")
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
	"""//// Neoffice — the old shop's /llms.txt names the categories and brands with their counts, and its renderer
	answers before any of ours: where the shop is closed it steps aside, so the closed page answers."""
	try:
		from webshop.webshop.seo.llms import LlmsTxtRenderer
	except ImportError:
		return
	if getattr(LlmsTxtRenderer.can_render, "closes_the_shop", False):
		return
	can_render = LlmsTxtRenderer.can_render

	@functools.wraps(can_render)
	def can_render_where_the_shop_is_open(self):
		return get_closure() is None and can_render(self)

	can_render_where_the_shop_is_open.closes_the_shop = True
	LlmsTxtRenderer.can_render = can_render_where_the_shop_is_open


def is_storefront_path(path: str) -> bool:
	"""A language-prefixed page path, a storefront page or a page of the active theme.
	The theme test takes the path as is: the renderer keeps the prefix of /ar/private/x too."""
	path = "/" + path.strip("/")
	language, rest = strip_language_prefix(path, include_unpublished=True)
	if language and is_page_path(rest):
		return True
	segment = path.strip("/").split("/", 1)[0]
	return segment in STOREFRONT_SEGMENTS or segment.startswith("sitemap") or has_theme_page(path)


def is_sign_in_path(path: str) -> bool:
	"""//// Neoffice — a page where a visitor signs in or signs up, in any language."""
	_language, rest = strip_language_prefix("/" + path.strip("/"), include_unpublished=True)
	return (rest or path).strip("/") in SIGN_IN_PATHS


def has_theme_page(path: str) -> bool:
	"""A page of the active theme at `path` in the default language, which has no prefix."""
	from commera.shop_themes.theme_resolver import find_theme_page

	return find_theme_page(path.strip("/"), StorefrontLanguages.load().default.code) is not None


def has_site_pages() -> bool:
	"""//// Neoffice — the website has pages of its own to list. site_sitemap imports this module."""
	from commera.site_sitemap import get_site_links

	return bool(get_site_links())


def render_closed_page(path: str, reason: str | None):
	"""The one page a closed shop, a shop in maintenance and a shop that does not sell here answer with.
	//// Neoffice — upstream has the "not open yet" page alone; the reasons after it are ours (guest_gates.py)."""
	# A visitor of a shop in maintenance goes to the sign-in page when the merchant asked for it.
	if (
		reason == "maintenance"
		and frappe.session.user == "Guest"
		and cint(guest_gates.get_setting("redirect_to_login"))
	):
		frappe.local.flags.redirect_location = "/login"
		raise frappe.Redirect
	website_settings = frappe.get_cached_doc("Website Settings")
	maintenance = guest_gates.get_maintenance_context() if reason == "maintenance" else {}
	html = frappe.get_template("templates/storefront_private.html").render(
		{
			"store_name": get_store_name(),
			"logo": website_settings.banner_image,
			"favicon": website_settings.favicon,
			"reason": reason,
			"maintenance": maintenance,
			"contact": guest_gates.get_contact() if reason == "quote" else {},
			"next": get_request_path() or path,
			# //// Neoffice — the theme's page where a business asks for its account.
			"account_request_url": "/business-account"
			if "neoffice_theme" in frappe.get_installed_apps()
			else "",
		},
	)
	# "login" and "prices" are a 403 (the page exists, for someone else), "quote" a 404 (it does not exist here),
	# "maintenance" a 503 for as long as asked, "unpublished" a 503 for a day.
	# //// Neoffice — "business": closed to the visitor of a shop for businesses.
	status = {"login": 403, "prices": 403, "business": 403, "quote": 404}.get(reason, 503)
	headers = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex"}
	if status == 503:
		headers["Retry-After"] = str(maintenance.get("retry_after", 86400))
	return build_response(path, html, status, headers)


class PrivateStorefrontPage:
	def __init__(self, path, http_status_code=None):
		self.path = path

	def can_render(self):
		path = get_request_path() or self.path
		if not ((is_storefront_path(path) or is_builder_theme_path(path)) and is_storefront_hidden()):
			return False
		# //// Neoffice — a shop for signed-in customers keeps the pages where a visitor signs in.
		if get_closure() == "login" and is_sign_in_path(path):
			return False
		# //// Neoffice — a website beside a closed shop keeps its sitemap (site_sitemap.py).
		return not (path.strip("/").startswith("sitemap") and has_site_pages())

	def render(self):
		return render_closed_page(self.path, get_closure())


def get_buying_closure() -> str | None:
	"""Why the pages that sell (the cart, the checkout, a cart link) are closed to this request: "quote" (the shop
	takes requests, not orders) or "prices" (a visitor may not see what he would pay)."""
	if guest_gates.is_quote_mode():
		return "quote"
	if guest_gates.hides_prices():
		return "prices"
	# //// Neoffice — see guard_api_request.
	if shop.refuses_visitor_orders():
		return "business"
	return None


def is_buying_path(path: str) -> bool:
	_language, rest = strip_language_prefix("/" + path.strip("/"), include_unpublished=True)
	return (rest or path).strip("/").split("/", 1)[0] in BUYING_SEGMENTS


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
		return is_buying_path(get_request_path() or self.path) and get_buying_closure() is not None

	def render(self):
		return render_closed_page(self.path, get_buying_closure())
