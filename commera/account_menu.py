# //// Neoffice — added file (no upstream equivalent): the shop's account holds what our account offered.
"""The shop's account menu is the portal's (same rows, same roles), with Commera's page where it replaced one.
Nothing moves where the active theme draws no account (components/account_shell.html)."""

from urllib.parse import urlencode

import frappe
from frappe import _
from werkzeug.wrappers import Response

from commera import closure
from commera.b2b.neo_settings import get_buyer_customer
from commera.b2b.settings import get_b2b_context
from commera.commera_b2b.partner_api import access
from commera.commera_b2b.reseller_catalogues import access as catalogues
from commera.commera_loyalty.account import has_own_cards
from commera.commera_loyalty.points import get_my_points
from commera.commera_loyalty.product import get_gift_card_offer
from commera.guest_gates import is_cart_closed
from commera.localization import get_route_path, url
from commera.shop_themes.doctype.shop_theme.shop_theme import get_render_theme_context
from commera.shop_themes.theme_resolver import find_theme_file
from commera.webshop_catalog import takeover

# Frappe 17 removed the Portal (frappe c98c6372): there is no portal menu to mirror there.
try:
	from frappe.website.utils import get_portal_sidebar_items

	HAS_PORTAL = True
except ImportError:
	HAS_PORTAL = False

	def get_portal_sidebar_items() -> list:
		return []


ACCOUNT_SHELL = "components/account_shell.html"
QUICK_ORDER_ROUTE = "/quick-order"
QUICK_ORDER_PAGE = "pages/quick_order.html"

# A portal page -> the key of the shop's page that replaced it.
REPLACED_PAGES = {
	"/orders": "orders",
	"/invoices": "invoices",
	"/shipments": "shipments",
	"/addresses": "address",
	"/my-addresses": "address",
	"/my_addresses": "address",
	"/address": "address",
	"/wishlist": "wishlist",
	"/gift-cards": "gift_cards",
	"/gift_cards": "gift_cards",
	"/loyalty-points": "loyalty_points",
	"/loyalty_points": "loyalty_points",
}


# The pages a theme may not draw yet (a copy made before them): there the portal's own page stays.
PAPER_PAGES = {
	"invoices": ("/invoices", "/account/invoices", "pages/account/invoices.html"),
	"shipments": ("/shipments", "/account/shipments", "pages/account/shipments.html"),
}

# The portal's pages that stay beside a page of the shop, and wear its entry of the menu: one invoice, one parcel, the
# account's own page (its password, its connected apps).
PORTAL_ROUTES = {"profile": "/me", **{key: route for key, (route, _address, _page) in PAPER_PAGES.items()}}


def shop_account_is_on() -> bool:
	"""Whether the shop's theme draws an account of its own, which is where the portal's pages move."""
	if takeover.is_awaited():
		return False  # the orders are still the old shop's (webshop_catalog/takeover.py)
	theme = get_render_theme_context()
	return bool(theme["theme_name"] and find_theme_file(theme["dirs"], ACCOUNT_SHELL))


def theme_draws(template: str) -> bool:
	theme = get_render_theme_context()
	return bool(theme["theme_name"] and find_theme_file(theme["dirs"], template))


def is_turned_off(route: str) -> bool:
	"""Whether the merchant took this page out of the portal's menu (Portal Settings): the shop keeps it out too."""
	if not HAS_PORTAL:
		return False
	settings = frappe.get_cached_doc("Portal Settings")
	rows = [
		row for row in [*settings.get("menu", []), *settings.get("custom_menu", [])] if row.route == route
	]
	return bool(rows) and not any(row.enabled for row in rows)


def is_portal_customer() -> bool:
	"""A signed-in website user. The office keeps the portal's pages: its order list shows every order it may read."""
	user = frappe.session.user
	return user != "Guest" and frappe.get_cached_value("User", user, "user_type") == "Website User"


