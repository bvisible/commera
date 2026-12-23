# //// Neoffice — added file (no upstream equivalent): what a product card asks after the page is drawn.
import frappe
from frappe import _
from frappe.utils.data import cint, cstr

import commera
from commera.api.storefront import rate_limited_guest_api
from commera.api.storefront.neo_cart_suggestions import list_handles
from commera.sdk import catalog
from commera.sdk import format as formats
from commera.sdk.types import ProductCard
from commera.shop_themes.jinja_helpers import get_shop_theme_settings
from commera.shop_themes.render import render_themed_template
from commera.storefront_cache import PDP_DOMAINS, cached_guest_api
from commera.webshop_catalog import sold_units
from commera.webshop_catalog.product_page import describe_product_page, get_main_settings

PHOTO_WIDTH, SMALL_PHOTO_WIDTH, SWATCH_WIDTH = 640, 320, 64
MAX_SEEN = 12
# The window shows a size, its price and its stock: the description, the specifications and the films stay on the page.
SHOWN_OF_PRODUCT = ("id", "handle", "title", "color", "currency", "price", "options", "variants")
SHOWN_OF_SIZE = ("stock", "to_order", "notify", "awaited", "sold")
SEEN_CARDS = """{% from "components/macros/product_card.html" import product_card with context -%}
{% for product in products %}{{ product_card(product) }}{% endfor %}"""


@rate_limited_guest_api("GET", limit=600, seconds=60)
def get_choice(handle: str = "") -> dict:
	"""{product, page}: what a buyer needs to choose a size without leaving the list, as the product page says it."""
	handle = cstr(handle)
	return cached_guest_api(
		"neo_product_cards.get_choice",
		handle,
		PDP_DOMAINS,
		lambda: build_choice(handle),
		endpoint="commera.api.storefront.neo_product_cards.get_choice",
		ttl=60,
	)


def build_choice(handle: str) -> dict:
	product = catalog.get_product(handle)
	if not product:
		frappe.throw(_("Product {0} not found").format(handle), frappe.DoesNotExistError)
	page = describe_product_page(product, get_main_settings())
	shown = {name: product[name] for name in SHOWN_OF_PRODUCT}
	shown["photo"] = formats.image_url(next(iter(product["images"]), None), PHOTO_WIDTH)
	for option in shown["options"]:
		for value in option["values"]:
			if (swatch := value.get("swatch")) and swatch.get("image"):
				value["swatch"] = {**swatch, "image": formats.image_url(swatch["image"], SWATCH_WIDTH)}
	sizes = {
		code: {name: size[name] for name in SHOWN_OF_SIZE if name in size}
		for code, size in page["sizes"].items()
	}
	return {"product": shown, "page": {"sizes": sizes, "sources": page["sources"]}}


# What was seen stays on the buyer's device, which names it here: nothing of it is written down or kept in a cache.


@rate_limited_guest_api("GET", limit=300, seconds=60)
def get_seen(handles: str | list = "[]", limit: int = 4) -> list[ProductCard]:
	"""The cards of the products a buyer has seen, the last one first; one no longer sold leaves its place."""
	return [
		{**card, "image": formats.image_url(card["image"], SMALL_PHOTO_WIDTH)}
		for card in read_seen(handles, limit)
	]


@rate_limited_guest_api("GET", limit=300, seconds=60)
def draw_seen(handles: str | list = "[]", limit: int = 4) -> str:
	"""The same cards, drawn as in any grid of the shop."""
	products = read_seen(handles, limit)
	if not products:
		return ""
	context = {"products": products, "theme": get_shop_theme_settings(), "commera": commera.sdk}
	return render_themed_template(SEEN_CARDS, context)


def read_seen(handles: str | list, limit: int) -> list[ProductCard]:
	handles = list_handles(handles)[:MAX_SEEN]
	if not handles:
		return []
	filters = {"route": ("in", handles), "is_published": 1}
	pages = dict(
		frappe.get_all(catalog.PRODUCT_DOCTYPE, filters=filters, fields=["route", "name"], as_list=True)
	)
	names = sold_units.leave_out_gone([pages[handle] for handle in handles if handle in pages])
	# No name means no card: the catalogue helper would answer with its newest products.
	if not names:
		return []
	return catalog.get_product_cards_for(names)[: min(max(cint(limit) or 4, 1), MAX_SEEN)]
