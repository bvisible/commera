from math import ceil
from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.utils.data import cint, cstr

from commera import guest_gates  # //// Neoffice — see get_sort_options
from commera.builder_themes.cards import get_cards
from commera.localization.urls import url
from commera.sdk import catalog
from commera.webshop_catalog import (
	custom_facets,  # //// Neoffice — the merchant's own filters
	discount_facet,  # //// Neoffice — a discount tranche, as the theme's list offers it
	filter_layout,  # //// Neoffice — shared with the theme's list
)

PAGE_SIZE = 24
# Facet key and query parameter, in the order a filter sidebar lists them.
# //// Neoffice — the facets (filter_layout), in the order and with the tags the theme's own list offers.
FILTER_KEYS = filter_layout.FACET_KEYS


# //// Neoffice — and the fields and attributes the merchant listed as filters (webshop_catalog/custom_facets.py).
def get_filter_keys() -> list[str]:
	return filter_layout.get_facet_keys()


# //// Neoffice — the headings of the theme's own list, tags included.
def get_filter_labels() -> dict[str, str]:
	return filter_layout.get_facet_labels()


def get_sort_options(is_search: bool) -> tuple:
	options = (
		("new_arrival", _("Newest")),
		("price_low", _("Price, low to high")),
		("price_high", _("Price, high to low")),
		("discount", _("Biggest discount")),
		("name", _("Name")),
	)
	# //// Neoffice — no price sort for a visitor of a shop that hides its prices (guest_gates.py).
	if guest_gates.hides_prices():
		options = tuple(option for option in options if option[0] not in guest_gates.PRICE_SORTS)
	return (("default", _("Relevance")), *options) if is_search else options


