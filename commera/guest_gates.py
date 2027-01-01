# //// Neoffice — added file (no upstream equivalent)
"""What a merchant chose for a visitor (prices, signed-in customers only, how one buys): for every shop in Commera Settings,
for one on its Website Profile (shop.py), the stricter of the two. A shop closed for now is closure.py's."""

import frappe
from frappe import _
from frappe.utils import cint, cstr

from commera import closure, shop
from commera.webshop_catalog import takeover

SETTINGS = "Commera Settings"
# The former shop's purchase was off when its products were brought over (webshop_catalog/migration.keep_catalogue_only).
PURCHASE_OFF = "commera_purchase_switched_off"
# The choices a merchant makes in Commera Settings (webshop_catalog/fields.py makes the fields).
LOGIN_REQUIRED = "custom_login_required"
PRICES_SHOWN = "custom_prices_shown"
QUOTE_MODE = "custom_quote_mode"
# Who sees the prices: the words of the Select, from the widest to the narrowest.
PRICES_EVERYONE, PRICES_SIGNED_IN, PRICES_NOBODY = "Everyone", "Signed-in customers", "Nobody"
PRICES_OPTIONS = (PRICES_EVERYONE, PRICES_SIGNED_IN, PRICES_NOBODY)
# The price sorts and filters of a grid: each one tells a visitor what a price is without showing it.
PRICE_SORTS = ("price_low", "price_high", "discount")
PRICE_FILTERS = ("min_price", "max_price", "has_discount", "min_discount")

OPEN, CATALOGUE, BUYING = "open", "catalogue", "buying"