def get_shop_pages() -> dict:
	"""The shop's account pages this shopper has, as {key: (label, address)}. Gift cards and points only where
	Commera sells or holds them: elsewhere the old shop's pages stay, so that nothing the customer had is lost."""
	pages = {
		"orders": (_("Orders"), url("/account/orders")),
		"address": (_("Addresses"), url("/account/address")),
		"wishlist": (_("Wishlist"), url("/account/wishlist")),
		"profile": (_("Profile"), url("/account/profile")),
	}
	labels = {"invoices": _("Invoices"), "shipments": _("Deliveries")}
	for key, (portal_route, address, template) in PAPER_PAGES.items():
		# The ERP's bare list of parcels was off on our sites before the shop had this page: that says nothing of it.
		if theme_draws(template) and (key == "shipments" or not is_turned_off(portal_route)):
			pages[key] = (labels[key], url(address))
	if get_my_points():
		pages["loyalty_points"] = (_("Loyalty points"), url("/account/loyalty-points"))
	if get_gift_card_offer() or has_own_cards():
		pages["gift_cards"] = (_("Gift cards"), url("/account/gift-cards"))
	# //// Neoffice — upstream's account shell lists the wholesale quotes (an approved buyer, quotes allowed) and the
	# wholesale application (b2b on) as menu rows; this menu replaced that shell's list, so it carries them too.
	# Nothing to remove while upstream keeps those two rows in components/account_shell.html.
	b2b = get_b2b_context()
	# //// Neoffice — a withdrawn buyer keeps the way back to their quotes; and "Quotes" read "Devis" like the
	# //// ERP's own quotations in the same menu, so the shop's entry names the requests.
	from commera.b2b.neo_quotes import has_buyer_quotes

	if b2b["quotes_enabled"] or has_buyer_quotes():
		pages["quotes"] = (_("Quote requests"), url("/account/quotes"))
	if b2b["enabled"]:
		pages["wholesale"] = (_("Wholesale"), url("/b2b/apply"))
	# //// Neoffice — a reseller's catalogues, where the merchant gave them that.
	if theme_draws("pages/account/catalogues.html") and catalogues.shows_page(get_buyer_customer()):
		pages["catalogues"] = (_("Catalogues"), url("/account/catalogues"))
	# //// Neoffice — the buyer's API access: a pro account or a customer the shop gave an access to, where the API is open.
	if access.page_is_open_to(get_buyer_customer()):
		pages["api_access"] = (_("API access"), url("/account/api-access"))
	return pages


def get_portal_items() -> list:
	"""The portal menu as the site's account draws it: the rows this account may see, renamed, moved and filtered. The account's
	frame is the interface's app's; on a bench without it, the old shop's app holds the same rules."""
	items = get_portal_sidebar_items()
	installed = frappe.get_installed_apps()
	if "neoffice_theme" in installed:
		from neoffice_theme.customer_account.menu import adapt_menu, heal_stale_roles
	elif "webshop" in installed:
		from webshop.webshop.utils.account_menu import adapt_menu, heal_stale_roles
	else:
		return items

	if heal_stale_roles(frappe.session.user):
		items = get_portal_sidebar_items()
	return adapt_menu(items)


def quick_order_is_offered() -> bool:
	"""//// Neoffice — the quick order: the shop's own page where the theme draws it (quick_order.py), the old shop's page,
	which fills the shop's cart, where it does not (old_shop_quick_order.py): none where the cart is closed."""
	from commera import old_shop_quick_order, quick_order

	if theme_draws(QUICK_ORDER_PAGE):
		return quick_order.is_offered()
	return not is_cart_closed() and old_shop_quick_order.is_offered()


