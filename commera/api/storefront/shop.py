from urllib.parse import quote

import frappe
from frappe import _
from frappe.utils.data import cint, cstr  # //// Neoffice — cint: get_sitemap normalises the page number

from commera.api.storefront import rate_limited_guest_api
from commera.localization import url
from commera.sdk import shop
from commera.sdk.types import (
	AddressFormat,
	ContentPage,
	ContentPageLink,
	Country,
	Localization,
	MarketCountries,
	MenuItem,
	Sitemap,
)
from commera.storefront_cache import SHOP_DOMAINS, cached_guest_api


@rate_limited_guest_api("GET", limit=600, seconds=60)
def get_shop() -> dict:
	"""The shop and the resolved `localization`. Each menu item's `url` is its headless path,
	with the language prefix."""

	def _build():
		details = shop.get_shop()
		return {
			**details,
			"menu": [with_storefront_url(item) for item in details["menu"]],
			"localization": shop.get_localization(),
		}

	return cached_guest_api(
		"shop.get_shop",
		(),
		SHOP_DOMAINS,
		_build,
		endpoint="commera.api.storefront.shop.get_shop",
		ttl=300,
		share_with_retail=True,
	)


@rate_limited_guest_api("GET", limit=600, seconds=60)
def get_localization() -> Localization:
	"""The language that `_lang` resolves to, the default language and the published languages."""
	return cached_guest_api(
		"shop.get_localization",
		(),
		("shop",),
		shop.get_localization,
		endpoint="commera.api.storefront.shop.get_localization",
		ttl=300,
		share_with_retail=True,
	)


@rate_limited_guest_api("GET", limit=600, seconds=60)
def get_page(handle: str) -> ContentPage:
	def _build():
		if page := shop.get_page(handle):
			return page
		frappe.throw(_("Page {0} not found").format(handle), frappe.DoesNotExistError)

	return cached_guest_api(
		"shop.get_page",
		handle,
		("shop",),
		_build,
		endpoint="commera.api.storefront.shop.get_page",
		ttl=300,
		share_with_retail=True,
	)


@rate_limited_guest_api("GET", limit=600, seconds=60)
def list_pages() -> list[ContentPageLink]:
	return cached_guest_api(
		"shop.list_pages",
		(),
		("shop",),
		shop.list_pages,
		endpoint="commera.api.storefront.shop.list_pages",
		ttl=300,
		share_with_retail=True,
	)


@rate_limited_guest_api("GET", limit=60, seconds=60)
def get_sitemap(kind: str | None = None, page: int = 1) -> Sitemap:
	# //// Neoffice — a guest can send any page number: one spelling per page, and only pages with entries are stored.
	norm_page = max(cint(page), 1)
	return cached_guest_api(
		"shop.get_sitemap",
		# //// Neoffice — the key holds the normalised page number, never the raw one a guest sent.
		(kind or "", norm_page),
		("catalog", "shop"),
		# //// Neoffice — the SDK is asked for the same normalised page.
		lambda: shop.get_sitemap(kind=kind or None, page=norm_page),
		endpoint="commera.api.storefront.shop.get_sitemap",
		ttl=300,
		# //// Neoffice — only a page with entries is stored: a guest cannot fill the cache with empty pages.
		should_cache=lambda sitemap: any(sitemap.get(each_kind) for each_kind in shop.SITEMAP_KINDS),
	)


@rate_limited_guest_api("GET", limit=600, seconds=60)
def list_countries() -> list[Country]:
	return cached_guest_api(
		"shop.list_countries",
		(),
		("shop",),
		shop.list_countries,
		endpoint="commera.api.storefront.shop.list_countries",
		ttl=300,
		share_with_retail=True,
	)


@rate_limited_guest_api("GET", limit=600, seconds=60)
def get_address_format(country: str) -> AddressFormat:
	# //// Neoffice — a guest can send any text: only the name of a real country keys a cache entry.
	name = cstr(country).strip()
	known_country = frappe.db.get_value("Country", name, "name") if name else None
	if not known_country:
		return shop.get_address_format(name)
	return cached_guest_api(
		"shop.get_address_format",
		# //// Neoffice — the key is the name of a real country, never the text a guest sent.
		known_country,
		("shop",),
		# //// Neoffice — the SDK is asked for the same country.
		lambda: shop.get_address_format(known_country),
		endpoint="commera.api.storefront.shop.get_address_format",
		ttl=3600,
		share_with_retail=True,
	)


@rate_limited_guest_api("GET", limit=600, seconds=60)
def list_other_market_countries() -> list[MarketCountries]:
	return cached_guest_api(
		"shop.list_other_market_countries",
		(),
		("shop",),
		shop.list_other_market_countries,
		endpoint="commera.api.storefront.shop.list_other_market_countries",
		ttl=300,
		share_with_retail=True,
	)


def with_storefront_url(item: MenuItem) -> dict:
	return {
		**item,
		"url": get_storefront_url(item),
		"items": [with_storefront_url(child) for child in item["items"]],
	}


def get_storefront_url(item: MenuItem) -> str | None:
	return url(get_storefront_path(item))


def get_storefront_path(item: MenuItem) -> str | None:
	if item["type"] == "url":
		return item["target"]
	if item["type"] == "brand":
		return f"/search?q={quote(item['target'])}"
	if item["type"] == "collection":
		return f"/collections/{item['target']}"
	return "/collections/all" if item["type"] == "all" else None


# //// Neoffice — the Newsletter subscription waits for the link of a confirmation mail (see commera.sdk.shop).
@rate_limited_guest_api("POST", limit=10, seconds=60 * 60)
def subscribe_to_newsletter(email: str) -> None:
	shop.subscribe_to_newsletter(email)


# //// Neoffice — the page of the confirmation mail posts its code here (double opt-in, see commera.sdk.shop).
@rate_limited_guest_api("POST", limit=30, seconds=60 * 60)
def confirm_newsletter_subscription(code: str):
	"""The page of the mail link posts its code here, and the browser comes back to that page with the outcome."""
	state = "confirmed" if shop.confirm_newsletter_subscription(cstr(code)) else "expired"
	frappe.local.response["type"] = "redirect"
	frappe.local.response["location"] = f"{url('/storefront-newsletter')}?state={state}"