# Every guest method, and the buying ones of a signed-in customer: a closed shop answers `open` ones only, hidden prices refuse
# `buying` ones to whoever may not see them, quote mode to everyone. A method that has no place fails a test.
API_CLASSES = {
	OPEN: (
		# Sign in, sign up, one-time codes: how a visitor stops being one.
		"api.storefront.auth.log_in",
		"api.storefront.auth.log_out",
		"api.storefront.auth.send_checkout_code",
		"api.storefront.auth.send_login_code",
		"api.storefront.auth.send_signup_code",
		"api.storefront.auth.sign_in_at_checkout",
		"api.storefront.auth.sign_up",
		# Words, countries and address formats of the sign-in pages: no catalogue.
		"api.storefront.translations.get_translations",
		"localization.boot_translations.get_boot_translations",
		"api.storefront.shop.get_localization",
		"api.storefront.shop.list_countries",
		"api.storefront.shop.list_other_market_countries",
		"api.storefront.shop.get_address_format",
		"api.storefront.analytics.capture",
		# //// Neoffice — the request of a business account, sent from a closed shop: its method says where it is taken. A
		# //// form's token alone gives nothing, the method that receives its answers has a class of its own.
		"api.storefront.business_account.send_request",
		"api.storefront.guest_forms.open_form",
		# Asked by upstream's phone app before its sign-in: the shop's name, and no client, since none is registered here.
		"api.mobile.get_client_id",
		# The newsletter and an order a customer follows by the link of his email: they hold no catalogue.
		"api.storefront.shop.subscribe_to_newsletter",
		# Opting out of a recovery email by the signed link of that email: it must work in a closed shop too.
		"api.storefront.abandoned_checkout.confirm_abandoned_checkout_unsubscribe",
		"api.storefront.account.get_order",
		"api.storefront.orders.get_order_tracking",
		"api.storefront.orders.send_order_link",
		# and the label or the slip of its return, by that same link
		"api.storefront.papers.download_return_paper",
		# A quote its buyer opens, accepts, pays or declines by the link of its email (b2b/quote_access.py).
		"api.storefront.quotes.accept_quote",
		"api.storefront.quotes.download_quote",
		"api.storefront.quotes.get_quote",
		"api.storefront.quotes.set_quote_address",
		"api.storefront.wholesale.decline_quote",
		"api.storefront.wholesale.start_quote_payment",
		# Doors of upstream that lead nowhere here: its gift card, an invitation to the team and a link to its cloud. Each
		# refuses by itself (sdk/gift_cards.py, api/admin/users.py, cloud/urls.py).
		"api.store_invite.join_store",
		"api.storefront.gift_cards.check_balance",
		"api.storefront.gift_cards.get_card_view",
		"cloud.link.verify_link",
		# What a payment provider or a carrier calls: a closed shop still receives its payments.
		"commera_payment_gateways.api.handle_webhook",
		"commera_payment_gateways.api.return_from_gateway",
		"shipping.webhook.handle",
	),
	CATALOGUE: (
		"api.storefront.reviews.get_reviews",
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
		"api.storefront.search.get_typeahead_cards",
		"api.storefront.shop.get_page",
		"api.storefront.shop.get_shop",
		"api.storefront.shop.get_sitemap",
		"api.storefront.shop.list_pages",
	),
	BUYING: (
		"api.storefront.browser_cart.get_detail_for_cart_items",
		"api.storefront.browser_cart.update_variant",
		"api.storefront.browser_cart.validate_cart_stock",
		"api.storefront.browser_checkout.apply_shipping_rule",
		# The checkout's email field and the link of a recovery email both lead back to a cart that buys.
		"api.storefront.abandoned_checkout.capture_checkout_email",
		"api.storefront.abandoned_checkout.restore_abandoned_checkout",
		"api.storefront.browser_checkout.confirm_payment",
		"api.storefront.browser_checkout.initiate_checkout_with_mode",
		"api.storefront.browser_checkout.update_quotation_address",
		"api.storefront.browser_cart.apply_discount_code",
		"api.storefront.browser_cart.get_server_cart",
		"api.storefront.browser_cart.remove_discount_code",
		"api.storefront.browser_cart.sync_server_cart",
		"api.storefront.browser_checkout.get_shipping_options",
		"api.storefront.browser_checkout.set_delivery_option",
		"api.storefront.cart.add_discount_code",
		"api.storefront.cart.add_lines",
		"api.storefront.cart.apply_code",
		"api.storefront.cart.claim_checkout_cart",
		"api.storefront.cart.get_cart",
		"api.storefront.cart.get_checkout_url",
		"api.storefront.cart.open_checkout",
		"api.storefront.cart.remove_discount_code",
		"api.storefront.cart.remove_gift_card",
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
		"api.storefront.payment_fields.open_fields",
		"commera_b2b.terms.accept_terms",
		# //// Neoffice — the shop's quick order (quick_order.py): its grid shows prices, its lines fill the cart.
		"quick_order.add_lines",
		"quick_order.get_matrix",
		"quick_order.resolve_code",
		"quick_order.search_references",
		# //// Neoffice — the calls of the old shop's quick-order page, led to it (old_shop_quick_order.py).
		"old_shop_quick_order.add_lines",
		"old_shop_quick_order.get_matrix",
		# Of a signed-in customer alone: the first three price a cart. Frappe itself refuses them to a visitor.
		"api.storefront.browser_checkout.generate_quotation_for_cart",
		"api.storefront.cart.adopt_cart",
		"api.storefront.neo_loyalty_points.set_cart_points",
		"api.storefront.cart.adopt_checkout_cart",
		"api.storefront.wholesale.set_checkout_po_number",
		"www.cart.checkout.refresh_checkout_cart",
	),
}
METHOD_CLASS = {f"commera.{method}": kind for kind, methods in API_CLASSES.items() for method in methods}
# Of the buying ones, those that fill a cart: a shop that sells on quotes keeps them, its cart becomes the request.
REQUEST_CART_METHODS = frozenset(
	f"commera.{method}"
	for method in (
		"api.storefront.browser_cart.get_detail_for_cart_items",
		"api.storefront.browser_cart.update_variant",
		"api.storefront.browser_cart.validate_cart_stock",
		"api.storefront.browser_cart.get_server_cart",
		"api.storefront.browser_cart.sync_server_cart",
		"api.storefront.cart.add_lines",
		"api.storefront.cart.adopt_cart",
		"api.storefront.cart.get_cart",
		"api.storefront.cart.remove_lines",
		"api.storefront.cart.set_lines",
		"api.storefront.cart.update_lines",
	)
)
CONFIRM_PAYMENT = "commera.api.storefront.browser_checkout.confirm_payment"
# The two calls of the page a payment comes back to: the old one, and the one of the shop's own theme.
PAYMENT_ENDINGS = frozenset({CONFIRM_PAYMENT, "commera.api.storefront.checkout.complete"})

# The buying calls a browser opens itself, on the way from a cart to the checkout (www/storefront-cart.html): refused, they go
# to the cart, whose page says why in the shop, where Frappe would draw its own « Not Permitted ».
OPENED_BY_THE_BROWSER = frozenset(
	f"commera.api.storefront.cart.{name}"
	for name in ("adopt_checkout_cart", "claim_checkout_cart", "open_checkout")
)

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


def is_catalogue_everywhere() -> bool:
	"""The former shop showed its products with its online purchase off: nothing is bought in any shop, until one of them
	leaves that rule (api/admin/shops.leave_the_rules_of_the_store)."""
	return bool(cint(frappe.db.get_default(PURCHASE_OFF)))


def get_buying_mode() -> str:
	"""How one buys in this request's shop: online, by a quote request, or not at all (a catalogue). A shop that never
	chose takes orders, as does a site without the fields."""
	return apply_the_rule_of_every_shop(shop.get_buying_mode())


def apply_the_rule_of_every_shop(mode: str) -> str:
	"""A shop that sells online takes the stricter rule made for all of them: a catalogue, or orders that are requests."""
	if mode != shop.ONLINE:
		return mode
	if is_catalogue_everywhere():
		return shop.CATALOGUE
	return shop.QUOTE if cint(get_rule(QUOTE_MODE)) else mode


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
	return (
		(takes_no_order() and not has_request_cart())
		or hides_prices()
		or shop.refuses_visitor_orders()
		or closure.is_closed()
	)


