# //// Neoffice — added file (no upstream equivalent)
"""What a merchant chose for a visitor (prices, closed shop, how one buys, maintenance), read here for every surface: for
every shop in Commera Settings, for one on its Website Profile (shop.py). The stricter of the two applies."""

import frappe
from frappe import _
from frappe.utils import cint, cstr, format_datetime, get_datetime, now_datetime

from commera import shop
from commera.roles import COMMERA_ADMIN, COMMERA_USER
from commera.webshop_catalog import takeover

SETTINGS = "Commera Settings"
# The cart's on / off switch stays where the old shop keeps it: it leaves with the webshop's data, not before.
PURCHASE_SETTINGS = "Webshop Settings"
PURCHASE_OFF = "commera_purchase_switched_off"
# The choices a merchant makes in Commera Settings (webshop_catalog/fields.py makes the fields).
LOGIN_REQUIRED = "custom_login_required"
PRICES_SHOWN = "custom_prices_shown"
QUOTE_MODE = "custom_quote_mode"
MAINTENANCE = "custom_maintenance"
MAINTENANCE_MESSAGE = "custom_maintenance_message"
MAINTENANCE_ENDS = "custom_maintenance_ends"
MAINTENANCE_STAFF_KEPT_OUT = "custom_maintenance_staff_kept_out"
MAINTENANCE_TO_LOGIN = "custom_maintenance_to_login"
# Who sees the prices: the words of the Select, from the widest to the narrowest.
PRICES_EVERYONE, PRICES_SIGNED_IN, PRICES_NOBODY = "Everyone", "Signed-in customers", "Nobody"
PRICES_OPTIONS = (PRICES_EVERYONE, PRICES_SIGNED_IN, PRICES_NOBODY)
# Who walks through a shop in maintenance: the shop's own staff, who check what they change while it is closed to its
# customers, and those the webshop's own veil lets through.
BYPASS_ROLES = (COMMERA_ADMIN, COMMERA_USER, "System Manager", "Website Manager", "Administrator")
# The price sorts and filters of a grid: each one tells a visitor what a price is without showing it.
PRICE_SORTS = ("price_low", "price_high", "discount")
PRICE_FILTERS = ("min_price", "max_price", "has_discount", "min_discount")

OPEN, CATALOGUE, BUYING = "open", "catalogue", "buying"

