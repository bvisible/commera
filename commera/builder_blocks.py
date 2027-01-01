# //// Neoffice — added file (no upstream equivalent): data of the product and brand carousels a Builder page includes.
"""What `templates/includes/{product,brand}_carousel.html` draw, and the checks `website_components` names.
They take the webshop includes' parameters and answer with what the Commera storefront would show."""

import random
import re
from urllib.parse import quote

import frappe
from frappe import _
from frappe.query_builder import DocType
from frappe.query_builder.functions import Coalesce
from frappe.utils import cint, cstr, get_abbr
from markupsafe import Markup
from pypika import Order, Table
from pypika.functions import NullIf
from pypika.terms import ExistsCriterion, ValueWrapper

from commera import (
	guest_gates,  # //// Neoffice — see get_product_names
	shop,  # //// Neoffice — see get_site_brands
)
from commera.catalog.collection_products import (
	CATEGORY,
	COLLECTION_PRODUCT,
	variant_in_categories,
	variant_in_collections,
)
from commera.catalog.grid import get_product_base_query
from commera.localization import url
from commera.sdk import catalog
from commera.sdk.format import image_url, money_html, product_url
from commera.search.facets import get_facet_counts_qb
from commera.storefront.access import is_storefront_hidden
from commera.webshop_catalog import takeover

PRODUCT_LIMIT = 8
BRAND_LIMIT = 20
CARD_IMAGE_WIDTH = 640
LOGO_WIDTH = 480
DESCRIPTION_LENGTH = 50
# How many of the newest products need a picture for the Builder to offer the row, as its own check asks
MIN_PICTURED = 3
SCRIPT_SCHEMES = ("javascript:", "data:", "vbscript:")


def takes_over_webshop_blocks() -> bool:
	"""Whether the pages that include the webshop's two carousels are drawn by these, with the webshop or without it (the
	`replaces_when` of `website_components` in hooks.py): always, once its products have been taken over."""
	return not takeover.is_awaited()


def commera_carousel_products(
	limit=None,
	sort_by=None,
	sort_order=None,
	brand=None,
	item_group=None,
	discounted_only=False,
	hide_without_image=False,
) -> list[dict] | None:
	"""The cards of one product carousel; None when the shop is closed to this visitor."""
	keep_out_of_website_cache()
	if is_storefront_hidden():
		return None
	names = get_product_names(
		get_limit(limit, PRODUCT_LIMIT),
		sort_by,
		sort_order,
		brand,
		item_group,
		discounted_only,
		hide_without_image,
	)
	# The SDK answers an empty list of names with the newest products: never ask it that.
	if not names:
		return []
	return [get_card(card) for card in catalog.get_product_cards_for(names)]


def keep_out_of_website_cache():
	"""The website cache is shared by all visitors; like Commera's own shop pages, this one stays out of it,
	so no price, stock or closed shop's product is served stale."""
	frappe.local.no_cache = 1


def get_limit(value, default: int) -> int:
	"""A limit as a stored page writes it: unset or empty is the default, 0 or less draws none."""
	if value is None or not cstr(value).strip():
		return default
	return max(cint(value), 0)


def get_product_names(
	limit: int,
	sort_by=None,
	sort_order=None,
	brand=None,
	item_group=None,
	discounted_only=False,
	hide_without_image=False,
) -> list[str]:
	"""Published products in the order the page asks, filtered as the shop's listing filters them."""
	if not limit:
		return []
	variant = DocType("Style Attribute Variant")
	filters = {}
	# //// Neoffice — a visitor of a shop that hides its prices gets no "discounted only" and no price order: either
	# //// would tell what a price is (guest_gates.py). The carousel keeps its default order.
	hidden = guest_gates.hides_prices()
	if brand:
		filters["brands"] = [cstr(brand)]
	if discounted_only and not hidden:
		filters["has_discount"] = 1
	by_price = sort_by == "standard_rate" and not hidden
	query = get_product_base_query(filters, with_card_prices=by_price, join_sizes=False, join_item=True)
	if item_group:
		query = query.where(get_category_condition(variant, cstr(item_group)))
	if hide_without_image:
		query = query.where(ExistsCriterion(get_picture_query(variant)))

	order = Order.asc if cstr(sort_order).lower() == "asc" else Order.desc
	if by_price:
		price = Table("card_prices").effective_price
		# A product with no price has nothing to compare: it comes last, whichever way the page sorts.
		query = query.orderby(price.isnull()).orderby(price, order=order)
	elif sort_by == "item_name":
		item = DocType("Item")
		query = query.orderby(Coalesce(NullIf(variant.display_name, ""), item.item_name), order=order)
	elif sort_by == "modified":
		query = query.orderby(variant.modified, order=order)
	else:
		query = query.orderby(variant.creation, order=order)
	return query.select(variant.name).orderby(variant.name).limit(limit).run(pluck=True)


