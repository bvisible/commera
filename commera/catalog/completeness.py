# //// Neoffice — added file (no upstream equivalent)
"""What each product still lacks, as a list the merchant can act on, never a score: the « To complete » tab of the
products, the window that publishes several, and the Google tab of a product read it here."""

import frappe
from frappe.utils import create_batch, cstr, nowdate, strip_html

from commera import merchant_feed_rules as feed
from commera.booked_items import get_booked_items
from commera.commera_loyalty.sales import get_card_items
from commera.discovery.merchant_feed import get_images
from commera.discovery.seo import get_gtins
from commera.platform.store_config import IN_CLAUSE_CHUNK_SIZE
from commera.storefront.cache import epoch_stamp, is_cache_enabled, is_domain_dirty
from commera.webshop_catalog import shop_sheet
from commera.webshop_catalog.condition import get_conditions
from commera.webshop_catalog.storefront import find_unpriced_sizes

PAGE = "Style Attribute Variant"
VARIANT, PRICE, PHOTO, DESCRIPTION = "variant", "price", "photo", "description"
SAME_TITLE = "title"
BARCODE, GOOGLE_CATEGORY = "barcode", "google_category"
# What a missing point does: it keeps the product offline, it is work left to do, or it is only good to have.
BLOCKS, TO_COMPLETE, ADVICE = "blocks", "to_complete", "advice"
# In the order the merchant fills them.
WEIGHTS = {
	VARIANT: BLOCKS,
	PRICE: BLOCKS,
	PHOTO: TO_COMPLETE,
	DESCRIPTION: TO_COMPLETE,
	SAME_TITLE: TO_COMPLETE,
	BARCODE: ADVICE,
	GOOGLE_CATEGORY: ADVICE,
}
CACHE_KEY = "commera:products_lacks"
CACHE_DOMAINS = ("catalog", "prices", "shop")
CACHE_SECONDS = 60 * 60


def get_points(products) -> dict[str, list[dict]]:
	"""product -> `[{"point", "weight"}]`, what it lacks; an empty list when nothing is missing. The advice is Google's:
	none while the feed is off, nor for a size the merchant keeps out of it."""
	lacks = find_missing(products, with_advice=True)
	return {
		product: [{"point": point, "weight": WEIGHTS[point]} for point in WEIGHTS if point in missing]
		for product, missing in lacks.items()
	}


def find_missing(products, with_advice: bool) -> dict[str, set[str]]:
	products = list(dict.fromkeys(cstr(product) for product in products))
	items = get_items(products)
	pages = get_pages(list(items))
	names = [page.name for found in pages.values() for page in found]
	sizes = get_sizes(names)
	codes = list({code for found in sizes.values() for code in found})
	unpriced = find_unpriced_sizes(codes)
	pictured = set()
	for chunk in create_batch(names, IN_CLAUSE_CHUNK_SIZE):
		pictured.update(get_images(chunk))
	same_titles = find_same_titles(pages)
	missing = {}
	for product, item in items.items():
		own = pages.get(product, [])
		own_codes = [code for page in own for code in sizes.get(page.name, [])]
		lacks = {
			VARIANT: not own_codes,
			PRICE: any(code in unpriced for code in own_codes),
			# A page without a size sells nothing (a colour taken off sale): its photo is not missed.
			PHOTO: any(page.name not in pictured for page in own if sizes.get(page.name) or not own_codes),
			DESCRIPTION: not says_something(item),
			SAME_TITLE: product in same_titles,
		}
		missing[product] = {point for point, is_missing in lacks.items() if is_missing}
	if with_advice and feed.get_settings()["on"]:
		add_advice(missing, items, pages, sizes, codes)
	return missing


def add_advice(missing: dict, items: dict, pages: dict, sizes: dict, codes: list) -> None:
	"""What Google would like of the sizes the feed sends, by the feed's own rules: a barcode, or else a brand and the
	manufacturer's number; and a category of its list."""
	excluded_items, excluded_groups = feed.get_excluded_items({*items, *codes}), feed.get_excluded_groups()
	second_hand, conditions = feed.sends_second_hand(), get_conditions(codes)
	# Google takes no gift card, nor what is booked for a day.
	kept_out = get_card_items() | {*get_booked_items(codes)}
	sent = [
		(code, product, page.item_group)
		for product, own in pages.items()
		for page in own
		for code in sizes.get(page.name, [])
		if not {code, product} & kept_out
		and not feed.why_left_out(
			code,
			product,
			page.item_group,
			conditions.get(code),
			excluded_items,
			excluded_groups,
			second_hand,
		)
	]
	gtins, numbered, categories = get_gtins(codes), get_numbered(codes), feed.get_categories(sent)
	for code, product, _group in sent:
		if not gtins.get(code) and not (items[product].brand and code in numbered):
			missing[product].add(BARCODE)
		if not categories[code]:
			missing[product].add(GOOGLE_CATEGORY)


def get_numbered(codes: list) -> set[str]:
	"""The sizes that carry their manufacturer's number."""
	found = set()
	for chunk in create_batch(codes, IN_CLAUSE_CHUNK_SIZE):
		filters = {"name": ["in", chunk], "default_manufacturer_part_no": ["is", "set"]}
		found.update(frappe.get_all("Item", filters=filters, pluck="name"))
	return found