# Every guest method by what it gives a visitor: a closed shop answers `open` ones only, hidden prices refuse
# `buying` ones to a visitor, quote mode to everyone. A method in none of these lists fails a test.
API_CLASSES = {
	OPEN: (
		# Sign in, sign up, one-time codes: how a visitor stops being one.
		"api.signup.send_checkout_otp",
		"api.signup.send_login_otp",
		"api.signup.send_signup_otp",
		"api.signup.verify_checkout_otp",
		"api.signup.verify_login_otp",
		"api.signup.verify_signup_otp",
		"api.storefront.auth.log_in",
		"api.storefront.auth.log_out",
		"api.storefront.auth.send_login_code",
		"api.storefront.auth.send_signup_code",
		"api.storefront.auth.sign_up",
		# Words, countries and address formats of the sign-in pages: no catalogue.
		"api.storefront.translations.get_translations",
		"localization.boot_translations.get_boot_translations",
		"api.storefront.shop.get_localization",
		"api.storefront.shop.list_countries",
		"api.storefront.shop.list_other_market_countries",
		"api.storefront.shop.get_address_format",
		"api.analytics.capture",
		# //// Neoffice — the request of a business account, sent from a closed shop: its method says where it is taken. A
		# //// form's token alone gives nothing, the method that receives its answers has a class of its own.
		"api.storefront.business_account.send_request",
		"api.storefront.guest_forms.open_form",
		# Asked by upstream's phone app before its sign-in: the shop's name, and no client, since none is registered here.
		"api.mobile.get_client_id",
		# The newsletter and an order a customer follows by the link of his email: they hold no catalogue.
		"api.storefront.shop.confirm_newsletter_subscription",
		"api.storefront.shop.subscribe_to_newsletter",
		# Opting out of a recovery email by the signed link of that email: it must work in a closed shop too.
		"api.checkout.confirm_abandoned_checkout_unsubscribe",
		"api.storefront.account.get_order",
		"api.storefront.orders.get_order_tracking",
		"api.storefront.orders.send_order_link",
		"api.shipping.get_order_tracking",
		"api.order_link.send_order_link",
		"api.utils.get_order_detail",
		# A quote its buyer opens, accepts, pays or declines by the link of its email (b2b/quote_access.py).
		"api.storefront.quotes.accept_quote",
		"api.storefront.quotes.download_quote",
		"api.storefront.quotes.get_quote",
		"api.storefront.quotes.set_quote_address",
		"api.storefront.wholesale.decline_quote",
		"api.storefront.wholesale.start_quote_payment",
		# What a payment provider or a carrier calls: a shop in maintenance still receives its payments.
		"commera_payment_gateways.api.handle_webhook",
		"commera_payment_gateways.api.return_from_gateway",
		"shipping.webhook.handle",
	),
	CATALOGUE: (
		"api.reviews.get_reviews",
		"api.search.typeahead",
		"api.utils.get_search_results",
		"api.storefront.collections.get_collection",
		"api.storefront.collections.get_collections",
		"api.storefront.images.get_resized_image",
		"api.storefront.questions.ask",
		"api.storefront.products.get_product",
		"api.storefront.products.get_products",
		"api.storefront.products.get_wishlist_prices",
		"api.storefront.quotes.request_quote",  # who may ask: b2b/quote_requests.may_request
		"api.storefront.neo_cart_suggestions.get_cart_suggestions",
		# What a card asks once the page is drawn: the sizes of a product, and the products this device has seen.
		"api.storefront.neo_product_cards.draw_seen",
		"api.storefront.neo_product_cards.get_choice",
		"api.storefront.neo_product_cards.get_seen",
		"api.storefront.neo_gift_card.get_frame",  # the drawing of the card its page sells
		"api.storefront.search.get_recommendations",
		"api.storefront.search.get_typeahead",
		"api.storefront.shop.get_page",
		"api.storefront.shop.get_shop",
		"api.storefront.shop.get_sitemap",
		"api.storefront.shop.list_pages",
	),
	BUYING: (
		"api.cart.get_detail_for_cart_items",
		"api.cart.update_variant",
		"api.cart.validate_cart_stock",
		"api.checkout.apply_shipping_rule",
		# The checkout's email field and the link of a recovery email both lead back to a cart that buys.
		"api.checkout.capture_checkout_email",
		"api.checkout.restore_abandoned_checkout",
		"api.payments.confirm_payment",
		"api.payments.initiate_checkout_with_mode",
		"api.payments.update_quotation_address",
		"api.server_cart.apply_discount_code",
		"api.server_cart.get_priced_server_cart",
		"api.server_cart.get_server_cart",
		"api.server_cart.remove_discount_code",
		"api.server_cart.sync_server_cart",
		"api.shipping.get_shipping_options",
		"api.shipping.set_delivery_option",
		"api.storefront.cart.add_discount_code",
		"api.storefront.cart.add_lines",
		"api.storefront.cart.claim_checkout_cart",
		"api.storefront.cart.get_cart",
		"api.storefront.cart.get_checkout_url",
		"api.storefront.cart.open_checkout",
		"api.storefront.cart.remove_discount_code",
		"api.storefront.cart.remove_lines",
		"api.storefront.cart.set_lines",
		"api.storefront.cart.update_lines",
		"api.storefront.checkout.complete",
		"api.storefront.checkout.get",
		"api.storefront.checkout.list_payment_methods",
		"api.storefront.checkout.list_pickup_locations",
		"api.storefront.checkout.list_shipping_options",
		"api.storefront.checkout.refresh",  # //// Neoffice — sdk/checkout.py
		"api.storefront.checkout.set_addresses",
		"api.storefront.checkout.set_shipping_option",
		"api.storefront.checkout.set_store_pickup",
		"api.storefront.checkout.start_payment",
		"commera_b2b.terms.accept_terms",
		# //// Neoffice — the shop's quick order (quick_order.py): its grid shows prices, its lines fill the cart.
		"quick_order.add_lines",
		"quick_order.get_matrix",
		"quick_order.resolve_code",
		"quick_order.search_references",
		# //// Neoffice — the calls of the old shop's quick-order page, led to it (old_shop_quick_order.py).
		"old_shop_quick_order.add_lines",
		"old_shop_quick_order.get_matrix",
	),
}
METHOD_CLASS = {f"commera.{method}": kind for kind, methods in API_CLASSES.items() for method in methods}
# Of the buying ones, those that fill a cart: a shop that sells on quotes keeps them, its cart becomes the request.
REQUEST_CART_METHODS = frozenset(
	f"commera.{method}"
	for method in (
		"api.cart.get_detail_for_cart_items",
		"api.cart.update_variant",
		"api.cart.validate_cart_stock",
		"api.server_cart.get_priced_server_cart",
		"api.server_cart.get_server_cart",
		"api.server_cart.sync_server_cart",
		"api.storefront.cart.add_lines",
		"api.storefront.cart.get_cart",
		"api.storefront.cart.remove_lines",
		"api.storefront.cart.set_lines",
		"api.storefront.cart.update_lines",
	)
)
CONFIRM_PAYMENT = "commera.api.payments.confirm_payment"

