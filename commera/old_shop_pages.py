# //// Neoffice — added file (no upstream equivalent)
"""While the webshop's products wait to be taken over (webshop_catalog/takeover.py), its product pages, its cart and its
list at the addresses both shops answer. Dies with the webshop."""

import frappe
from frappe.website.page_renderers.document_page import DocumentPage
from frappe.website.page_renderers.template_page import TemplatePage
from werkzeug.wrappers import Response

from commera import closure, site_home
from commera.localization.resolver import get_route_path
from commera.webshop_catalog import takeover

LIST = "products"
CART = "cart"
# What Frappe makes of "/" where the site chose no home.
HOME = "index"
OLD_LIST = "/all-products"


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
