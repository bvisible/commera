import re

import frappe
from frappe.model.document import Document

from commera.commera.doctype.commera_menu.commera_menu import SLOT_FIELDS, validate_menu_slot
from commera.shop_themes.doctype.shop_theme.shop_theme import clear_render_theme_context

DEFAULT_THEME = "Commera Standard"
# Bundled theme routes, matched on the path without its language prefix. Also seeded on install and
# migrate: a fresh install marks patches applied without running them.
DEFAULT_ROUTES = [
	{"url_pattern": r"^$", "template_path": "pages/index.html", "requires_auth": 0},
	{
		"url_pattern": r"^products$",
		"template_path": "pages/products/list.html",
		"requires_auth": 0,
	},
	{
		"url_pattern": r"^products/(?P<route>.+)$",
		"template_path": "pages/products/details.html",
		"requires_auth": 0,
	},
	{"url_pattern": r"^cart$", "template_path": "pages/cart/cart.html", "requires_auth": 0},
	# requires_auth 0 on purpose: the resolver's gate 403s before the controller can send a guest to the cart.
	{
		"url_pattern": r"^cart/checkout$",
		"template_path": "pages/cart/checkout.html",
		"requires_auth": 0,
	},
	{
		"url_pattern": r"^cart/recover$",
		"template_path": "pages/cart/recover.html",
		"requires_auth": 0,
	},
	# //// Neoffice — any buyer asks for a quote; the controller checks that the shop takes requests. The next pattern
	# //// leaves this address out: a cart link would read it as an item code.
	{"url_pattern": r"^cart/quote$", "template_path": "pages/cart/quote.html", "requires_auth": 0},
	{
		"url_pattern": r"^cart/(?!checkout$|recover$|quote$)(?P<codes>.+)$",  # //// Neoffice — quote, see above
		"template_path": "pages/cart/permalink.html",
		"requires_auth": 0,
	},
	{
		"url_pattern": r"^account/dashboard$",
		"template_path": "pages/account/dashboard.html",
		"requires_auth": 1,
	},
	{
		"url_pattern": r"^account/profile$",
		"template_path": "pages/account/profile.html",
		"requires_auth": 1,
	},
	{
		"url_pattern": r"^account/orders$",
		"template_path": "pages/account/orders/index.html",
		"requires_auth": 1,
	},
	# requires_auth 0 on purpose: a guest opens the private order link; the controller checks its key.
	{
		"url_pattern": r"^account/orders/detail$",
		"template_path": "pages/account/orders/detail.html",
		"requires_auth": 0,
	},
	# //// Neoffice — a gift card to print; the controller checks who may read its code.
	{
		"url_pattern": r"^account/orders/gift-card$",
		"template_path": "pages/account/orders/gift_card.html",
		"requires_auth": 0,
	},
	{
		"url_pattern": r"^track-order$",
		"template_path": "pages/track_order.html",
		"requires_auth": 0,
	},
	# //// Neoffice — the quick order. Without this row the old shop's page, at the same address, answered in its place.
	# //// requires_auth 0: a visitor orders too; the page itself asks for the sign-in where the shop wants one.
	{"url_pattern": r"^quick-order$", "template_path": "pages/quick_order.html", "requires_auth": 0},
	# Specific balance route must precede the tokenized <token> regex so "balance" is not matched as a token.
	{
		"url_pattern": r"^gift-cards/balance$",
		"template_path": "pages/gift_card_balance.html",
		"requires_auth": 0,
	},
	{
		"url_pattern": r"^gift-cards/(?P<token>[A-Za-z0-9_-]+)$",
		"template_path": "pages/gift_card.html",
		"requires_auth": 0,
	},
	{
		"url_pattern": r"^account/gift-cards$",
		"template_path": "pages/account/gift_cards.html",
		"requires_auth": 1,
	},
	{
		"url_pattern": r"^abandoned-checkout-unsubscribe$",
		"template_path": "pages/abandoned_checkout_unsubscribe.html",
		"requires_auth": 0,
	},
	# requires_auth 0 on purpose: this is the gateway return URL, so the page asks for the login itself.
	{
		"url_pattern": r"^account/orders/confirmation$",
		"template_path": "pages/account/orders/confirmation.html",
		"requires_auth": 0,
	},
	# //// Neoffice — TWINT has no hosted page: the shop shows the QR code itself (commera_swiss_payments).
	# //// requires_auth 0: a guest pays too, and the page's controller checks the payment is theirs.
	{"url_pattern": r"^twint-pay$", "template_path": "pages/twint_pay.html", "requires_auth": 0},
	{
		"url_pattern": r"^account/wishlist$",
		"template_path": "pages/account/wishlist.html",
		"requires_auth": 1,
	},
	# //// Neoffice — the shopper's loyalty points (commera_loyalty).
	{
		"url_pattern": r"^account/loyalty-points$",
		"template_path": "pages/account/loyalty_points.html",
		"requires_auth": 1,
	},
	{
		"url_pattern": r"^account/address$",
		"template_path": "pages/account/address.html",
		"requires_auth": 1,
	},
	{
		"url_pattern": r"^b2b/apply$",
		"template_path": "pages/b2b/apply.html",
		"requires_auth": 1,
	},
	# //// Neoffice — a visitor asks for a business account (needs the theme that files the request; the page answers 404 without it).
	{
		"url_pattern": r"^b2b/request$",
		"template_path": "pages/b2b/request.html",
		"requires_auth": 0,
	},
	# //// Neoffice — the buyer's API access, in their account (the page answers 404 to an account that may not have it).
	{
		"url_pattern": r"^account/api-access$",
		"template_path": "pages/account/api_access.html",
		"requires_auth": 1,
	},
	# //// Neoffice — a reseller's catalogues, in their account (each answers 404 to who may not make any).
	{
		"url_pattern": r"^account/catalogues$",
		"template_path": "pages/account/catalogues.html",
		"requires_auth": 1,
	},
	{
		"url_pattern": r"^account/catalogues/brand$",
		"template_path": "pages/account/catalogue_brand.html",
		"requires_auth": 1,
	},
	{
		"url_pattern": r"^account/catalogues/margins$",
		"template_path": "pages/account/catalogue_margins.html",
		"requires_auth": 1,
	},
	{
		"url_pattern": r"^account/catalogues/feeds$",
		"template_path": "pages/account/catalogue_feeds.html",
		"requires_auth": 1,
	},
	{
		"url_pattern": r"^account/catalogues/new$",
		"template_path": "pages/account/catalogue_new.html",
		"requires_auth": 1,
	},
	# //// Neoffice — the customer's invoices and deliveries, in the shop's account.
	{
		"url_pattern": r"^account/invoices$",
		"template_path": "pages/account/invoices.html",
		"requires_auth": 1,
	},
	# //// Neoffice — the page that pays one of them (invoice_payments.py).
	{
		"url_pattern": r"^account/invoices/pay$",
		"template_path": "pages/account/invoice_payment.html",
		"requires_auth": 1,
	},
	{
		"url_pattern": r"^account/shipments$",
		"template_path": "pages/account/shipments.html",
		"requires_auth": 1,
	},
	{
		"url_pattern": r"^account/quotes$",
		"template_path": "pages/account/quotes/index.html",
		"requires_auth": 1,
	},
	# //// Neoffice — requires_auth 0: a quote opens by the link of its e-mail; the controller checks its key.
	{
		"url_pattern": r"^account/quotes/detail$",
		"template_path": "pages/account/quotes/detail.html",
		"requires_auth": 0,  # //// Neoffice — see above
	},
	{
		"url_pattern": r"^account/login$",
		"template_path": "pages/account/login.html",
		"requires_auth": 0,
	},
	{
		"url_pattern": r"^account/signup$",
		"template_path": "pages/account/signup.html",
		"requires_auth": 0,
	},
	# requires_auth 0 on purpose: a published content page is public, and the controller is what lets
	# an editor preview an unpublished one.
	{
		"url_pattern": r"^page/(?P<route>.+)$",
		"template_path": "pages/shop_web_page.html",
		"requires_auth": 0,
	},
]

