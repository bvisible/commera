# //// Neoffice — added file (no upstream equivalent)
"""Which products on sale are ready to be found on Google, and what the others lack: their photo, their text, a title of
their own. Read from completeness.py, which says it for every screen; a list to work through, never a score."""

import frappe
from frappe.utils import create_batch

from commera import guest_gates, neo_seo
from commera.catalog.completeness import (
	DESCRIPTION,
	PAGE,
	PHOTO,
	SAME_TITLE,
	find_same_titles,
	get_items,
	get_lacks,
	get_pages,
)
from commera.discovery import seo
from commera.discovery.merchant_feed import get_images
from commera.platform.store_config import IN_CLAUSE_CHUNK_SIZE

POINTS = (PHOTO, DESCRIPTION, SAME_TITLE)
SHOWN_PRODUCTS = 100


def get_readiness(point: str | None = None) -> dict:
	"""How many products are on sale and ready, how many lack each point, and those that lack `point` (any of them when
	it is empty)."""
	lacks = get_lacks()
	online = get_products_online()
	to_do = {
		product: found
		for product in sorted(online & set(lacks))
		if (found := [one for one in POINTS if one in lacks[product]])
	}
	listed = [product for product, found in to_do.items() if not point or point in found]
	return {
		"total": len(online),
		"ready": len(online) - len(to_do),
		"counts": {one: sum(one in found for found in to_do.values()) for one in POINTS},
		"listed": len(listed),
		"products": describe(listed, to_do),
		"already_done": get_already_done(),
	}


def get_products_online() -> set[str]:
	filters = {"is_published": 1, "item_style": ["is", "set"]}
	products = frappe.get_all(PAGE, filters=filters, pluck="item_style", distinct=True)
	archived = set()
	for chunk in create_batch(products, IN_CLAUSE_CHUNK_SIZE):
		archived.update(frappe.get_all("Item", filters={"name": ["in", chunk], "disabled": 1}, pluck="name"))
	return set(products) - archived


def describe(products: list, to_do: dict) -> list[dict]:
	"""The first of `products` by name: its photo, what it lacks, and the page where it is filled."""
	items = get_items(products)
	names = sorted(items, key=lambda name: (items[name].item_name or name).casefold())[:SHOWN_PRODUCTS]
	pages = get_pages(names)
	images = get_images([page.name for own in pages.values() for page in own] or [""])
	same = find_same_titles({name: pages.get(name, []) for name in names})
	others = get_items(list(set(same.values())))
	rows = []
	for name in names:
		own = pages.get(name, [])
		pictured = next((page.name for page in own if page.name in images), None)
		bare = next((page.name for page in own if page.name not in images), None)
		other = same.get(name)
		rows.append(
			{
				"product": name,
				"title": items[name].item_name or name,
				"image": images[pictured][0] if pictured else None,
				"points": to_do[name],
				"page": bare if PHOTO in to_do[name] else None,
				"same_as": (others[other].item_name if other in others else other) or "",
			}
		)
	return rows


def get_already_done() -> list[str]:
	"""What the shop tells the engines by itself; only what is true of this one is said."""
	places = neo_seo.store_nodes({})
	return [
		key
		for key, is_done in {
			"offers": not guest_gates.hides_public_prices(),
			"sitemap": True,
			"store": any(place.get("address") and place.get("openingHoursSpecification") for place in places),
			"addresses": True,
		}.items()
		if is_done
	]