def get_category_condition(variant, name: str):
	"""A category by its exact name: an item group of the product, or a Commera Collection so titled.
	The migration files the webshop's extra item groups of a product in such collections."""
	condition = variant_in_collections(variant, [name])
	if titled := frappe.get_all(CATEGORY, filters={"title": name, "enabled": 1}, pluck="name"):
		condition |= variant_in_categories(variant, titled)
	return condition


def get_category_choices() -> list[dict]:
	"""The product carousel's "Only this category" box: every category, then each enabled collection and item
	group that would draw a product, once. The tag holds a name only (`get_category_condition` reads both)."""
	variant = DocType("Style Attribute Variant")
	live = get_product_base_query(None, join_sizes=False, join_item=False)
	groups = (
		live.select(variant.item_group)
		.distinct()
		.where(variant.item_group.isnotnull() & (variant.item_group != ""))
		.run(pluck=True)
	)
	row = DocType(COLLECTION_PRODUCT)
	live_products = get_product_base_query(None, join_sizes=False, join_item=False).select(
		variant.configurator
	)
	filled = (
		frappe.qb.from_(row)
		.select(row.parent)
		.distinct()
		.where((row.parenttype == CATEGORY) & row.product.isin(live_products))
		.run(pluck=True)
	)
	titles = (
		frappe.get_all(
			CATEGORY, filters={"enabled": 1, "name": ("in", filled)}, pluck="title", order_by="title"
		)
		if filled
		else []
	)

	choices = {"": _("All categories")}
	for title in titles:
		choices.setdefault(title, title)
	for group in sorted(groups):
		label = frappe.db.get_value("Item Group", group, "custom_displayname")
		choices.setdefault(group, label or group)
	return [{"value": value, "label": label} for value, label in choices.items()]


def get_picture_query(variant):
	picture = DocType("Website Slideshow Item")
	return (
		frappe.qb.from_(picture)
		.select(ValueWrapper(1))
		.where(
			(picture.parenttype == "Style Attribute Variant")
			& (picture.parent == variant.name)
			& (picture.idx == 1)
			& (picture.image != "")
		)
	)


def get_card(card: dict) -> dict:
	"""One SDK card as the include prints it: the market's price, the price it was, both formatted."""
	price, compare_at = card["price"], card["compare_at_price"]
	on_sale = price is not None and compare_at is not None and compare_at > price
	saving = (
		f"- {round((1 - price / compare_at) * 100)}%" if on_sale else card.get("promotion", {}).get("text")
	)
	price_from = card.get("price_from", "{0}")
	title = card["title"] or _("Untitled product")
	return {
		"title": title,
		"abbr": get_abbr(title),
		"vendor": card["vendor"] or "",
		"url": product_url(card["handle"]) if card["handle"] else "#",
		"image": image_url(card["image"], CARD_IMAGE_WIDTH),
		"image_position": card.get("image_position"),
		"price_html": price_from.format(money_html(price, card["currency"])) if price is not None else None,
		"compare_at_html": money_html(compare_at, card["currency"]) if on_sale else None,
		"saving": card.get("top_saving") or saving,
		"unit": card["unit"],
		"price_on_request": bool(card.get("price_on_request")),
		"prices_hidden": bool(card.get("prices_hidden")),  # //// Neoffice — see guest_gates.py
		"available": card["available"],
	}


def commera_carousel_brands(limit=None, sort_by=None, hide_without_image=False) -> list[dict]:
	"""The cards of one brand carousel; none when the shop is closed to this visitor."""
	keep_out_of_website_cache()
	if is_storefront_hidden():
		return []
	brands = [brand for brand in get_offered_brands() if brand["logo"] or not hide_without_image]
	if sort_by == "product_count":
		brands.sort(key=lambda brand: (-brand["product_count"], brand["brand_name"].lower()))
	elif sort_by == "random":
		random.shuffle(brands)
	else:
		brands.sort(key=lambda brand: brand["brand_name"].lower())
	return brands[: get_limit(limit, BRAND_LIMIT)]