def get_account_menu() -> list[dict]:
	"""The signed-in shopper's account menu: orders first, then the portal's rows with the shop's page in place of
	each one it replaced, the shop's other pages, the quick order and the profile. Each address once."""
	if frappe.session.user == "Guest":
		return []

	from commera.neo_storefront_access import leads_to_an_open_page

	pages, closed = get_shop_pages(), closure.is_closed()
	entries = [_shop_entry("orders", pages)]
	if "quotes" in pages:
		entries.append(_shop_entry("quotes", pages))
	for item in get_portal_items():
		route = item.get("route")
		key = REPLACED_PAGES.get(route)
		if key in pages:
			entries.append(_shop_entry(key, pages))
		else:
			title = item.get("title")
			entries.append(frappe._dict(key=route, label=_(title), title=title, route=route))
	entries += [
		_shop_entry(key, pages)
		for key in (
			*PAPER_PAGES,
			"address",
			"wishlist",
			"loyalty_points",
			"gift_cards",
			"wholesale",
			"catalogues",
			"api_access",
		)
		if key in pages
	]
	if quick_order_is_offered():
		label = _("Quick order")
		entries.append(frappe._dict(key="quick_order", label=label, title=label, route=QUICK_ORDER_ROUTE))
	entries.append(_shop_entry("profile", pages))

	first_of_each_address = {}
	for entry in entries:
		# A shop closed for now shuts the pages that show its products: the wish list, the catalogues, the quick order.
		if not closed or leads_to_an_open_page(entry.route):
			first_of_each_address.setdefault(entry.route, entry)
	return list(first_of_each_address.values())


def _shop_entry(key: str, pages: dict) -> dict:
	label, route = pages[key]
	return frappe._dict(key=key, label=label, title=label, route=route)


class OldAccountPageRenderer:
	"""A portal page the shop replaced sends a signed-in customer to the shop's page."""

	def __init__(self, path, http_status_code=None):
		self.path = path
		self.target = None

	def can_render(self):
		# Every request of the website comes through here: the address is read before the session is.
		request = getattr(frappe.local, "request", None)
		if not request or request.method != "GET":
			return False
		self.target = get_replacement(get_route_path())
		return bool(self.target)

	def render(self):
		return Response(status=302, headers={"Location": self.target, "Cache-Control": "no-store"})


def get_replacement(path: str) -> str | None:
	"""Where the portal page at `path` lives now for this session, or None when it stays."""
	route = "/" + path.strip("/")
	order_name = route.removeprefix("/orders/") if route.startswith("/orders/") else None
	key = "address" if route.startswith("/address/") else REPLACED_PAGES.get(route)
	if not (order_name or key) or not is_portal_customer() or not shop_account_is_on():
		return None
	if order_name:
		return url("/account/orders/detail") + "?" + urlencode({"order_id": order_name})
	page = get_shop_pages().get(key)
	return page[1] if page else None


def wears_the_shops_menu(context) -> bool:
	"""A customer's pages, and for the office those of the account alone: a page with a menu of its own keeps it."""
	return is_portal_customer() or (frappe.session.user != "Guest" and bool(context.get("account_shell")))


def update_website_context(context):
	"""The portal's pages draw the same menu as the shop's account, so nobody loses their way back."""
	if not wears_the_shops_menu(context) or not shop_account_is_on():
		return

	request = getattr(frappe.local, "request", None)
	if request and request.path.rstrip("/") == QUICK_ORDER_ROUTE:
		# A page with no side menu: its breadcrumb leads back.
		context["parents"] = [{"name": _("My Account"), "route": url("/account/orders")}]
		return

	if context.get("sidebar_items") or context.get("show_sidebar"):
		# An invoice still opens on the portal's page: the frame marks the entry there by `documents_route`.
		rows = {
			entry.key: frappe._dict(
				title=entry.title,
				route=entry.route,
				documents_route=PORTAL_ROUTES.get(entry.key),
			)
			for entry in get_account_menu()
		}
		# As the shop's pages end theirs (components/account_shell.html). Given apart: a frame that does not know them keeps
		# Frappe's "My account" link, which closes its menu. "/logout" is Frappe's page that signs out.
		closing = [rows.pop("profile", None), frappe._dict(title=_("Log out"), route="/logout")]
		context["sidebar_items"] = list(rows.values())
		context["sidebar_closing_items"] = [row for row in closing if row]
