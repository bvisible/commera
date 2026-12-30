# //// Neoffice — added file (no upstream equivalent). The terms of sale the buyer accepts before paying.
"""Where the shop names terms of sale, no payment starts before the buyer accepted them; the order keeps them."""

import re
from html import unescape
from inspect import signature
from urllib.parse import unquote, urlsplit

import frappe
from erpnext.setup.doctype.terms_and_conditions.terms_and_conditions import get_terms_and_conditions
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils import cint, get_url, now_datetime, strip_html
from frappe.utils.html_utils import sanitize_html
from frappe.website.page_renderers.document_page import DocumentPage
from frappe.website.page_renderers.not_found_page import NotFoundPage
from frappe.website.page_renderers.template_page import TemplatePage
from frappe.website.path_resolver import resolve_from_map

from commera.core import system_user_session
from commera.webshop_catalog import takeover

SETTING = "custom_checkout_terms"
ACCEPTED_FIELD = "custom_terms_accepted_on"
# The shop's own page of the terms the checkout makes a buyer accept (www/terms-and-conditions).
PAGE = "/terms-and-conditions"
ROUTE = PAGE.strip("/")
# Out of the theme's pages/: a file there answers at an address of its own name too.
THEME_PAGE = "keyed_pages/terms_of_sale.html"
# Its former French address: the theme leads it here, and the old shop's route rule sends the new one to it.
OLD_ROUTE = "cgv"
# A link to that page as a person types it in a menu: with or without a language, or by its former French address.
TYPED_LINK = re.compile(r"/?([a-z]{2}(-[a-z]{2})?/)?(terms-and-conditions|cgv)(\.html|/)?", re.IGNORECASE)


def get_terms_text(name: str | None) -> str:
	"""The text of a record, empty where there is nothing to read: the desk's editor leaves tags in an emptied field."""
	text = (name and frappe.db.get_value("Terms and Conditions", name, "terms")) or ""
	return text if "<img" in text or unescape(strip_html(text)).strip() else ""


def get_checkout_terms() -> str | None:
	"""The record the checkout makes a buyer accept. One without a text is no terms of sale: there is nothing to
	accept, the page answers 404 and nothing links it."""
	name = frappe.db.get_single_value("Commera Settings", SETTING)
	return name if get_terms_text(name) else None


def get_checkout_terms_text() -> str:
	"""Jinja, in the checkout: the text to accept, empty where the shop has none."""
	return sanitize_html(get_terms_text(get_checkout_terms()), always_sanitize=True)  # as their page does


def get_site_sales_terms() -> dict:
	"""Builder's `site_sales_terms` hook: the record the checkout makes a buyer accept, and its page. A shop without
	terms says so: an empty answer leaves the word to the former shop, whose page answers only while it serves."""
	if takeover.is_serving():
		return {}
	name = get_checkout_terms()
	return {"name": name, "address": PAGE if name else None}


def get_site_page() -> str | None:
	"""A page the merchant wrote on the site at the address, or at its former one: it answers while the shop has no
	terms."""
	filters = {"route": ("in", (ROUTE, OLD_ROUTE)), "published": 1}
	pages = dict(frappe.get_all("Web Page", filters=filters, fields=["route", "name"], as_list=True))
	return pages.get(ROUTE) or pages.get(OLD_ROUTE)


def is_terms_page_asked(path: str) -> bool:
	"""`path` is what the router made of the address: without its language, without .html, and through the route rule
	of the old shop where it is installed. The address the browser asked for would let those through to its page."""
	return path.strip("/") in (ROUTE, OLD_ROUTE)


class SalesTermsPage:
	"""The shop's terms of sale, ahead of the old shop's route rule that sends the same address to its own page."""

	def __init__(self, path, http_status_code=None):
		self.path = path
		self.http_status_code = http_status_code

	def can_render(self):
		# While the former shop serves, its own page answers: its buyers accept that text, not the one a takeover under way
		# has already written here.
		return (
			is_terms_page_asked(self.path)
			and not takeover.is_serving()
			and bool(get_checkout_terms() or get_site_page())
		)

	def render(self):
		if get_checkout_terms():
			return self.get_shop_page().render()
		page = DocumentPage(ROUTE, self.http_status_code)
		page.doctype, page.docname = "Web Page", get_site_page()
		return page.render()

	def get_shop_page(self):
		"""The text between the header and the footer of the shop's theme. A theme without such a page, or a shop
		without a theme, has the page of www."""
		# At the top of the file the theme's modules and the checkout, which reads this one, would import each other.
		from commera.shop_themes.doctype.shop_theme.shop_theme import get_render_theme_context
		from commera.shop_themes.theme_resolver import ThemePageRenderer, find_theme_file

		theme = get_render_theme_context()
		if not (theme["theme_name"] and find_theme_file(theme["dirs"], THEME_PAGE)):
			return TemplatePage(ROUTE, self.http_status_code or 200)
		page = ThemePageRenderer(ROUTE, self.http_status_code)
		page.theme_dirs, page.template_path = theme["dirs"], THEME_PAGE
		return page


