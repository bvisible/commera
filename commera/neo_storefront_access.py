# //// Neoffice — added file (no upstream equivalent)
"""What a closed shop leaves open: the pages of the site it lives in, the paths of the old shop, the search and the API; and
the shop where one asks for a quote, or only looks. Whether it is closed for now is said by closure.py."""

import functools
import importlib
import posixpath
from urllib.parse import quote, urlsplit

import frappe
from frappe.utils import cstr, get_url
from frappe.website.page_renderers.not_found_page import NotFoundPage
from frappe.website.utils import build_response
from werkzeug.wrappers import Response

from commera import closure, dormant, guest_gates, shop, site_home
from commera import storefront_access as upstream
from commera.b2b import visitor_request
from commera.builder_themes.pages import is_builder_theme_path
from commera.localization import get_request_path, strip_language_prefix
from commera.localization import url as localized_url
from commera.localization.languages import is_rtl_language
from commera.localization.resolver import get_route_path
from commera.localization.routing import get_api_method, is_page_path
from commera.roles import has_app_permission
from commera.shop_contact import get_contact
from commera.shop_name import get_unnamed_shop_name
from commera.shop_themes import shop_picture
from commera.side_jobs import keep_a_place
from commera.webshop_catalog import former_purchases, takeover

# The pages a visitor signs in on, which a shop for signed-in customers keeps open.
SIGN_IN_PATHS = frozenset({"account/login", "account/signup", "storefront-login"})
# The sheet of a gift card opens by its signed address: who receives one has no account yet.
SIGNED_PATHS = frozenset({"account/orders/gift-card"})
# Where a professional asks to come in: a shop closed to visitors and reserved for them keeps it open.
ACCOUNT_REQUEST_PATH = "b2b/request"
# The pages that sell: the cart, its checkout, a cart link and the cart window's page.
BUYING_SEGMENTS = frozenset({"cart", "storefront-cart"})
# Of those pages, the one that asks for a quote and those that end in a payment (asks_for_a_quote).
QUOTE_PAGE = "cart/quote"
PAYING_PAGES = frozenset({"cart/checkout", "cart/recover", "storefront-cart"})
# What the buyers of this shop still open once the former one serves again (takeover.keeps_orders): their orders, the page a
# payment comes back to, and what these pages ask.
ORDER_PAGES = frozenset(
	{"account/login", "account/orders", "account/invoices/pay", "track-order", "twint-pay"}
)
ORDER_METHODS = frozenset(
	{
		"commera.api.storefront.account.list_orders",
		"commera.api.shipping.get_order_tracking",
		"commera.api.storefront.invoices.get",
		"commera.api.storefront.invoices.get_payment",
	}
)
ORDER_PREFIXES = tuple(
	f"commera.api.storefront.{part}" for part in ("orders.", "papers.", "account.get_order")
)
# What the buyer's page and the provider tell a payment by, those of the payments app too.
MONEY_COMES = guest_gates.PAYMENT_ENDINGS | {
	"commera.api.storefront.invoices.get_payment",
	"commera.commera_payment_gateways.api.handle_webhook",
	*(f"payments.api.webhook_{provider}.handle" for provider in ("payrexx", "stripe", "wallee")),
}
# The code a buyer signs in with, at the checkout too, leaves by a job.
CODES = frozenset(
	{
		"commera.api.signup.send_checkout_otp",
		"commera.api.signup.send_login_otp",
		"commera.api.signup.send_signup_otp",
		"commera.api.storefront.auth.send_login_code",
		"commera.api.storefront.auth.send_signup_code",
	}
)
# Where the request keeps the method it runs: frappe.set_user empties form_dict, and the old shop saves its carts as
# Administrator (way_back.free_the_cart).
ASKED_METHOD = "commera_asked_method"
# The lists the old shop, installed beside this one, still draws from its www folder.
OLD_SHOP_SEGMENTS = frozenset({"all-products", "brand", "occasions", "quick-order", "shop-by-category"})
# The documents it draws at an address of their own, and the field that puts them online.
OLD_SHOP_DOCTYPES = {"Website Item": "published", "Item Group": "show_in_website"}


def get_closure() -> str | None:
	"""Why the shop does not open to this request: "closed" for now (closure.py), what get_standing_closure says, or None.
	Closed comes first: the old shop, which sells while this one waits to be opened, is closed by the same switch."""
	return closure.CLOSED if closure.is_closed() else get_standing_closure()