# //// Neoffice — the methods of the old shop's pages that read a price or fill a cart. A site that still holds the old
# //// app has them open to a visitor whatever the settings say: they are refused as the buying methods are.
OLD_SHOP_BUYING = (
	"webshop.webshop.shopping_cart.cart.apply_loyalty_points",
	"webshop.webshop.shopping_cart.cart.get_cart_quotation",
	"webshop.webshop.shopping_cart.cart.get_coupon_html",
	"webshop.webshop.shopping_cart.cart.get_loyalty_points_html",
	"webshop.webshop.shopping_cart.cart.remove_coupon_code",
	"webshop.webshop.shopping_cart.cart.remove_loyalty_points",
	"webshop.webshop.shopping_cart.cart.update_cart",
	"webshop.webshop.shopping_cart.cart.update_cart_address",
	"webshop.webshop.shopping_cart.product_info.get_product_info_for_website",
	"webshop.webshop.api.get_all_guest_product_info",
	"webshop.webshop.api.get_all_variants_info",
	"webshop.webshop.api.get_cart_recommendations",
	"webshop.webshop.api.get_discount_items_preview",
	"webshop.webshop.api.get_discounted_products",
	"webshop.webshop.api.get_item_groups_html",
	"webshop.webshop.api.get_product_filter_data",
	"webshop.webshop.api.get_product_price_info",
	"webshop.webshop.api.get_promotional_products",
	"webshop.webshop.api.get_variant_grid",
	"webshop.webshop.catalogue.sheet_api.product_sheet",
	"webshop.webshop.quick_order.api.add_lines",
	"webshop.webshop.quick_order.api.get_matrix",
	"webshop.webshop.quick_order.api.resolve_code",
	"webshop.webshop.quick_order.api.search_references",
	"webshop.webshop.variant_selector.utils.get_attributes_and_values",
	"webshop.webshop.variant_selector.utils.get_next_attribute_and_values",
	"webshop.templates.pages.product_search.get_category_suggestions",
	"webshop.templates.pages.product_search.get_product_list",
	"webshop.templates.pages.product_search.product_search",
	"webshop.templates.pages.product_search.search",
)


# What the merchant's settings say


def reset() -> None:
	"""Forget which fields the settings have (a test makes and drops a doctype or a field)."""
	frappe.local.commera_gate_fields = None


def get_rule(fieldname: str):
	"""A choice of the merchant in Commera Settings, as saved; None where the field is not made yet.
	Every box starts unticked: a box that started ticked would read unticked once the desk saves the form."""
	if fieldname not in _fields(SETTINGS):
		return None
	return frappe.get_cached_doc(SETTINGS).get(fieldname)


def get_purchase_switch():
	"""`enabled` of the webshop's settings (the cart on or off), or None where the webshop or the field is absent."""
	if "enabled" not in _fields(PURCHASE_SETTINGS):
		return None
	return frappe.get_cached_doc(PURCHASE_SETTINGS).get("enabled")


def _fields(doctype: str) -> dict[str, str | None]:
	"""{fieldname: default} of a settings doctype, read once for the request; {} where the doctype is absent."""
	known = getattr(frappe.local, "commera_gate_fields", None)
	if known is None:
		known = frappe.local.commera_gate_fields = {}
	if doctype not in known:
		known[doctype] = (
			{df.fieldname: df.default for df in frappe.get_meta(doctype).fields}
			if frappe.db.exists("DocType", doctype)
			else {}
		)
	return known[doctype]


def is_visitor() -> bool:
	return frappe.session.user == "Guest"


def get_prices_shown() -> str:
	"""Who the merchant shows prices to: everyone, signed-in customers only, or nobody."""
	return get_rule(PRICES_SHOWN) or PRICES_EVERYONE