COMPILED_ROUTES_CACHE_KEY = "shop_theme_compiled_routes"


class ShopThemeSettings(Document):
	def validate(self):
		self.validate_routes()
		self.validate_menu_slots()

	def validate_routes(self):
		for row in self.get("routes") or []:
			try:
				re.compile(row.url_pattern)
			except re.error as error:
				frappe.throw(frappe._("Invalid regex in route {0}: {1}").format(row.url_pattern, error))

	def validate_menu_slots(self):
		# Only a changed slot, so an old wrong pick does not block saving the routes.
		for menu_type, fieldname in SLOT_FIELDS.items():
			menu = self.get(fieldname)
			if menu and self.has_value_changed(fieldname):
				validate_menu_slot(menu, menu_type)

	def on_update(self):
		clear_settings_cache()


def seed_default_routes():
	"""Add any missing default route; idempotent on url_pattern so custom routes survive."""
	settings = frappe.get_single("Shop Theme Settings")
	existing_patterns = {row.url_pattern for row in settings.routes}

	missing_routes = [route for route in DEFAULT_ROUTES if route["url_pattern"] not in existing_patterns]
	if not missing_routes:
		return

	for route in missing_routes:
		settings.append("routes", route)

	settings.save(ignore_permissions=True)


def clear_settings_cache():
	frappe.cache.delete_keys(COMPILED_ROUTES_CACHE_KEY)
	frappe.local.shop_theme_compiled_routes = None
	# The active theme lives on this Single, so the memoised render context is stale too.
	clear_render_theme_context()


def build_compiled_routes():
	settings = frappe.get_cached_doc("Shop Theme Settings")
	compiled = []
	for row in settings.get("routes") or []:
		try:
			pattern = re.compile(row.url_pattern)
		except re.error:
			continue
		compiled.append(
			{
				"pattern": pattern,
				"template_path": row.template_path,
				"requires_auth": bool(row.requires_auth),
			}
		)
	return {"routes": compiled, "dynamic_pages_enabled": bool(settings.dynamic_pages_enabled)}


def get_compiled_routes():
	# Memoised on frappe.local over redis too: regex compilation showed up hot per request.
	routes = getattr(frappe.local, "shop_theme_compiled_routes", None)
	if routes is None:
		routes = frappe.cache.get_value(COMPILED_ROUTES_CACHE_KEY, generator=build_compiled_routes)
		frappe.local.shop_theme_compiled_routes = routes
	return routes


def set_default_theme():
	settings = frappe.get_doc("Shop Theme Settings")
	settings.active_theme = DEFAULT_THEME
	settings.dynamic_pages_enabled = 1
	settings.save(ignore_permissions=True)
