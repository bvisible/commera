# //// Neoffice — added file (no upstream equivalent): what the cart proposes to add, from what is bought together.
import frappe
from frappe.utils.data import cint, cstr

from commera.api.storefront import rate_limited_guest_api
from commera.loyalty.recommendations import PAGE, get_suggested_pages
from commera.sdk.catalog import get_product_cards_for
from commera.sdk.types import ProductCard
from commera.storefront_cache import CATALOG_READ_DOMAINS, cached_guest_api

MAX_CART_PRODUCTS = 10
MAX_SUGGESTIONS = 8


@rate_limited_guest_api("GET", limit=600, seconds=60)
def get_cart_suggestions(handles: str | list, limit: int = 4) -> list[ProductCard]:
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
	if isinstance(handles, str):
		handles = frappe.parse_json(handles or "[]")
		handles = [handles] if isinstance(handles, str) else handles
	return list(dict.fromkeys(cstr(handle) for handle in handles or [] if handle))[:MAX_CART_PRODUCTS]


def build_suggestions(handles: list[str], limit: int) -> list[ProductCard]:
	pages = dict(
		frappe.get_all(
			PAGE,
			filters={"route": ("in", handles), "is_published": 1},
			fields=["route", "configurator"],
			as_list=True,
		)
	)
	configurators = list(dict.fromkeys(pages[handle] for handle in handles if handle in pages))
	names = get_suggested_pages(configurators, limit) if configurators else []
	# No name means no card: the catalogue helper would answer with its newest products.
	return get_product_cards_for(names, limit) if names else []