def find_same_titles(pages: dict) -> dict[str, str]:
	"""product -> another product on sale one of its `pages` has the title of: in a search the two cannot be told apart.
	A used unit is left out, it is sold under the name of the new one."""
	used = get_conditions(pages)
	titles = {get_title(page) for product, own in pages.items() if product not in used for page in own}
	titles.discard("")
	online = {}
	for chunk in create_batch(sorted(titles), IN_CLAUSE_CHUNK_SIZE):
		for page in frappe.get_all(
			PAGE,
			filters={"is_published": 1, "item_style": ["is", "set"]},
			or_filters=[["meta_title", "in", chunk], ["display_name", "in", chunk]],
			fields=["item_style", "display_name", "meta_title"],
			order_by="name asc",
		):
			online.setdefault(get_title(page), {})[page.item_style] = None
	used |= get_conditions({product for found in online.values() for product in found})
	same = {}
	for product, own in pages.items():
		if product in used:
			continue
		for page in own:
			others = [
				name for name in online.get(get_title(page), ()) if name != product and name not in used
			]
			if others:
				same.setdefault(product, others[0])
	return same


def get_title(page) -> str:
	"""The title an engine shows for the page, as seo.build_product_seo writes it; two that differ by a capital are one."""
	return " ".join(cstr(page.meta_title or page.display_name).split()).casefold()


def get_products_to_complete() -> list[str]:
	"""Every product, archived ones aside, that cannot go online or has work left: advice alone puts none here, a
	handmade object has no barcode."""
	return list(get_lacks())


def get_lacks() -> dict[str, list[str]]:
	"""product -> the points it lacks, for every product with work left. Read once per state of the catalogue."""
	if not is_cache_enabled() or is_domain_dirty(CACHE_DOMAINS):
		return find_lacks()
	# A price starts and ends on a day.
	stamp = (epoch_stamp(CACHE_DOMAINS), nowdate())
	kept = frappe.cache.get_value(CACHE_KEY)
	if kept and tuple(kept["stamp"]) == stamp:
		return kept["lacks"]
	lacks = find_lacks()
	frappe.cache.set_value(CACHE_KEY, {"stamp": stamp, "lacks": lacks}, expires_in_sec=CACHE_SECONDS)
	return lacks


def find_lacks() -> dict[str, list[str]]:
	listed = frappe.get_all("Style Attribute Configurator", pluck="item_template", distinct=True)
	products = set()
	for chunk in create_batch([name for name in listed if name], IN_CLAUSE_CHUNK_SIZE):
		products.update(frappe.get_all("Item", filters={"name": ["in", chunk], "disabled": 0}, pluck="name"))
	return {
		product: [point for point in WEIGHTS if point in missing]
		for product, missing in find_missing(sorted(products), with_advice=False).items()
		if missing
	}


def get_items(products: list) -> dict:
	"""The items with the texts their pages print: `long_text` and `short_text` are the shop's (shop_sheet.py)."""
	fields = ["name", "item_name", "description", "brand"]
	texts = shop_sheet.read_products(
		products, [shop_sheet.SHORT_TEXT, shop_sheet.LONG_TEXT, shop_sheet.OTHER_LONG_TEXT]
	)
	return {
		row.name: row.update(
			long_text=texts[row.name][shop_sheet.LONG_TEXT] or texts[row.name][shop_sheet.OTHER_LONG_TEXT],
			short_text=texts[row.name][shop_sheet.SHORT_TEXT],
		)
		for chunk in create_batch(products, IN_CLAUSE_CHUNK_SIZE)
		for row in frappe.get_all("Item", filters={"name": ["in", chunk]}, fields=fields)
	}


def get_pages(products: list) -> dict[str, list]:
	"""product -> its pages, one per colour or the like."""
	pages = {}
	for chunk in create_batch(products, IN_CLAUSE_CHUNK_SIZE):
		for row in frappe.get_all(
			PAGE,
			filters={"item_style": ["in", chunk]},
			fields=["name", "item_style", "item_group", "display_name", "meta_title"],
			order_by="name asc",
		):
			pages.setdefault(row.item_style, []).append(row)
	return pages


def get_sizes(pages: list) -> dict[str, list[str]]:
	sizes = {}
	for chunk in create_batch(pages, IN_CLAUSE_CHUNK_SIZE):
		filters = {"parent": ["in", chunk], "parenttype": PAGE}
		for row in frappe.get_all("Color Size Item", filters=filters, fields=["parent", "item_code"]):
			if row.item_code:
				sizes.setdefault(row.parent, []).append(cstr(row.item_code))
	return sizes


def says_something(item) -> bool:
	"""Whether the page prints a text of the item's own: its long text, its description, or the short one under its title.
	The name again is none, and ERPNext writes it as the description when none is given."""
	if strip_html(cstr(item.long_text)).strip():
		return True
	texts = {strip_html(cstr(item.get(field))).strip() for field in ("description", "short_text")}
	return bool(texts - {"", cstr(item.item_name).strip(), item.name})
