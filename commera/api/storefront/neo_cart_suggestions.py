# //// Neoffice — added file (no upstream equivalent): what the cart proposes to add, from what is bought together.
import frappe
from frappe.utils.data import cint, cstr

from commera.api.storefront import rate_limited_guest_api
from commera.loyalty.recommendations import PAGE, get_suggested_pages
from commera.sdk.catalog import get_product_cards_for
from commera.sdk.types import ProductCard
from commera.storefront_cache import CATALOG_READ_DOMAINS, cached_guest_api

# Lines whose invoices are read, and lines a request may name: every one of those stays out of the answer.
MAX_CART_PRODUCTS = 10
MAX_CART_LINES = 100
MAX_SUGGESTIONS = 8
# Read more than asked: a product that cannot be bought leaves its place to the next one.
CANDIDATES = MAX_SUGGESTIONS * 3


@rate_limited_guest_api("GET", limit=600, seconds=60)
def get_cart_suggestions(handles: str | list = "[]", limit: int = 4) -> list[ProductCard]:
	"""The products often bought with what is in the cart, which the page names by their addresses."""
	handles = list_handles(handles)
	if not handles:
		return []
	limit = min(max(cint(limit) or 4, 1), MAX_SUGGESTIONS)
	return cached_guest_api(
		"neo_cart_suggestions.get_cart_suggestions",
		(tuple(handles), limit),
		CATALOG_READ_DOMAINS,
		lambda: build_suggestions(handles, limit),
		endpoint="commera.api.storefront.neo_cart_suggestions.get_cart_suggestions",
		ttl=60,
		should_cache=bool,
	)


def list_handles(handles: str | list) -> list[str]:
	"""The addresses the page sent, each once. Anything else than a list of them is an empty cart."""
	if isinstance(handles, str):
		try:
			handles = frappe.parse_json(handles or "[]")
		except ValueError:
			return []
	if not isinstance(handles, list):
		return []
	return list(dict.fromkeys(cstr(handle) for handle in handles if handle))[:MAX_CART_LINES]


def build_suggestions(handles: list[str], limit: int) -> list[ProductCard]:
	pages = dict(
		frappe.get_all(
			PAGE,
			filters={"route": ("in", handles), "is_published": 1},
			fields=["route", "configurator"],
			as_list=True,
		)
	)
	held = list(dict.fromkeys(pages[handle] for handle in handles if handle in pages))
	names = get_suggested_pages(held, CANDIDATES, looked_up=MAX_CART_PRODUCTS) if held else []
	# No name means no card: the catalogue helper would answer with its newest products.
	if not names:
		return []
	# A sold-out product, or one sold on request, cannot go in the cart.
	return [card for card in get_product_cards_for(names) if card["available"]][:limit]
