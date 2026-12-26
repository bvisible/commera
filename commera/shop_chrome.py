# //// Neoffice — added file (no upstream equivalent)
"""One header for the site, the Builder's: the shop's pages wear it (sections/header.html), and its cart, search and
account lead to the shop through the Builder's `shop_chrome_bridge` hook (builder/shop_bridge.py)."""

from markupsafe import Markup

from commera import guest_gates  # //// Neoffice — see get_bridge
from commera.localization import url
from commera.shop_themes import shop_picture
from commera.webshop_catalog import takeover

# //// Neoffice — a shop that takes no order: the bar's cart has nowhere to lead (guest_gates.py).
NO_CART_STYLE = "<style>.header-icon--cart{display:none}</style>"


def builder_header_on() -> bool:
	"""Whether the site's pages wear the Builder's header: always (a Jinja method hooks.py names)."""
	return True


def get_bridge(shop_page: bool = False) -> dict | None:
	"""What the Builder's header needs to lead its cart, search and account to the shop.

	`shop_page` is true when the shop renders the page: its SDK is loaded already, so it is not sent again."""
	if takeover.is_awaited():
		return None  # the webshop still serves the site (webshop_catalog/takeover.py)
	head_html = "" if shop_page else get_sdk_html()
	# //// Neoffice — the shop's pages say it in their header section; any other page says it here.
	if guest_gates.is_cart_closed() and guest_gates.takes_no_order() and not shop_page:
		head_html = Markup(head_html) + Markup(NO_CART_STYLE)  # nosemgrep: security.frappe-markup

	return {
		"name": "commera",
		"cart_url": url("/cart"),
		# //// Neoffice — the list, where the shop's own search window opens: /search is Frappe's page, which finds no product.
		"search_url": url("/products"),
		"login_url": url("/account/login"),
		"account_url": url("/account/dashboard"),
		"orders_url": url("/account/orders"),
		"wishlist_url": url("/account/wishlist"),
		"head_html": head_html,
		# //// Neoffice — where the catalogue is listed: the Builder's menus, links and Nora aim here, not at /all-products.
		# //// The bare path: a menu or a page stores it, so it carries no language prefix.
		"catalogue_url": "/products",
		# //// Neoffice — the cart methods refuse this reader (guest_gates.py): the bar does not ask for its count. Nor in
		# //// the picture of a shop not open yet, whose bar keeps its cart icon.
		"cart_closed": guest_gates.is_cart_closed() or shop_picture.is_drawn(),
	}


def get_sdk_html() -> Markup:
	"""The storefront SDK a page that is not the shop's loads, so the Builder's cart reads the shop's cart."""
	from commera.shop_themes.storefront_header import render_storefront_header

	return Markup(render_storefront_header(webmcp=False))  # nosemgrep: security.frappe-markup
