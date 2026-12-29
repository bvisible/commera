# //// Neoffice — added file (no upstream equivalent)
"""While the webshop's products wait to be taken over (webshop_catalog/takeover.py), its product pages, its cart and its
list at the addresses both shops answer; afterwards, none of its pages. Dies with the webshop."""

import frappe
from frappe.website.page_renderers.document_page import DocumentPage
from frappe.website.page_renderers.template_page import TemplatePage
from frappe.website.page_renderers.web_form import WebFormPage
from frappe.website.path_resolver import PathResolver
from frappe.website.utils import build_response
from werkzeug.wrappers import Response

from commera import closure, listed_addresses, neo_storefront_access, site_home
from commera.localization.resolver import get_route_path
from commera.shop_themes.theme_resolver import get_theme_not_found_html
from commera.webshop_catalog import takeover

LIST = "products"
CART = "cart"
# What Frappe makes of "/" where the site chose no home.
HOME = "index"
OLD_LIST = "/all-products"
QUICK_ORDER = "quick-order"
# The pages it sells by, beside its lists (neo_storefront_access.OLD_SHOP_SEGMENTS). Its papers and its payments stay.
SELLING_PAGES = frozenset(
	{"brands", "checkout", "checkout-b2b", "checkout_b2b", "product_search", "wishlist"}
)


class OldShopPage:
	"""Asked before the closed page of this shop (hooks.py page_renderer)."""

	def __init__(self, path, http_status_code=None):
		self.http_status_code = http_status_code
		self.path = path
		self.page = None

	def can_render(self):
		if site_home.is_kept():
			return False
		path = get_route_path().strip("/") or self.path.strip("/").replace(site_home.BESIDE_THE_SITES, HOME)
		if path.split("/", 1)[0] not in (LIST, CART, HOME) or not takeover.is_serving():
			return False
		# Closed, its list, its products and its cart meet the closed page of the shop (closure.py), the home its way to it.
		if path != HOME and closure.is_closed():
			return False
		if path in (LIST, HOME):
			return True
		if path == CART:
			self.page = TemplatePage(CART, self.http_status_code)
		elif path.startswith(LIST + "/"):
			self.page = DocumentPage(path, self.http_status_code)
		return bool(self.page and self.page.can_render())

	def render(self):
		if self.page:
			return self.page.render()
		address = f"{getattr(frappe.local, 'language_prefix', None) or ''}{OLD_LIST}"
		if query := frappe.safe_decode(frappe.local.request.query_string):
			address += f"?{query}"
		return Response(status=302, headers={"Location": address, "Cache-Control": "no-store"})


class SilentShopPage:
	"""Asked after the pages of this shop (hooks.py page_renderer), once it is open: at an address only the webshop would still
	draw, the price is nobody's and the cart is read by nobody. It is a page nobody knows, until the webshop serves again."""

	def __init__(self, path, http_status_code=None):
		self.path = path

	def can_render(self):
		if not listed_addresses.is_webshop_installed() or takeover.is_serving():
			return False
		return any(
			is_the_webshops(page.strip("/")) for page in neo_storefront_access.get_asked_pages(self.path)
		)

	def render(self):
		# Frappe's own NotFoundPage notes the address as unknown: the webshop would not get it back.
		if html := get_theme_not_found_html(get_route_path()):
			return build_response("404", html, 404, {"Cache-Control": "no-store"})
		return TemplatePage("404", 404).render()


def is_the_webshops(route: str) -> bool:
	"""Whether the webshop draws that address. Frappe asks the documents that have a page of their own before the templates."""
	from commera import account_menu  # it loads the themes

	document = DocumentPage(route)
	page = route.split("/", 1)[0]
	if document.can_render():
		is_theirs = document.doctype in neo_storefront_access.OLD_SHOP_DOCTYPES
	elif page == QUICK_ORDER and account_menu.shop_account_is_on():
		is_theirs = False  # it fills the cart of this shop (old_shop_quick_order.py)
	else:
		is_theirs = page in SELLING_PAGES or neo_storefront_access.is_old_shop_page(route)
	return is_theirs and not any(
		renderer(route).can_render() for renderer in (*get_renderers_of_the_other_apps(), WebFormPage)
	)


def get_renderers_of_the_other_apps() -> list:
	"""Asked before any document, but after this file when their app was installed later: the Builder's, one page of which may
	answer a whole family of addresses."""
	renderers = PathResolver.get_custom_page_renderers()
	return [page for page in renderers if page.__module__.split(".")[0] not in ("commera", "webshop")]