def get_standing_closure() -> str | None:
	"""Why a page that stays open in a shop closed for now would not open: "unpublished" (never opened, all upstream knows),
	"login" (signed-in customers only) or None."""
	if shop_picture.is_drawn():
		return None
	if not upstream.is_storefront_published() and (
		frappe.session.user == "Guest" or not has_app_permission()
	):
		return "unpublished"
	return "login" if guest_gates.asks_to_sign_in() else None


def get_page_closure(path: str) -> str | None:
	"""Why this request meets a closed page at the address `path` (storefront_access.PrivateStorefrontPage), or None."""
	if site_home.is_the_websites() or get_closure() is None:
		return None
	reason = get_closure_at(get_asked_pages(path))
	# A shop not taken over yet leaves the website's home and the sitemaps as they were.
	return None if reason == "unpublished" and takeover.keeps(path) else reason


def get_closure_at(pages: set[str]) -> str | None:
	"""Why the shop does not open at an address, read as `pages`."""
	if closure.is_closed() and any(
		closure.closes(get_buying_page(page)) or is_old_shop_page(page) for page in pages
	):
		return closure.CLOSED
	reason = get_standing_closure()
	# The pages of the old shop too. Not while this one is not open yet: the old one may still sell.
	if reason == "login" and any(map(is_old_shop_page, pages)):
		return reason
	if not any(map(is_shop_page, pages)) or (reason == "login" and stays_open(pages)):
		return None
	if reason == "unpublished" and shows_an_order(pages):
		return None
	# A website beside a closed shop keeps its sitemap (site_sitemap.py).
	if all(page.startswith("/sitemap") for page in pages) and has_site_pages():
		return None
	return reason


def shows_an_order(pages: set[str]) -> bool:
	"""Whether the closed page asked, read as `pages`, is one a buyer keeps: the order itself says who may read it."""
	return all(is_order_page(page) for page in pages if is_shop_page(page)) and takeover.keeps_orders()


def is_order_page(page: str) -> bool:
	asked = get_buying_page(page)
	return asked in ORDER_PAGES or asked.startswith("account/orders/")


def asks_for_an_order(path: str) -> bool:
	"""Whether the page asked is one of this shop's own that stay open to its buyers."""
	return any(map(is_order_page, get_asked_pages(path)))


def get_api_closure(method: str) -> str | None:
	"""As get_closure_at, for a call: who paid here before the former shop came back sees the payment land, and the order."""
	reason = get_standing_closure()
	if reason != "unpublished" or not takeover.keeps_orders():
		return reason
	is_kept = (
		method in ORDER_METHODS or method.startswith(ORDER_PREFIXES) or guest_gates.ends_a_payment(method)
	)
	return None if is_kept else reason


def leads_to_a_page_left_shut(url: str) -> bool:
	"""Whether an address typed in a menu of the website opens a page of this shop, closed while the former one serves."""
	from commera.old_shop_pages import CART, HOME, LIST

	if (page := get_page_of_the_site(url)) is None:
		return False
	# The former shop answers these too (old_shop_pages.py).
	if get_buying_page(page) in ("", HOME, LIST, CART) or is_old_shop_page(get_buying_page(page)):
		return False
	return get_closure_at({page}) == "unpublished" and not takeover.keeps(page.strip("/"))


def guard_api_request():
	"""auth_hooks: a closed shop, hidden prices and quote mode refuse a visitor on the API too. Upstream's own guard
	(block_private_storefront_api) knows a shop not open yet; this one adds the merchant's choices, and the methods outside
	upstream's lists. Runs after the API key check: an integration signed in by key is not a visitor."""
	method = get_api_method()
	if request := getattr(frappe.local, "request", None):
		setattr(request, ASKED_METHOD, method)
	kind = guest_gates.get_method_class(method)
	# Neither a buyer, of the old shop too, nor the provider that tells a payment is refused for the jobs others have queued.
	if guest_gates.sells(method, kind) or method in MONEY_COMES | CODES:
		keep_a_place()
	# A shop closed for now refuses its signed-in customers too, and the old shop's calls whoever serves.
	if guest_gates.sells(method, kind) and not guest_gates.ends_a_payment(method):
		if closure.is_closed() or guest_gates.ends_the_cart_of_a_closed_shop(method):
			guest_gates.refuse(closure.CLOSED, method)
	if former_purchases.is_over(method):
		guest_gates.refuse("moved", method)
	if kind in (None, guest_gates.OPEN):
		return
	# Whoever paid before the shop closed sees the payment land: open for upstream too.
	if method not in upstream.OPEN_STOREFRONT_API_METHODS and (reason := get_api_closure(method)):
		if not guest_gates.ends_a_payment(method):
			guest_gates.refuse(reason, method)
	# A shop that stopped selling (a catalogue, quotes, no price) orders what was paid before, as a closed one does.
	if kind == guest_gates.BUYING and not guest_gates.ends_a_payment(method):
		# quote requests, or a catalogue only. A cart that is a request stays open.
		if guest_gates.takes_no_order() and not guest_gates.fills_a_request(method):
			guest_gates.refuse(guest_gates.get_buying_mode(), method)
		if guest_gates.hides_prices():
			guest_gates.refuse("prices", method)
		# a shop for businesses sells to no visitor (shop.py).
		if shop.refuses_visitor_orders():
			guest_gates.refuse("business", method)