class Listing:
	"""The product listing as a Builder page binds it: the products, plus a finished URL for every filter,
	sort and page. It reads the same query parameters as the theme's own listing, so links stay shareable."""

	def __init__(self, form: dict):
		self.query = cstr(form.get("search")).strip()
		self.collection = catalog.get_collection(form.get("category")) if form.get("category") else None
		self.selected = {
			# //// Neoffice — the merchant's own filters and the tranches are among the keys (get_filter_keys)
			key: [value for value in cstr(form.get(key)).split(",") if value]
			for key in get_filter_keys()
		}
		# //// Neoffice — only the tranches the list offers are asked for
		self.selected["min_discount"] = discount_facet.get_asked_values(self.selected["min_discount"])
		self.on_sale = form.get("has_discount") == "1"
		self.sort_options = get_sort_options(bool(self.query))
		sort = form.get("sort_by")
		self.sort = sort if sort in dict(self.sort_options) else self.sort_options[0][0]
		self.page = max(cint(form.get("page")), 1)

	def get_data(self) -> dict:
		listing = self.get_listing()
		return {
			"title": self.get_title(),
			"query": self.query,
			"total": listing["total"],
			"is_empty": not listing["total"],
			"products": get_cards(listing["products"]),
			"collections": self.get_collection_links(),
			"layout": filter_layout.get_layout_flags(),  # //// Neoffice — where the shop shows its filters
			"filters": self.get_filters(listing["facets"]),
			"active_filters": self.get_active_filters(),
			"has_active_filters": bool(self.get_active_filters()),
			# //// Neoffice — Clear all drops every facet key, tags included.
			"clear_filters_url": self.get_url(**dict.fromkeys(get_filter_keys()), has_discount=None),
			"sort_options": [
				{"label": label, "url": self.get_url(sort_by=key), "is_active": key == self.sort}
				for key, label in self.sort_options
			],
			"pagination": self.get_pagination(max(ceil(listing["total"] / PAGE_SIZE), 1)),
		}

	def get_listing(self) -> dict:
		arguments = {
			# //// Neoffice — the fields and attributes the merchant chose, ticked in the address
			"fields": {key: self.selected[key] for key in custom_facets.get_keys()},
			"brands": self.selected["brands"],
			"colors": self.selected["colors"],
			"sizes": self.selected["sizes"],
			"tags": self.selected["tags"],  # //// Neoffice — the theme's list filters on tags too
			# //// Neoffice — and on a discount tranche: of the ones ticked, the widest
			"min_discount": discount_facet.get_widest_percent(self.selected["min_discount"]) or None,
			"on_sale": self.on_sale,
			"sort": self.sort,
			"page": self.page,
			"page_size": PAGE_SIZE,
		}
		if self.query:
			return catalog.search(self.query, **arguments)
		return catalog.list_products(collection=self.collection_handle, **arguments)

	@property
	def collection_handle(self) -> str | None:
		return self.collection["handle"] if self.collection else None

	def get_title(self) -> str:
		if self.query:
			return _("Results for “{0}”").format(self.query)
		return self.collection["title"] if self.collection else _("All products")

	def get_collection_links(self) -> list[dict]:
		links = [
			{"title": _("All products"), "url": self.get_url(category=None), "is_active": not self.collection}
		]
		for collection in catalog.list_collections():
			links.append(
				{
					"title": collection["title"],
					"url": self.get_url(category=collection["handle"]),
					"is_active": collection["handle"] == self.collection_handle,
				}
			)
		return links

	def get_filters(self, facets: dict) -> list[dict]:
		labels = get_filter_labels()
		return [
			{
				"name": labels[key],
				"values": [self.get_filter_value(key, facet) for facet in facets.get(key, [])],
			}
			# //// Neoffice — the merchant's list of filters decides which boxes show, and in what order.
			for key in filter_layout.get_shown_facet_keys()
			if facets.get(key)
		]

	def get_filter_value(self, key: str, facet: dict) -> dict:
		selected = self.selected[key]
		is_active = facet["value"] in selected
		values = (
			[value for value in selected if value != facet["value"]]
			if is_active
			else [*selected, facet["value"]]
		)
		return {
			# //// Neoffice — a tranche reads "20% off or more"
			"label": facet.get("label") or facet["value"],
			"count": facet["count"],
			"url": self.get_url(**{key: ",".join(values)}),
			"is_active": is_active,
		}

	def get_active_filters(self) -> list[dict]:
		chips = [
			{
				# //// Neoffice — a chosen tranche reads as the box does
				"label": self.get_chip_label(key, value),
				"url": self.get_url(
					**{key: ",".join(other for other in self.selected[key] if other != value)}
				),
			}
			# //// Neoffice — the merchant's own filters and the tranches are among the keys (get_filter_keys)
			for key in get_filter_keys()
			for value in self.selected[key]
		]
		if self.on_sale:
			chips.append({"label": _("On sale"), "url": self.get_url(has_discount=None)})
		return chips

	# //// Neoffice — added method, see get_active_filters
	@staticmethod
	def get_chip_label(key: str, value: str) -> str:
		"""A ticked value as its box reads it: a tranche as "20% off or more", a chosen field's value translated."""
		if key == discount_facet.KEY:
			return discount_facet.get_label(value)
		return custom_facets.get_label(key, value) if key in custom_facets.get_definitions() else value

	def get_pagination(self, last_page: int) -> dict:
		return {
			"page": self.page,
			"last_page": last_page,
			"has_pages": last_page > 1,
			"has_previous": self.page > 1,
			"previous_url": self.get_url(page=self.page - 1) if self.page > 1 else "",
			"has_next": self.page < last_page,
			"next_url": self.get_url(page=self.page + 1) if self.page < last_page else "",
			"pages": [
				{"number": number, "url": self.get_url(page=number), "is_current": number == self.page}
				for number in range(1, last_page + 1)
			],
		}

	def get_url(self, **overrides) -> str:
		"""This listing's URL with some parameters changed; a filter change goes back to page one."""
		values = {
			"search": self.query,
			"category": self.collection_handle,
			# //// Neoffice — the merchant's own filters and the tranches are among the keys (get_filter_keys)
			**{key: ",".join(self.selected[key]) for key in get_filter_keys()},
			"has_discount": "1" if self.on_sale else None,
			"sort_by": self.sort if self.sort != self.sort_options[0][0] else None,
			"page": None,
			**overrides,
		}
		if values["page"] == 1:
			values["page"] = None
		query_string = urlencode({key: value for key, value in values.items() if value not in (None, "")})
		path = url("/products")
		return f"{path}?{query_string}" if query_string else path
