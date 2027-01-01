# //// Neoffice — added file (no upstream equivalent)
"""What "/" opens: the page the website calls its home, else the home of the shop's theme, as upstream does.
The merchant of a website with a home can give "/" to the shop, one shop at a time."""

import frappe
from frappe.utils import cint, cstr

from commera import shop
from commera.builder_themes.pages import BUILDER_PLACEHOLDER_PREVIEW, is_builder_installed

# Our field on the Website Profile: "/" is the shop's, whatever home the website has.
FIELD = "custom_shop_home"
PAGE, SITE, SHOP = "page", "website", "shop"
BUILDER_PAGE = "Builder Page"
# The theme's field that keeps a page of the website for one shop.
PAGE_SHOP = "neo_website_profile"
# Frappe's own name for "/": upstream gives it to the home of the shop, many a website to a page of its own.
ROOT = "index"
MARKDOWN_SUFFIX = ".md"
# That home where the website has a page at "index" too: Builder would answer with that page.
BESIDE_THE_SITES = "shop-home"
# What stands in the settings of a website where nobody chose a home.
UNCHOSEN = frozenset({"", ROOT, "home", "login", "me", "app", "desk"})


def open_root(request) -> str:
	"""before_request, on a request for "/": the page Frappe is told it is, the same whoever asks."""
	# "/index.md" describes the shop: a page of the website has no Markdown, whatever a request for "/" would rather read.
	route = None if request.path.endswith(MARKDOWN_SUFFIX) else get_route()
	request.commera_site_home = route
	if route:
		request.commera_markdown = None
		return route
	return BESIDE_THE_SITES if any(has_page_at_root(doctype) for doctype in get_page_types()) else ROOT


def is_kept() -> bool:
	"""Whether this request opens a page as its home: it asks for "/", and the theme of the shop does not answer."""
	return bool(getattr(getattr(frappe.local, "request", None), "commera_site_home", None))


def is_a_notice(path: str) -> bool:
	"""Whether Frappe draws its own page « message » in place of the page asked, as it does for a site in maintenance. The
	address asked is then not what it draws: read all the same, it had the shop answer its home page from a database an
	update was changing, instead of the page that says so."""
	return path == "message"


def is_the_websites() -> bool:
	"""Whether that page is the website's own: no gate closes it, when the page a shop chose for itself is the shop's."""
	return is_kept() and not get_chosen_route() and not (shop.get_shop() and has_its_own_home())


def leave_out_the_shops_text(response, request) -> None:
	"""after_request, once upstream has named the Markdown of "/" (markdown_pages/negotiation.py): it is not this page's."""
	if is_kept():
		links = response.headers.getlist("Link")
		response.headers.setlist("Link", [link for link in links if "text/markdown" not in link])


def get_chosen_route() -> str | None:
	"""The page chosen on the sheet of this request's shop."""
	return (shop.get_profile() or {}).get("home_route")


def is_given_to_the_shop() -> bool:
	return bool(cint(shop.get_own_rule(FIELD)))


def get_route() -> str | None:
	"""The route of the page "/" opens in this request's shop, or None: the home of the shop's theme."""
	if route := get_chosen_route():
		return route
	return None if is_given_to_the_shop() else (find(shop.get_profile()) or {}).get("route")


def find(profile) -> dict | None:
	"""The page the website calls its home, as the shop `profile` shows it: never a page of the shop, nor
	a route where the website shows nothing. A role's home page is its holder's alone."""
	for route in dict.fromkeys([*get_named(), ROOT]):
		page = get_page_at(route, profile)
		if page or route not in UNCHOSEN:
			return page or get_page_at(ROOT, profile)
	return None


def get_named() -> list[str]:
	"""What names the home of a visitor, in the order Frappe asks (website/utils.py, get_home_page), then the
	choice made in Builder, which Frappe does not hear where another app answers for it."""
	answers = frappe.get_hooks("get_website_user_home_page")[-1:]
	named = [frappe.get_attr(method)("Guest") for method in answers]
	named += frappe.get_hooks("website_user_home_page")[-1:] + frappe.get_hooks("home_page")[-1:]
	named += [frappe.get_cached_doc(settings).get("home_page") for settings in get_page_types().values()]
	return [cstr(route).strip("/ ") for route in named]


def get_page_types() -> dict[str, str]:
	"""What a page of the website is made of, and the settings that name its home."""
	return {"Web Page": "Website Settings"} | (
		{BUILDER_PAGE: "Builder Settings"} if is_builder_installed() else {}
	)


def has_page_at_root(doctype: str) -> bool:
	"""In any state: Builder answers « not found » there for a page kept for another shop."""
	return bool(frappe.db.exists(doctype, {"route": ROOT}))


def is_the_shops(route: str) -> bool:
	"""Whether `route` is a page of the shop, in any language: a website may name its own pages after one ("fr/home")."""
	# Not at the top: they import the routing, which imports this module.
	from commera.localization.resolver import strip_language_prefix
	from commera.neo_storefront_access import is_shop_page

	_language, page = strip_language_prefix(f"/{route}", include_unpublished=True)
	return is_shop_page(page)


def get_page_at(route: str, profile) -> dict | None:
	"""The page of the website at `route`, made in Builder or a Web Page, as the shop `profile` shows it. A shop beside the
	main one has a home of its own: only a page kept for it counts."""
	if route != ROOT and is_the_shops(route):
		return None
	name = (profile or {}).get("name")
	is_beside = bool(name) and not cint(profile.get("is_default")) and has_its_own_home()
	online = {"route": route, "published": 1}
	if is_builder_installed():
		of_one_shop = bool(name) and frappe.db.has_column(BUILDER_PAGE, PAGE_SHOP)
		fields = ["name", "page_title as title", "route", *([PAGE_SHOP] if of_one_shop else [])]
		if pages := frappe.get_all(BUILDER_PAGE, filters=online, fields=fields):
			shown_to = (name,) if is_beside else (None, "", name)
			return next((page for page in pages if page.get(PAGE_SHOP) in shown_to), None)
	return None if is_beside else frappe.db.get_value("Web Page", online, ["title", "route"], as_dict=True)


def has_its_own_home() -> bool:
	"""A shop that is not the main one: there is a main one, and the former shop no longer answers at every address."""
	from commera.webshop_catalog import takeover

	return bool(shop.get_default_name()) and not takeover.is_serving()


def get_preview() -> str | None:
	"""Builder's screenshot of the website's own home: unknown to builder_themes/pages.py."""
	chosen = (shop.get_profile() or {}).get("home_page")
	page = chosen or (find(shop.get_profile()) or {}).get("name")
	preview = page and frappe.db.get_value(BUILDER_PAGE, page, "preview")
	return preview if preview and preview != BUILDER_PLACEHOLDER_PREVIEW else None


# The choice of the merchant, on the sheet of a shop (api/admin/shops.py).


def describe(doc) -> dict:
	"""What the address of the shop opens ("page", "website" or "shop"), and the website's own home if any."""
	site = find(doc)
	opened = PAGE if doc.get("home_page") else SITE if site and not cint(doc.get(FIELD)) else SHOP
	return {"home": opened, "website_home": site and {"title": site.title or site.route, "route": site.route}}


def choose(doc, home: str) -> None:
	doc.home_page = None
	doc.set(FIELD, int(home == SHOP))