def guard_site_search(web_search):
	"""The website's own search (/search, frappe.www.search) lists published categories and brands by
	route; a closed shop does not let a visitor read them there. Wraps frappe's `web_search`."""

	@functools.wraps(web_search)
	def search_without_the_closed_shop(*args, **kwargs):
		results = web_search(*args, **kwargs)
		if get_closure() is None:
			return results
		return [row for row in results if not upstream.is_storefront_path(cstr(row.get("route")))]

	search_without_the_closed_shop.closes_the_shop = True
	return search_without_the_closed_shop


def install_site_search_guard():
	"""before_request: wrap the website search once per process. frappe.www.search imported `web_search` by name, so
	the page (/search?q=) and the method (get_search_results) both read the module's own copy."""
	try:
		import frappe.www.search as site_search
	except ImportError:  # Frappe 16 has no website search: nothing to guard there
		site_search = None
	if site_search and not getattr(site_search.web_search, "closes_the_shop", False):
		site_search.web_search = guard_site_search(site_search.web_search)
	install_old_shop_guards()


def install_old_shop_guards():
	"""The old shop's renderers answer before ours: on a site that runs Commera they step aside, for they name its products.
	Its maintenance page closes the shop as closure.py does; the veil over the whole website stays the old shop's."""
	for module, renderer, steps_aside in (
		# the old shop goes on answering while its products wait to be taken over
		(
			"webshop.webshop.seo.llms",
			"LlmsTxtRenderer",
			lambda page: closure.is_closed() or (get_closure() is not None and not takeover.is_awaited()),
		),
		("webshop.webshop.seo.feeds.google", "FeedRenderer", lambda page: closure.is_closed()),
		("webshop.webshop.catalogue.feed", "FeedRenderer", lambda page: closure.is_closed()),
		("webshop.webshop.partner_api.renderer", "PartnerApiRenderer", shuts_the_partner_api),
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


def shuts_the_partner_api(page) -> bool:
	from commera.commera_b2b.partner_api.renderer import is_shut  # the whole API, for the calls it gets

	return is_shut(page)


def install_guard(renderer, steps_aside):
	"""Wrap a renderer of the old shop once per process; a site where Commera sleeps keeps it whole."""
	can_render = renderer.can_render
	if getattr(can_render, "closes_the_shop", False):
		return

	@functools.wraps(can_render)
	def can_render_beside_commera(self):
		return can_render(self) and not (dormant.is_active() and steps_aside(self))

	can_render_beside_commera.closes_the_shop = True
	renderer.can_render = can_render_beside_commera


def is_open_path(path: str) -> bool:
	"""A page a shop for signed-in customers keeps for its visitor, in any language: where he signs in or
	signs up, one its address signs for, and in a shop for businesses where he asks for an account."""
	_language, rest = strip_language_prefix("/" + path.strip("/"), include_unpublished=True)
	open_paths = SIGN_IN_PATHS | SIGNED_PATHS
	if shop.is_business_only():
		open_paths |= {ACCOUNT_REQUEST_PATH}
	return (rest or path).strip("/") in open_paths


def stays_open(pages: set[str]) -> bool:
	"""Whether a shop for signed-in customers answers a visitor at an address, read as `pages`: a page kept
	open, or the website around the shop, so who asks for an account reads the terms and the contact in his language."""
	shop_pages = set(filter(is_shop_page, pages))
	return all(map(is_open_path, shop_pages)) or is_website_page(pages)


def takes_account_requests() -> bool:
	"""Whether a visitor of this shop finds the page where a professional asks for an account."""
	reason = get_standing_closure()
	return reason is None or (reason == "login" and shop.is_business_only())


def keep_open_links(items: list[dict]) -> list[dict]:
	"""The entries of a menu whose page opens to this visitor: a closed shop names none of its categories."""
	kept = []
	for item in items:
		links = keep_open_links(item["items"])
		opens = bool(item["url"]) and leads_to_an_open_page(item["url"])
		if opens or links:
			kept.append({**item, "url": item["url"] if opens else None, "items": links})
	return kept


def leads_to_an_open_page(url: str) -> bool:
	page = get_page_of_the_site(url)
	return page is None or get_closure_at({page}) is None


def get_page_of_the_site(url: str) -> str | None:
	"""The page an address opens here, None on another site."""
	address = urlsplit(url)
	if address.netloc and address.netloc != urlsplit(get_url()).netloc:
		return None
	return "/" + posixpath.normpath("/" + address.path.strip("/")).removesuffix(".html").strip("/")


def get_asked_pages(endpoint: str) -> set[str]:
	"""The page of this request as each renderer reads it: the address asked, the same without its
	language, and `endpoint`, what frappe made of it. They drop a space, a backslash, a "./" or an ".html" the address
	carries: judged as it is typed, "/products%20" was no page of the shop, and the list was drawn all the same."""
	paths = [endpoint]
	if getattr(frappe.local, "request", None):
		paths += [get_request_path(), get_route_path()]
	cleaned = (posixpath.normpath("/" + cstr(path).strip("/\\ ")).removesuffix(".html") for path in paths)
	return {"/" + path.strip("/\\ ") for path in cleaned}


def is_shop_page(page: str) -> bool:
	"""A page of the shop, whatever its capitals."""
	return any(
		upstream.is_storefront_path(path) or is_builder_theme_path(path) for path in {page, page.lower()}
	)


def is_old_shop_page(page: str) -> bool:
	"""A list, a category or a product the old shop still draws, at the address it always had."""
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
	"""A page of the website around the shop (its terms of sale, its contact, the request of an account)
	asked in a language of the shop. For upstream the prefix alone makes it a page of the shop; a shop for signed-in
	customers answers it as it answers the same page without the prefix."""
	for page in pages:
		language, rest = strip_language_prefix(page)
		if language and is_page_path(rest):
			others = (pages - {page}) | {rest}
			return not (any(map(is_shop_page, others)) or upstream.has_theme_page(rest, language.code))
	return False


def has_site_pages() -> bool:
	"""The website has pages of its own to list. site_sitemap imports this module."""
	from commera.site_sitemap import get_site_links

	return bool(get_site_links())


def get_login_url(home: str) -> str:
	"""The sign-in page, which then opens the page that was asked for: `home`, or one under it with what follows its « ? »."""
	asked = cstr(frappe.request.full_path).rstrip("?") if frappe.request else ""
	page = asked if asked.startswith((f"{home}/", f"{home}?")) else home
	return f"/login?redirect-to={quote(page, safe='/')}"


def get_closed_page_context(reason: str | None) -> dict:
	"""What every closed page shows of the shop. its own function: the dashboard's refusal is one of them
	(commera/www/commera.py)."""
	website_settings = frappe.get_cached_doc("Website Settings")
	return {
		"store_name": upstream.get_store_name(),
		"logo": website_settings.banner_image,
		"favicon": website_settings.favicon,
		"reason": reason,
		"contact": {},  # the page reads it for every reason
		# upstream's page says "en" whatever the language it is written in.
		"language": frappe.local.lang,
		"direction": "rtl" if is_rtl_language(frappe.local.lang) else "ltr",
	}


# What get_buying_closure answers: the pages that sell are closed, not the shop.
BUYING_REASONS = frozenset({"quote", "catalogue", "prices", "business"})


def render_closed_page(path: str, reason: str | None):
	"""The one page a shop closed for now, a shop not open yet and a shop that does not sell here answer with.
	upstream has the "not open yet" page alone; the reasons after it are ours (closure.py, guest_gates.py)."""
	words = closure.get_words() if reason == closure.CLOSED else {}
	# prices shown to nobody: signing in would change nothing, the page gives the shop's contact.
	no_price = reason == "prices" and guest_gates.shows_no_price()
	html = frappe.get_template("templates/storefront_private.html").render(
		{
			# the shop's name, logo and icon: what stood here moved to its own function.
			**get_closed_page_context(reason),
			"closed": words,
			"home_url": localized_url("/"),
			# whom to ask, for a quote request and for prices shown to nobody.
			"no_price": no_price,
			"contact": get_contact() if reason in ("quote", "catalogue") or no_price else {},
			"next": get_request_path() or path,
			# only the buying is closed: the products are still there to look at.
			"products_url": localized_url("/products") if reason in BUYING_REASONS else None,
			# where a business asks for its account, the page the sign-in of such a shop leads to as well.
			"account_request_url": localized_url(f"/{ACCOUNT_REQUEST_PATH}")
			if shop.is_business_only() and takes_account_requests() and visitor_request.can_request_account()
			else "",
		},
	)
	# 403: the page exists, for someone else (signed in, a business). 404: no such page here (quote, catalogue).
	# 503: "closed" for as long as asked, "unpublished" for a day.
	status = {"login": 403, "prices": 403, "business": 403, "quote": 404, "catalogue": 404}.get(reason, 503)
	headers = {"Cache-Control": "no-store", "X-Robots-Tag": "noindex"}
	if status == 503:
		headers["Retry-After"] = str(words.get("retry_after", 86400))
	return build_response(path, html, status, headers)


class DotSegmentPage(NotFoundPage):
	"""Added. No page has a ".." in its address, and a browser never sends one. The router looks for the
	file it leads to: "/feeds/../products/list" drew the list, and every gate read another address than the one drawn."""

	def __init__(self, path, http_status_code=None):
		# Made for every page of the site: what the 404 needs is read only when it is drawn.
		self.path = path

	def can_render(self):
		return any(".." in cstr(path).split("/") for path in (get_request_path(), self.path))

	def render(self):
		super().__init__(self.path)
		return super().render()


def get_buying_closure() -> str | None:
	"""Why the pages that sell are closed to this request: "quote" (requests, no orders), "catalogue" (products to look at) or
	"prices" (a visitor may not see what he would pay). Neoffice"""
	if guest_gates.takes_no_order():
		return guest_gates.get_buying_mode()
	if guest_gates.hides_prices():
		return "prices"
	# see guard_api_request.
	if shop.refuses_visitor_orders():
		return "business"
	return None


def get_buying_page(path: str) -> str:
	"""The address without its language: "cart/checkout"."""
	_language, rest = strip_language_prefix("/" + path.strip("/"), include_unpublished=True)
	return (rest or path).strip("/")


def is_buying_path(path: str) -> bool:
	return get_buying_page(path).split("/", 1)[0] in BUYING_SEGMENTS


def asks_for_a_quote(path: str) -> bool:
	"""Where nothing is sold, the page that asks for a quote stays, and the cart that is the request."""
	from commera.b2b.quote_requests import may_request

	page = get_buying_page(path)
	if page == QUOTE_PAGE:
		return may_request()
	return page not in PAYING_PAGES and guest_gates.has_request_cart()


def get_lowercase_address() -> str | None:
	"""Where a page request whose first segment has capitals goes, or None."""
	request = getattr(frappe.local, "request", None)
	if not request or request.method not in ("GET", "HEAD"):
		return None
	first, slash, rest = request.path.lstrip("/").partition("/")
	if first == first.lower() or first.lower() not in upstream.CASED_SEGMENTS:
		return None
	query = frappe.safe_decode(request.query_string)
	address = quote(f"/{first.lower()}{slash}{rest}")
	return f"{address}?{query}" if query else address


class StorefrontCaseRedirect:
	"""Added (guest_gates.py): see CASED_SEGMENTS."""

	def __init__(self, path, http_status_code=None):
		self.path = path

	def can_render(self):
		return get_lowercase_address() is not None

	def render(self):
		return Response(status=301, headers={"Location": get_lowercase_address()})


class ClosedBuyingPage:
	"""Added (guest_gates.py): the cart, the checkout and a cart link of a shop that takes quote
	requests, or whose prices a visitor may not see, say so instead of pricing what the visitor holds."""

	def __init__(self, path, http_status_code=None):
		self.path = path

	def can_render(self):
		# every reading of the address: "/cart%20" drew the cart of a shop that takes no order.
		pages = {page.lower() for page in get_asked_pages(self.path) if is_buying_path(page.lower())}
		if not pages or get_buying_closure() is None:
			return False
		return not all(asks_for_a_quote(page) for page in pages)

	def render(self):
		return render_closed_page(self.path, get_buying_closure())