def requires_sign_in() -> bool:
	"""The shop answers signed-in customers only."""
	return bool(cint(get_rule(LOGIN_REQUIRED))) or shop.requires_sign_in()


def asks_to_sign_in() -> bool:
	"""This request is a visitor's, in a shop that answers signed-in customers only."""
	return is_visitor() and requires_sign_in()


def get_closure() -> str | None:
	"""Why this request meets a closed page: the shop is closed for now (closure.py), it is for signed-in customers
	("login"), or None."""
	if closure.is_closed():
		return closure.CLOSED
	return "login" if asks_to_sign_in() else None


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


def sells(method: str, kind: str | None) -> bool:
	"""Whether a call tells what the shop sells or buys there: all of them shut with it, a signed-in customer's too, and
	those of the old shop for as long as it is installed."""
	return (
		kind in (CATALOGUE, BUYING)
		or method in closure.CUSTOMER_METHODS
		or method in closure.OLD_SHOP_METHODS
		or method in OLD_SHOP_BUYING
	)


def fills_a_request(method: str) -> bool:
	return method in REQUEST_CART_METHODS and has_request_cart()


def read_payment(method: str) -> tuple:
	"""(the payment opened, its quotation) of the page a payment comes back to; (None, "") for every other call."""
	reference = cstr(frappe.form_dict.get("reference_id")) if method in PAYMENT_ENDINGS else ""
	if not reference:
		return None, ""
	from commera.checkout.payments import get_gateway_payment_request, get_reference_quotation

	request = get_gateway_payment_request(reference)
	return request, get_reference_quotation(
		request.ref_doctype, request.ref_docname
	) if request else reference


def ends_a_payment(method: str) -> bool:
	"""What a shop that is closed, or sells nothing online, still answers of its checkout: a payment opened before, a quote
	sent, an order already placed. A cart nobody opened a payment for is ordered by no address: cash on delivery and a
	transfer would be, there. Whose payment it is stays checked (checkout/payments.validate_reference_owner)."""
	request, quotation = read_payment(method)
	if request:
		return True
	row = quotation and frappe.db.get_value(
		"Quotation", quotation, ["docstatus", "commera_is_b2b_quote"], as_dict=True
	)
	if not row:
		return False
	return cint(row.docstatus) == 1 or bool(cint(row.commera_is_b2b_quote)) or was_about_to_order(quotation)


def was_about_to_order(quotation: str) -> bool:
	"""The former shop took its site back (way_back.py) between the choice of a transfer or of cash and its confirmation."""
	from commera.sdk.checkout import get_payment_mode

	return takeover.is_between_two_shops() and bool(get_payment_mode(quotation))


def ends_the_cart_of_a_closed_shop(method: str) -> bool:
	"""A cart filled in one shop, closed since, and ordered at the address of another that is open."""
	_request, quotation = read_payment(method)
	if not quotation or not shop.has_profiles() or closure.is_team():
		return False
	name = frappe.db.get_value("Quotation", quotation, shop.STAMP_FIELD) or shop.get_default_name()
	return bool(name and closure.find(frappe.get_cached_doc(closure.PROFILE, name)))


class OrderedTooLate(frappe.SessionStopped):
	"""Not a 503: the page a buyer comes back to asks again and again at one, and never tells them why."""

	http_status_code = 409


def refuse(reason: str, method: str = ""):
	"""Refuse the call of a visitor. A shop closed for now is a 503, the rest a 403 that says what to do."""
	if method in OPENED_BY_THE_BROWSER:
		from commera.localization import url
		from commera.localization.routing import StorefrontRedirect

		raise StorefrontRedirect(url("/cart"), 303)
	if reason == closure.CLOSED:
		words = closure.get_words()["message"]
		if method in PAYMENT_ENDINGS:
			frappe.throw(f"{words} {_('Your order was not placed.')}", OrderedTooLate)
		frappe.throw(words, frappe.SessionStopped)
	messages = {
		"login": _("Sign in to use the shop."),
		"unpublished": _("The shop is not open yet."),
		"prices": _("This shop does not show its prices.")
		if shows_no_price()
		else _("Sign in to see the prices and order."),
		"quote": _("Orders are not taken online: send a quote request."),
		"catalogue": _("This shop shows its products and takes no orders online."),
		"business": _("This shop is reserved for approved business accounts. Sign in to order."),
		"moved": get_way_to_this_shop,
	}
	said = messages[reason]
	frappe.throw(said() if callable(said) else said, frappe.PermissionError)


def get_way_to_this_shop() -> str:
	"""What a page of the former shop, left open in a browser, says once this one has taken its place."""
	from commera.localization import url

	link = f'<a href="{url("/products")}">{_("See the shop")}</a>'
	return f"{_('This page belongs to our former shop, which takes no more orders.')} {link}"