def hides_public_prices() -> bool:
	"""The merchant hides prices from a visitor. What every visitor gets alike (a feed, a text file for the
	crawlers, a picture shared on a network) follows this, whoever asks."""
	# The webshop's site profile can switch it on for one domain, never off (webshop_settings.py).
	profile = getattr(frappe.local, "website_profile_doc", None)
	return get_prices_shown() != PRICES_EVERYONE or bool(profile and profile.get("hide_price_for_guest"))


def hides_prices() -> bool:
	"""This request may not see prices: a visitor's where the merchant hides them from visitors, and anyone's where
	he hides them from everyone (a signed-in customer included, as the old shop's « show price » off did)."""
	return shows_no_price() or (is_visitor() and hides_public_prices())


def shows_no_price() -> bool:
	"""The merchant shows prices to nobody: signing in would change nothing, so no page or message says to."""
	return get_prices_shown() == PRICES_NOBODY


def is_purchase_switched_off() -> bool:
	"""The merchant switched « online purchase » off (the theme's Sites strip, or the webshop's form)."""
	enabled = get_purchase_switch()
	return enabled is not None and not cint(enabled) and bool(cint(frappe.db.get_default(PURCHASE_OFF)))


def remember_purchase_switch(doc, method=None):
	"""Webshop Settings on_update: a cart never switched on takes orders, one switched off takes none."""
	before = doc.get_doc_before_save()
	if before and cint(before.enabled) != cint(doc.enabled):
		frappe.db.set_default(PURCHASE_OFF, 0 if cint(doc.enabled) else 1)


def get_buying_mode() -> str:
	"""How one buys in this request's shop: online, by a quote request, or not at all (a catalogue). A shop that never
	chose takes orders, as does a site without the fields."""
	mode = shop.get_buying_mode()
	return shop.QUOTE if mode == shop.ONLINE and takes_requests_everywhere() else mode


def takes_requests_everywhere() -> bool:
	"""Orders are requests in every shop: the merchant chose it, or the purchase was switched off."""
	return is_purchase_switched_off() or bool(cint(get_rule(QUOTE_MODE)))


def is_quote_mode() -> bool:
	return get_buying_mode() == shop.QUOTE


def has_request_cart() -> bool:
	"""A shop that sells on quotes keeps its cart: what is in it is asked for, not paid (b2b/quote_requests.py)."""
	if not is_quote_mode() or hides_prices():
		return False
	from commera.b2b.quote_requests import may_request

	return may_request()


def takes_no_order() -> bool:
	"""No cart and no payment here, for anyone: the shop takes requests, or only shows its products."""
	return get_buying_mode() != shop.ONLINE


def is_cart_closed() -> bool:
	"""The page draws no cart for this reader, and its script asks for none: the cart methods would refuse them."""
	return (takes_no_order() and not has_request_cart()) or hides_prices() or shop.refuses_visitor_orders()


def requires_sign_in() -> bool:
	"""The shop answers signed-in customers only."""
	return bool(cint(get_rule(LOGIN_REQUIRED))) or shop.requires_sign_in()


def is_in_maintenance() -> bool:
	return bool(cint(get_rule(MAINTENANCE)))


def can_bypass_maintenance() -> bool:
	"""A signed-in member of the staff, unless the merchant keeps them out too (the webshop's veil lets them in)."""
	if is_visitor() or cint(get_rule(MAINTENANCE_STAFF_KEPT_OUT)):
		return False
	return any(role in BYPASS_ROLES for role in frappe.get_roles(frappe.session.user))


def is_service_route() -> bool:
	"""The customer's service pages (a payment, a quotation to accept) stay open in maintenance (neoffice-maintenance#2171),
	the shop's own through `website_maintenance_open_routes`; the path has lost its language prefix by then."""
	request = getattr(frappe.local, "request", None)
	if not request:
		return False
	try:
		from frappe.website.path_resolver import customer_service_route
	except ImportError:
		# //// Neoffice — only our fork of Frappe 15 has that function: elsewhere (Frappe 16) the hook is read here, or a
		# //// buyer back from a payment would meet the maintenance page.
		path = request.path.strip("/ ")
		routes = {route.strip("/ ") for route in frappe.get_hooks("website_maintenance_open_routes")}
		return any(path == route or path.startswith(f"{route}/") for route in routes if route)
	return customer_service_route(request.path)