def get_offered_brands() -> list[dict]:
	"""Brands with a published product, counted as the listing counts them. A private logo is a
	broken picture for a visitor, so its brand is left out, as the webshop leaves it out."""
	counts = get_facet_counts_qb({}, "brands")
	if not counts:
		return []
	rows = frappe.get_all(
		"Brand",
		filters={"name": ["in", list(counts)]},
		fields=["name", "brand", "image", "description"],
	)
	return [get_brand_card(row, counts[row.name]) for row in rows if "/private/" not in (row.image or "")]


def get_site_brands(profile: str | None = None) -> dict[str, int] | None:
	"""{brand: published products} the shop of a Website Profile shows, for the Builder's brand carousel check
	(hook `offered_brands_provider`). The count is the brand facet's, so the strip is drawn when the storefront
	has brands to browse. `profile` empty: this request's own shop. None while the former shop serves the site, and when
	the profile has no record, so the Builder asks the next provider.

	The profile is set for the call, as the request resolves it, and the request's own restored after."""
	if takeover.is_serving():
		return None
	current = shop.get_profile()
	if not profile or (current and current.get("name") == profile):
		return get_facet_counts_qb({}, "brands")
	if not shop.has_profiles() or not frappe.db.exists("Website Profile", profile):
		return None
	frappe.local.website_profile_doc = frappe.get_cached_doc("Website Profile", profile).as_dict()
	try:
		return get_facet_counts_qb({}, "brands")
	finally:
		frappe.local.website_profile_doc = current


def get_brand_card(row: dict, count: int) -> dict:
	name = row.brand or row.name
	description = Markup(row.description or "").striptags()
	if len(description) > DESCRIPTION_LENGTH:
		description = f"{description[:DESCRIPTION_LENGTH]}..."
	return {
		"brand_name": name,
		"abbr": name[:2].upper(),
		"url": url(f"/products?brands={quote(row.name, safe='')}"),
		"logo": image_url(row.image, LOGO_WIDTH),
		"description": description,
		"product_count": count,
	}


def commera_carousel_link(link) -> str | None:
	"""The address of a 'View more' button, or None for none and for one that would run a script."""
	link = cstr(link).strip()
	if re.sub(r"[\x00-\x20]+", "", link).lower().startswith(SCRIPT_SCHEMES):
		return None
	return link or None


def commera_carousel_first_print(asset: str) -> bool:
	"""True the first time this request asks for a stylesheet or a script, so it is printed once."""
	printed = get_request_assets()["printed"]
	if asset in printed:
		return False
	printed.add(asset)
	return True


def commera_carousel_id(kind: str) -> str:
	assets = get_request_assets()
	assets["count"] += 1
	return f"{kind}-{assets['count']}"


def get_request_assets() -> dict:
	if not getattr(frappe.local, "commera_carousel_assets", None):
		frappe.local.commera_carousel_assets = {"printed": set(), "count": 0}
	return frappe.local.commera_carousel_assets


def has_pictured_products(profile: str | None = None, **row) -> bool:
	"""Whether enough of the products a carousel draws carry a picture (data_check). `row` holds the parameters the page
	gives it, as the include reads them: its own products are judged, all of them where it draws fewer than MIN_PICTURED."""
	if is_storefront_hidden():
		return False
	names = get_product_names(
		get_limit(row.get("carousel_limit"), PRODUCT_LIMIT),
		row.get("carousel_sort_by"),
		row.get("carousel_sort_order"),
		row.get("carousel_brand"),
		row.get("carousel_item_group"),
		row.get("show_discounted_only"),
		row.get("hide_without_image"),
	)
	if not names:
		return False
	pictured = frappe.get_all(
		"Website Slideshow Item",
		filters={
			"parenttype": "Style Attribute Variant",
			"parent": ["in", names],
			"idx": 1,
			"image": ["is", "set"],
		},
		pluck="parent",
	)
	return len(pictured) >= (min(MIN_PICTURED, len(names)) if row else MIN_PICTURED)


def has_pictured_brands(profile: str | None = None) -> bool:
	"""Whether the brand carousel has a logo to show (data_check)."""
	return not is_storefront_hidden() and any(brand["logo"] for brand in get_offered_brands())
