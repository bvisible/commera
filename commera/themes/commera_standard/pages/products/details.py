from urllib.parse import urlencode

import frappe
from frappe import _

from commera import (
	neo_seo,  # //// Neoffice
)
from commera.discovery import product_schema, seo
from commera.localization import get_localization
from commera.sdk import catalog, wishlist
from commera.sdk.format import product_url, url
from commera.webshop_catalog.listing import OCCASIONS_PATH  # //// Neoffice
from commera.www.products.details import get_reviews_for_context  # //// Neoffice

cacheable_ssr = True
ssr_query_params = frozenset({"size", "variant", "from"})


def get_context(context):
	product = catalog.get_product(
		frappe.form_dict.get("route"), frappe.form_dict.get("size"), frappe.form_dict.get("variant")
	)
	if not product:
		raise frappe.PageDoesNotExistError

	context.product = product
	# //// Neoffice — the reviews shown and written on the page.
	context.reviews = get_reviews_for_context(product["id"])
	context.in_wishlist = frappe.session.user != "Guest" and product["id"] in {
		card["id"] for card in wishlist.get_wishlist()["products"]
	}
	from_collection = get_from_collection(context, product)
	# //// Neoffice — see get_page_collection, here and in add_seo.
	context.breadcrumb_links = get_breadcrumb_links(product, from_collection or get_page_collection(product))
	add_seo(context, product)
	return context


def get_from_collection(context, product):
	handle = frappe.form_dict.get("from")
	if not handle:
		return None
	configurator = frappe.get_cached_value("Style Attribute Variant", product["id"], "configurator")
	collection = catalog.get_listing_collection(handle, configurator)
	if not collection:
		context.skip_ssr_cache = True
	return collection


# //// Neoffice — a second-hand product is reached from the shop's second-hand page, unless the shopper came from another.
def get_page_collection(product):
	if product["variants"] and all(variant.get("condition") for variant in product["variants"]):
		return {"title": _("Second-hand products"), "address": f"/{OCCASIONS_PATH}"}
	return product.get("collection")  # //// Neoffice — a product may carry no category at all


def get_breadcrumb_links(product, collection):
	return [
		{"label": _("Home"), "url": url("/")},
		*(
			[
				{
					"label": collection["title"],
					# //// Neoffice — the second-hand page is not a collection: it has its own address.
					"url": url(
						collection.get("address")
						or f"/products?{urlencode({'category': collection['handle']})}"
					),
				}
			]
			if collection
			else []
		),
		{"label": product["title"]},
	]


def add_seo(context, product):
	record = frappe.get_cached_value(
		"Style Attribute Variant", product["id"], ("configurator", "attribute_value", "json_ld"), as_dict=True
	)
	variant_fields = {
		"name": product["id"],
		"route": product["handle"],
		"color": product_schema.get_color(record),
		# The merchant's own JSON-LD wins over the generated one.
		"json_ld": record.json_ld if record else None,
		"display_name": product["title"],
		"meta_title": product["seo"]["title"] if product["seo"]["custom_title"] else None,
		"meta_description": product["seo"]["description"],
		"noindex": product["seo"]["noindex"],
	}
	product_fields = {
		"item_code": product["selected_variant_id"],
		"brand": product["vendor"],
		"description": frappe.utils.strip_html(product["description_html"]),
	}
	selected = next(
		(variant for variant in product["variants"] if variant["id"] == product["selected_variant_id"]), None
	)
	price = selected["price"] if selected else product["price"]
	availability = neo_seo.get_availability(selected or product)  # //// Neoffice — backorder
	context.seo = seo.build_product_seo(
		variant_fields,
		product_fields,
		image_url=get_og_image_url(product["handle"]),
		price=price,
		availability=availability,
		currency=product["currency"],
	)
	context.json_ld = [
		seo.build_product_json_ld(
			variant_fields,
			product_fields,
			images=product["images"],
			price=price,
			availability=availability,
			currency=product["currency"],
			review_count=product["rating"]["count"],
			average_rating=product["rating"]["average"],
			# //// Neoffice — the review texts for search engines. A caller that only builds the head passes none.
			reviews=(context.reviews or {}).get("reviews"),
			variants=[{**variant, "sku": variant["id"]} for variant in product["variants"]],
		),
		seo.build_breadcrumb_json_ld(
			[
				{"label": crumb["label"], "href": crumb.get("url", product_url(product["handle"]))}
				# //// Neoffice — the collection of the page is read once (get_page_collection).
				for crumb in get_breadcrumb_links(product, get_page_collection(product))
			]
		),
	]


def get_og_image_url(handle):
	"""The card shows the store price, so a secondary market shares the card without one."""
	url = seo.get_product_og_image(handle)
	market = get_localization().market
	return url if not market or market.is_primary else f"{url}?price=none"