class MissingSalesTermsPage(NotFoundPage):
	"""Without terms the address answers 404: past this renderer the old shop would show the text of its own setting,
	which no buyer accepts any more. Asked after SalesTermsPage."""

	def __init__(self, path, http_status_code=None):
		# Made for every page of the site: what the 404 needs is read only when it is drawn.
		self.path = path

	def can_render(self):
		# Until the webshop is taken over its buyers accept its own text (webshop_catalog/takeover.py).
		return is_terms_page_asked(self.path) and not takeover.is_awaited()

	def render(self):
		super().__init__(self.path)
		return super().render()

	def can_cache_404(self):
		# The merchant may write the text at any time, and the address answers from then on.
		return False


def has_terms_page(route: str = ROUTE) -> bool:
	"""Whether something answers at the address: the shop's terms, or a page of this site, at the former address too
	(the old shop's route rule leads one to the other)."""
	if get_checkout_terms() or get_site_page():
		return True
	if not frappe.db.exists("DocType", "Builder Page"):
		return False
	from builder.builder.doctype.builder_page.builder_page import find_page_with_path

	# Only our own Builder keeps a site per domain, and asks for it: the published one takes the address alone.
	site = {}
	if "website_profile" in signature(find_page_with_path).parameters:
		site["website_profile"] = getattr(frappe.local, "website_profile", None)
	return any(find_page_with_path(path, **site) for path in {ROUTE, route, resolve_from_map(ROUTE)})


def is_missing_terms_link(address: str | None) -> bool:
	"""A link of a menu, typed by hand, to the page of the terms while nothing answers there."""
	try:
		parts = urlsplit((address or "").strip())
	except ValueError:
		return False
	typed = TYPED_LINK.fullmatch(unquote(parts.path))
	if parts.scheme not in ("", "http", "https") or not typed:
		return False
	request = getattr(frappe.local, "request", None)
	if parts.netloc and parts.netloc not in (urlsplit(get_url()).netloc, request and request.host):
		return False
	return not has_terms_page(typed.group(3).lower())


def forget_the_pages(doc=None, method=None):
	"""The site and the shop keep the pages they draw for their visitors: the menus show or drop the link of the terms,
	so they are drawn again when the shop's terms change, or a page of the site at their address."""
	if doc is not None and not is_about_the_terms(doc, method):
		return
	from commera.storefront_cache import bump_shop

	clear_the_pages()
	frappe.db.after_commit.add(clear_the_pages)
	bump_shop()


def clear_the_pages():
	"""The published Builder keeps for an hour the page an address leads to, a deleted one included."""
	from frappe.website.utils import clear_website_cache

	clear_website_cache()
	if frappe.db.exists("DocType", "Builder Page"):
		from builder.builder.doctype.builder_page.builder_page import find_page_with_path

		find_page_with_path.clear_cache()


def is_about_the_terms(doc, method: str | None = None) -> bool:
	if doc.doctype == "Terms and Conditions":
		return doc.name == frappe.db.get_single_value("Commera Settings", SETTING)
	before = doc.get_doc_before_save()
	routes = {(page.get("route") or "").strip("/") for page in (doc, before) if page}
	if routes.isdisjoint((ROUTE, OLD_ROUTE)):
		return False
	# The site editor saves a draft at each pause of the hand: only a page that comes, goes or moves changes a menu.
	saved = doc.doctype == "Builder Page" and before and method != "on_trash"
	return not saved or any(doc.has_value_changed(field) for field in ("route", "published", "staging"))


def require_accepted_terms(quotation):
	terms = get_checkout_terms()
	if terms and not (quotation.get("tc_name") == terms and quotation.get(ACCEPTED_FIELD)):
		# //// Neoffice — refuse_payment moved from commera.api.payments to the checkout state module (upstream's decomposition).
		from commera.checkout_state import refuse_payment

		refuse_payment(_("Please accept the terms and conditions to place your order."), quotation.name)


def record_acceptance(quotation, accepted: bool = True):
	terms = get_checkout_terms()
	if not terms:
		return
	values = {ACCEPTED_FIELD: None}
	if accepted:
		# The buyer may not read the document itself; ERPNext renders it in its own sandbox.
		with system_user_session():
			text = get_terms_and_conditions(terms, quotation.as_dict())
		values = {"tc_name": terms, "terms": text, ACCEPTED_FIELD: now_datetime()}
	frappe.db.set_value("Quotation", quotation.name, values, update_modified=False)
	quotation.update(values)


# Guest checkout: only the caller's own cart, rate limited.
@frappe.whitelist(allow_guest=True, methods=["POST"])  # nosemgrep: guest-whitelisted-method
@rate_limit(limit=200, seconds=60 * 60)
def accept_terms(accepted: int = 1):  # permission-check: ok guest checkout, the caller's own cart only
	from commera.checkout_state import (
		cart_write_lock,  # //// Neoffice — moved out of commera.api.payments by upstream
	)
	from commera.sdk.checkout import get_open_checkout

	quotation = get_open_checkout()
	with cart_write_lock(quotation):
		record_acceptance(quotation, bool(cint(accepted)))
	return {"accepted": bool(cint(accepted))}
