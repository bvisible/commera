# //// Neoffice — added file (no upstream equivalent)
"""The Builder's site header on the shop's pages, and the shop behind the Builder's icons.

A site has one header: the Builder's, set in one place. With `commera_builder_header` on, the shop's pages wear it
(sections/header.html), and its cart, search and account open the shop's own windows, or lead to its pages when
the visitor is on a page the shop does not render (the Builder's `shop_chrome_bridge` hook, builder/shop_bridge.py).
"""

from markupsafe import Markup

from commera import guest_gates  # //// Neoffice — see get_bridge
from commera.localization import url
from commera.webshop_catalog.keys import is_on

# //// Neoffice — a shop in quote mode takes no order: the bar's cart has nowhere to lead (guest_gates.py).
QUOTE_MODE_STYLE = "<style>.header-icon--cart{display:none}</style>"


def builder_header_on() -> bool:
	"""Whether the site's pages wear the Builder's header (a Jinja method of the shop's header section)."""
	return is_on("builder_header")


def get_bridge(shop_page: bool = False) -> dict | None:
	"""What the Builder's header needs to lead its cart, search and account to the shop; None while the key is off.

	`shop_page` is true when the shop renders the page: its SDK is loaded already, so it is not sent again."""
	if not builder_header_on():
		return None

	head_html = "" if shop_page else get_sdk_html()
	# //// Neoffice — the shop's pages say it in their header section; any other page says it here.
	if guest_gates.is_quote_mode() and not shop_page:
		head_html = Markup(head_html) + Markup(QUOTE_MODE_STYLE)  # nosemgrep: security.frappe-markup

	return {
		"name": "commera",
		"cart_url": url("/cart"),
		"search_url": url("/search"),
		"login_url": url("/account/login"),
		"account_url": url("/account/dashboard"),
		"orders_url": url("/account/orders"),
		"wishlist_url": url("/account/wishlist"),
		"head_html": head_html,
	}


def get_sdk_html() -> Markup:
	"""The storefront SDK a page that is not the shop's loads, so the Builder's cart reads the shop's cart."""
	from commera.shop_themes.storefront_header import render_storefront_header

	return Markup(render_storefront_header(webmcp=False))  # nosemgrep: security.frappe-markup