def get_closure() -> str | None:
	"""Why this request gets a closed page: "maintenance", "login" (the shop is for signed-in customers), or None."""
	if is_in_maintenance() and not can_bypass_maintenance() and not is_service_route():
		return "maintenance"
	# //// Neoffice — one shop of the ERP in maintenance (its Website Profile) while the others go on.
	if shop.is_in_maintenance() and not shop.sees_through_maintenance() and not is_service_route():
		return "maintenance"
	if is_visitor() and requires_sign_in():
		return "login"
	return None


def get_maintenance_context() -> dict:
	"""The words of the maintenance page: the merchant's message and, when he gave one, when the shop is back."""
	end_time = shop.get_maintenance_end() if shop.is_in_maintenance() else get_rule(MAINTENANCE_ENDS)
	remaining = None
	if end_time:
		remaining = max(int((get_datetime(end_time) - now_datetime()).total_seconds()), 0)
	return {
		"message": (shop.is_in_maintenance() and shop.get_maintenance_message())
		or get_rule(MAINTENANCE_MESSAGE)
		or _("We are currently performing scheduled maintenance. We'll be back shortly!"),
		"end_time": format_datetime(end_time) if end_time and remaining else None,
		"retry_after": remaining or 3600,
	}


def get_cache_suffix() -> str:
	"""Appended to the key of what the shop caches: a page or an answer cached for a visitor who may see prices must
	not be served to one who may not, and the other way round. Empty while no choice applies."""
	state = "".join(
		code
		for code, applies in (
			("p", hides_prices()),
			("q", is_quote_mode()),
			("o", get_buying_mode() == shop.CATALOGUE),
			("c", get_closure() is not None),
			("b", shop.refuses_visitor_orders()),
		)
		if applies
	)
	return f"~{state}" if state else ""


def get_hidden_price_text() -> str:
	"""What a text surface (a file for assistants, a markdown page) says where a visitor may not see a price."""
	return _("Price on request") if shows_no_price() else _("Sign in to see the price")


# Shaping what a visitor may not see


def strip_price_oracles(filters: dict | None, sort_by: str = "default") -> tuple[dict | None, str]:
	"""A grid without the price filters and sorts: "cheapest first" and "under 20" tell the price as well as a label."""
	if not hides_prices():
		return filters, sort_by
	if filters:
		filters = {key: value for key, value in filters.items() if key not in PRICE_FILTERS}
	return filters, "default" if sort_by in PRICE_SORTS else sort_by


def hide_card_prices(cards: list[dict]) -> list[dict]:
	"""A product card of the grid without its price, its crossed-out price or its discount."""
	if hides_prices():
		for card in cards:
			card.update(
				effective_price=None, sale_price=None, default_price=None, discount_percent=0, has_discount=0
			)
	return cards


# The API of the shop


def get_method_class(method: str) -> str | None:
	if method in OLD_SHOP_BUYING:
		# //// Neoffice — until it is taken over, the old shop sells by its own rules.
		return None if takeover.is_serving() else BUYING
	return METHOD_CLASS.get(method)


def fills_a_request(method: str) -> bool:
	return method in REQUEST_CART_METHODS and has_request_cart()


def confirms_a_quote(method: str) -> bool:
	"""The page a payment comes back to, for a quote the merchant sent: a shop that takes no order online, or hides its
	prices, is paid for its quotes. Whose payment it is stays checked (checkout/payments.validate_reference_owner)."""
	reference = cstr(frappe.form_dict.get("reference_id")) if method == CONFIRM_PAYMENT else ""
	if not reference:
		return False
	from commera.checkout.payments import get_gateway_payment_request, get_reference_quotation

	request = get_gateway_payment_request(reference)
	quotation = get_reference_quotation(request.ref_doctype, request.ref_docname) if request else reference
	return bool(quotation and frappe.db.get_value("Quotation", quotation, "commera_is_b2b_quote"))


def refuse(reason: str):
	"""Refuse the call of a visitor. Maintenance is a 503, the rest a 403 that says what to do."""
	if reason == "maintenance":
		raise frappe.SessionStopped(get_maintenance_context()["message"])
	messages = {
		"login": _("Sign in to use the shop."),
		"unpublished": _("The shop is not open yet."),
		"prices": _("This shop does not show its prices.")
		if shows_no_price()
		else _("Sign in to see the prices and order."),
		"quote": _("Orders are not taken online: send a quote request."),
		"catalogue": _("This shop shows its products and takes no orders online."),
		"business": _("This shop is reserved for approved business accounts. Sign in to order."),
	}
	frappe.throw(messages[reason], frappe.PermissionError)
