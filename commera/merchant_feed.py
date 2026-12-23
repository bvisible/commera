import hashlib
import json
import re
import zlib
from collections import Counter
from contextlib import suppress
from html import unescape
from io import StringIO
from urllib.parse import urlencode, urlsplit
from xml.etree import ElementTree

import frappe
from frappe.utils import create_batch, cstr, flt, get_url, nowdate
from redis.exceptions import LockError

from commera import merchant_feed_languages as languages  # //// Neoffice — a feed per language of the site
from commera import merchant_feed_rules as rules  # //// Neoffice — the old shop's Google settings
from commera import product_schema, shop  # //// Neoffice
from commera.commera_loyalty.sales import get_card_items  # //// Neoffice — Google takes no gift card
from commera.localization import get_localization, theme_content  # //// Neoffice — see get_cache_key
from commera.localization.formatter import get_fraction_precision
from commera.localization.market_prices import MarketPrices
from commera.localization.urls import url as localized_url
from commera.plugin_events import get_ecommerce_warehouse
from commera.product_collections import get_first_collections
from commera.product_options import DEFAULT_OPTION_ATTRIBUTE, DEFAULT_SIZE_VALUE
from commera.sdk import catalog
from commera.search.record_builder import sizes_for_variants
from commera.seo import (
	absolute_url,
	default_store_description,
	get_gtins,
	get_store_description,
	get_store_name,
	truncate_description,
)
from commera.sitemap import SEGMENT_CONFIG, get_segment_filters
from commera.storefront_cache import epoch_stamp, is_cache_enabled, is_domain_dirty
from commera.utils import IN_CLAUSE_CHUNK_SIZE, get_available_stocks
from commera.webshop_catalog import sold_units  # //// Neoffice — see iterate_product_batches
from commera.webshop_catalog.condition import FEED_VALUES, get_conditions  # //// Neoffice
from commera.webshop_catalog.content import LONG_DESCRIPTION_FIELD, has_item_field  # //// Neoffice

FEED_PATH = "/feeds/google-merchant.xml"
GOOGLE_NAMESPACE = "http://base.google.com/ns/1.0"
BATCH_SIZE = IN_CLAUSE_CHUNK_SIZE // 2
# The feed's prices are the price lists' rates: no discount changes them.
FEED_DOMAINS = ("catalog", "prices", "stock", "shop")
FEED_CACHE_SECONDS = 60 * 60
REBUILD_LOCK_SECONDS = 10 * 60
REBUILD_WAIT_SECONDS = 10
MAX_ADDITIONAL_IMAGES = 10
MAX_TITLE_LENGTH = 150
MAX_DESCRIPTION_LENGTH = 5000
MAX_OPTION_VALUE_LENGTH = 250
HTML_TAG = re.compile(r"<[^>]*>")
# XML 1.0 has no form for these: one in a product text would make the whole feed unreadable.
INVALID_XML_CHARACTERS = re.compile("[\x00-\x08\x0b\x0c\x0e-\x1f\ufffe\uffff]")
PRODUCT_FIELDS = [
	"name",
	"route",
	"configurator",
	"item_style",
	"item_group",
	"attribute_value",
	"display_name",
]

ElementTree.register_namespace("g", GOOGLE_NAMESPACE)


class MerchantFeed:
	"""The Google Merchant Center feed of the request's market and language: one item per size for sale.
	Prices, stock and text come from the same SDK reads as the product page."""

	def __init__(self, prices: MarketPrices | None = None):
		# //// Neoffice — several shops: the feed of a shop carries its prices.
		market = get_localization().market
		self.prices = prices or MarketPrices.of(market).for_shop(shop.get_price_list())
		self.precision = get_fraction_precision(self.prices.currency)
		self.warehouse = get_ecommerce_warehouse()
		# //// Neoffice — what the old shop's Google Shopping tab keeps out, and what this build sent and left out
		self.sends_second_hand = rules.sends_second_hand()
		self.sends_weight = rules.sends_weight()
		self.excluded_groups = rules.get_excluded_groups()
		# //// Neoffice — Google takes no gift card; the reasons of the page being read, see note_page
		self.gift_cards = get_card_items()
		self.report = new_report()
		self.reasons = []

	def get_xml(self) -> str:
		"""The latest build, kept under one key per locale, so a rebuild replaces the build before it.
		While one worker rebuilds, the others serve the stale build."""
		if not is_cache_enabled() or is_domain_dirty(FEED_DOMAINS):
			return self.build()
		key = self.get_cache_key()
		stamp = (epoch_stamp(FEED_DOMAINS), nowdate())
		cached = read_build(key)
		if cached and cached["stamp"] == stamp:
			return self.read(cached)  # //// Neoffice — a cached build brings its report back
		lock = frappe.cache.lock(frappe.cache.make_key(f"{key}:lock"), timeout=REBUILD_LOCK_SECONDS)
		# With a stale build to serve, do not wait for the worker that rebuilds.
		if not lock.acquire(blocking=not cached, blocking_timeout=REBUILD_WAIT_SECONDS):
			return self.read(cached) if cached else self.build()  # //// Neoffice — same
		try:
			if not cached and (latest := read_build(key)) and latest["stamp"] == stamp:
				return self.read(latest)  # //// Neoffice — same
			xml = self.build()
			build = {
				"stamp": stamp,
				"xml": zlib.compress(xml.encode()),
				"report": self.report,
			}  # //// Neoffice — report
			frappe.cache.set_value(key, build, expires_in_sec=FEED_CACHE_SECONDS)
			return xml
		finally:
			with suppress(LockError):
				lock.release()

	# //// Neoffice — the report travels with the cached build
	def read(self, build: dict) -> str:
		"""The XML of a cached build, and the report it was made with."""
		self.report = build.get("report") or self.report
		return zlib.decompress(build["xml"]).decode()

	def count(self, reason: str, how_many: int = 1):
		self.report["left_out"][reason] = self.report["left_out"].get(reason, 0) + how_many
		self.reasons.append(reason)  # //// Neoffice — see note_page

	# //// Neoffice — the merchant reads products, Google reads sizes
	def note_page(self, product, sent: bool, complete: bool):
		"""The product, once, on the merchant's page: sent, or left out for the reason of its first size."""
		pages = self.report["pages"]
		if sent:
			pages["sent"] += 1
			if not complete:
				pages["to_complete"].append(product.name)
		elif self.reasons:
			pages["left_out"].setdefault(self.reasons[0], []).append(product.name)

	def get_cache_key(self) -> str:
		locale = get_localization()
		# //// Neoffice — the language of the Neoffice theme (`/de/`) is part of the key: Commera's own stays the default.
		language = locale.language.code + theme_content.get_cache_suffix()
		parts = [get_url(), language, self.prices.handle, locale.country, self.prices.cache_key]
		parts.append(shop.get_cache_suffix())  # //// Neoffice — several shops
		parts.append(rules.get_cache_part())  # //// Neoffice
		digest = hashlib.blake2b(json.dumps(parts).encode(), digest_size=16).hexdigest()
		return f"commera:google_merchant_feed:{digest}"

	def build(self) -> str:
		with StringIO() as output:
			for fragment in self.iter_xml():
				output.write(fragment)
			return output.getvalue()

	def iter_xml(self):
		self.report = new_report()  # //// Neoffice — what was sent and what was left out, and why
		# Serialize and release each item instead of retaining a tree for the whole catalogue.
		yield f'<?xml version="1.0" encoding="UTF-8"?>\n<rss version="2.0" xmlns:g="{GOOGLE_NAMESPACE}"><channel>'
		channel = ElementTree.Element("channel")
		add(channel, "title", get_store_name())
		add(channel, "link", get_url(page_url("/")))  # //// Neoffice — see page_url
		add(
			channel,
			"description",
			truncate_description(get_store_description()) or default_store_description(),
		)
		# //// Neoffice — see page_url
		add(channel, "language", theme_content.get_language() or get_localization().language.code)
		for element in channel:
			yield ElementTree.tostring(element, encoding="unicode")
		for products in iterate_product_batches():
			batch = ProductBatch(products, self.prices, self.warehouse)
			for product in batch.products:
				yield from self.iter_product_xml(batch, product)
		yield "</channel></rss>"

	def iter_product_xml(self, batch: "ProductBatch", product):
		# One bad product must not take the whole catalogue out of Google Shopping.
		sent, complete, self.reasons = False, True, []  # //// Neoffice — see note_page
		try:
			for item in self.get_items(batch, product):
				# //// Neoffice — see note_page: Google barely knows a product that has neither a barcode nor a brand
				sent = True
				complete = complete and any(
					item.find(f"{{{GOOGLE_NAMESPACE}}}{tag}") is not None for tag in ("gtin", "brand")
				)
				yield ElementTree.tostring(item, encoding="unicode")
		except Exception:
			self.count("error")  # //// Neoffice — the report names it
			frappe.logger("commera.merchant_feed").exception("Left %s out of the merchant feed", product.name)
		self.note_page(product, sent, complete)  # //// Neoffice

	def get_items(self, batch: "ProductBatch", product):
		has_images = bool(batch.images.get(product.name))  # //// Neoffice — read once, see below
		for size in batch.sizes.get(product.name, []):
			if size["item_code"] not in batch.items:
				continue
			# //// Neoffice — the report: each size left out says why
			if reason := self.get_left_out(batch, product, size) or (None if has_images else "no_image"):
				self.count(reason)
				continue
			variant = batch.get_variant(size)
			if flt(variant["price"], self.precision) > 0:
				# //// Neoffice — French text in a German feed gets the product refused: Google reads the page too
				if batch.texts is not None and product.item_style not in batch.texts:
					self.count(languages.NOT_TRANSLATED)
					continue
				self.report["sent"] += 1  # //// Neoffice — the report counts it
				yield self.get_item(batch, product, size, variant)
			else:  # //// Neoffice — the report says why
				self.count("no_price")

	def get_left_out(self, batch: "ProductBatch", product, size: dict) -> str | None:
		"""Why the old shop's settings keep this size out of the feed, or None."""
		code = size["item_code"]
		if {code, product.item_style} & self.gift_cards:  # //// Neoffice — Google takes no gift card
			return "gift_card"
		# //// Neoffice — the rule is in merchant_feed_rules: the products list says the same thing
		return rules.why_left_out(
			code,
			product.item_style,
			product.item_group,
			batch.items[code].get("condition"),
			batch.excluded_items,
			self.excluded_groups,
			self.sends_second_hand,
		)

	def get_item(self, batch: "ProductBatch", product, size: dict, variant: dict) -> ElementTree.Element:
		item_code = size["item_code"]
		content = batch.content[product.name]
		brand = batch.items[product.item_style].brand
		gtin = batch.gtins.get(item_code)
		mpn = batch.items[item_code].default_manufacturer_part_no
		style_name = cstr(batch.items[product.item_style].item_name)
		title = content["display_name"] or style_name
		size_count = len(batch.sizes[product.name])
		is_variant = batch.is_variant(product, size_count)

		item = ElementTree.Element("item")
		add_google(item, "id", merchant_id(item_code))
		if is_variant:
			add_google(item, "item_group_id", merchant_id(product.configurator))
			# The Item name has no Commera Content Translation: a Frappe Translation, as for option names.
			# //// Neoffice — in a language of the website profile, the product's translated name says it.
			group_title = catalog.translate_term(style_name) if batch.texts is None else title
			add_google(item, "item_group_title", group_title[:MAX_TITLE_LENGTH])
		add(item, "title", title[:MAX_TITLE_LENGTH])
		# //// Neoffice — the text is kept: it is said again below when a model wrote it
		body = plain_text(content["description"])[:MAX_DESCRIPTION_LENGTH]
		add(item, "description", body or title)
		title_by_machine, body_by_machine = batch.get_machine_made(product)
		if title_by_machine:
			add_machine_made(item, "structured_title", title[:MAX_TITLE_LENGTH])
		if body and body_by_machine:
			add_machine_made(item, "structured_description", body)
		add(item, "link", get_product_link(product.route, size["size"], size_count))
		images = batch.images[product.name]
		add_google(item, "image_link", images[0])
		for image in images[1 : MAX_ADDITIONAL_IMAGES + 1]:
			add_google(item, "additional_image_link", image)
		add_google(item, "availability", "in_stock" if variant["available"] else "out_of_stock")
		self.add_prices(item, variant)
		add_google(item, "brand", brand)
		add_google(item, "gtin", gtin)
		add_google(item, "mpn", mpn)
		if not gtin and not (brand and mpn):
			add_google(item, "identifier_exists", "no")
		# //// Neoffice — a used unit is not announced as new.
		add_google(item, "condition", FEED_VALUES.get(batch.items[item_code].get("condition"), "new"))
		# The rule catalog.get_options shows the size selector by.
		shows_size = size_count > 1 or size["size"] != DEFAULT_SIZE_VALUE
		add_options(
			item,
			batch.axes.get(product.configurator),
			catalog.get_option_color(product.attribute_value),
			variant["title"] if shows_size else None,
			is_variant,
		)
		add_google(item, "product_type", batch.get_product_type(product.configurator))
		# //// Neoffice — what Google Merchant Center asks for: the category of its own list, and the weight to ship
		add_google(item, "google_product_category", batch.categories.get(item_code))
		if self.sends_weight:
			add_google(item, "shipping_weight", rules.format_weight(*batch.weights.get(item_code, (0, None))))
		return item

	def add_prices(self, item: ElementTree.Element, variant: dict):
		# Google reads g:price as the regular price and g:sale_price as the price paid.
		price = flt(variant["price"], self.precision)
		compare_at = flt(variant["compare_at_price"], self.precision)
		if compare_at > price:
			add_google(item, "price", self.money(compare_at))
			add_google(item, "sale_price", self.money(price))
		else:
			add_google(item, "price", self.money(price))

	def money(self, amount: float) -> str:
		return f"{amount:.{self.precision}f} {self.prices.currency}"


# //// Neoffice — the merchant's page counts products, where Google counts each size
def new_report() -> dict:
	"""`sent` and `left_out` count the sizes, as Google does; `pages` the products, and names those to look at."""
	return {"sent": 0, "left_out": {}, "pages": {"sent": 0, "left_out": {}, "to_complete": []}}


# //// Neoffice — a list of the merchant asks for its own rows: the feed's rules, without building the whole feed
class ProductBatch:
	"""The rows the feed reads for a batch of products, with one query per table."""

	def __init__(self, products: list, prices: MarketPrices, warehouse: str | None):
		names = [product.name for product in products]
		self.prices = prices
		self.sizes = sizes_for_variants(names)
		item_codes = [size["item_code"] for sizes in self.sizes.values() for size in sizes]
		self.sale_rates, self.compare_at_rates = prices.get_base_rates(item_codes)
		self.stock = get_available_stocks(item_codes, warehouse)
		self.gtins = get_gtins(item_codes)
		self.items = get_item_rows({product.item_style for product in products} | set(item_codes))
		self.products = [product for product in products if product.item_style in self.items]
		# //// Neoffice — the old shop's Google settings: items kept out, the Google categories, the weights
		self.excluded_items = rules.get_excluded_items(set(self.items))
		self.categories = rules.get_categories(
			(size["item_code"], p.item_style, p.item_group)
			for p in self.products
			for size in self.sizes.get(p.name, [])
		)
		self.weights = {
			name: (row.get("weight_per_unit"), row.get("weight_uom")) for name, row in self.items.items()
		}
		self.images = get_images(names)
		self.texts = self.get_language_texts()  # //// Neoffice — see merchant_feed_languages.py
		self.machine_written = self.get_machine_written()  # //// Neoffice
		self.content = self.get_content(self.products)
		configurators = {product.configurator for product in self.products}
		self.axes = get_option_axes(configurators)
		self.group_counts = count_group_products(configurators)
		self.collections = get_first_collections(configurators)

	def get_product_type(self, configurator: str | None) -> str | None:
		collection = self.collections.get(configurator)
		return collection["title"] if collection else None

	def is_variant(self, product, size_count: int) -> bool:
		"""A variant has another product in its group, such as another colour, or another size."""
		return bool(product.configurator) and (self.group_counts[product.configurator] > 1 or size_count > 1)

	def get_variant(self, size: dict) -> dict:
		item_code = size["item_code"]
		return catalog.get_variant(
			self.prices,
			{**size, "stock_detail": self.stock.get(item_code, {})},
			self.sale_rates.get(item_code),
			self.compare_at_rates.get(item_code),
			None,
		)

	def get_content(self, products: list) -> dict[str, dict]:
		# The product page shows its Item's description, translated as the product's own field.
		# //// Neoffice — or the item's long page text, which the page shows in its place (webshop_catalog/content.py).
		sources = [
			{
				**product,
				"description": self.get_long_text(product.item_style) or self.get_description(product),
			}
			for product in products
		]
		translated = catalog.translate_products(sources, ("display_name", "description"))
		contents = {product.name: content for product, content in zip(products, translated, strict=True)}
		# //// Neoffice — the feed of a language of the website profile says what the page says in that language.
		for product in products:
			if texts := (self.texts or {}).get(product.item_style):
				body = texts.description.text if texts.description else ""
				contents[product.name] = {"display_name": texts.title.text, "description": body}
		return contents

	# //// Neoffice — the texts of the page, their translation and who wrote them (merchant_feed_languages.py)
	def get_description(self, product) -> str:
		return cstr(self.items[product.item_style].description)

	def get_long_text(self, item_style: str) -> str:
		return cstr(self.items[item_style].get(LONG_DESCRIPTION_FIELD))

	def get_language_texts(self) -> dict | None:
		"""{product: its texts} in the language of the website profile this feed speaks; None in the shop's own."""
		if not (language := theme_content.get_language()):
			return None
		sources = {}
		for product in self.products:
			item = self.items[product.item_style]
			# ERPNext writes the name of an item as its description when none is given.
			description = plain_text(item.description)
			if description in (plain_text(item.item_name), item.name):
				description = ""
			sources[item.name] = (plain_text(self.get_long_text(item.name)), description)
		return languages.get_product_texts(sources, language)

	def get_machine_written(self) -> set[str]:
		if self.texts is not None:
			return set()
		with_long_text = [p.item_style for p in self.products if self.get_long_text(p.item_style)]
		return languages.get_machine_written(with_long_text) if with_long_text else set()

	def get_machine_made(self, product) -> tuple[bool, bool]:
		"""Whether a model wrote the title, and the description, with no person to read them since."""
		if self.texts is None:
			return False, product.item_style in self.machine_written
		texts = self.texts[product.item_style]
		return not texts.title.by_a_person, bool(texts.description and not texts.description.by_a_person)


def iterate_product_batches():
	"""Published, indexable products in name order, BATCH_SIZE at a time: the sitemap's own filters."""
	config = SEGMENT_CONFIG["products"]
	last_name = ""
	while True:
		products = frappe.get_all(
			config["doctype"],
			filters={**get_segment_filters(config), "name": (">", last_name)},
			fields=PRODUCT_FIELDS,
			order_by="name asc",
			limit=BATCH_SIZE,
		)
		# //// Neoffice — several shops: the name filter above replaces the sitemap's, so ask again.
		# //// Neoffice — and leave out the used units already sold (webshop_catalog/sold_units.py).
		if sold := set(sold_units.leave_out_gone(shop.sold_pages([product.name for product in products]))):
			yield [product for product in products if product.name in sold]
		if len(products) < BATCH_SIZE:
			return
		last_name = products[-1].name


def get_item_rows(item_codes: set[str]) -> dict:
	rows = {}
	for chunk in create_batch(list(item_codes), IN_CLAUSE_CHUNK_SIZE):
		for row in frappe.get_all(
			"Item",
			filters={"name": ("in", chunk)},
			fields=[
				"name",
				"item_name",
				"brand",
				"description",
				"default_manufacturer_part_no",
				"weight_per_unit",  # //// Neoffice — g:shipping_weight
				"weight_uom",
				# //// Neoffice — the long text of the page, on a site that has the field
				*([LONG_DESCRIPTION_FIELD] if has_item_field(LONG_DESCRIPTION_FIELD) else []),
			],
		):
			rows[row.name] = row
	for name, condition in get_conditions(rows).items():  # //// Neoffice — see webshop_catalog/condition.py
		rows[name]["condition"] = condition
	return rows


def get_option_axes(configurators: set[str | None]) -> dict[str, str]:
	"""The Item Attribute each configurator's products differ by, such as Color."""
	if not (names := [name for name in configurators if name]):
		return {}
	rows = frappe.get_all(
		"Style Attribute Configurator",
		filters={"name": ("in", names)},
		fields=["name", "item_attribute"],
		as_list=True,
	)
	return dict(rows)


def count_group_products(configurators: set[str | None]) -> Counter:
	"""The feed's products of each configurator, by the sitemap's filters."""
	if not (names := [name for name in configurators if name]):
		return Counter()
	config = SEGMENT_CONFIG["products"]
	return Counter(
		frappe.get_all(
			config["doctype"],
			filters={**get_segment_filters(config), "configurator": ("in", names)},
			pluck="configurator",
		)
	)


def get_images(names: list[str]) -> dict[str, list[str]]:
	images = {}
	for row in frappe.get_all(
		"Website Slideshow Item",
		filters={"parent": ("in", names), "parenttype": "Style Attribute Variant", "image": ("is", "set")},
		fields=["parent", "image"],
		order_by="parent asc, idx asc",
	):
		if is_feed_image(image := cstr(row.image).strip()):
			images.setdefault(row.parent, []).append(absolute_url(image))
	return images


def is_feed_image(image: str) -> bool:
	"""Google fetches images without a login, and takes no SVG."""
	path = urlsplit(image).path
	return bool(path) and not path.startswith("/private/files/") and not path.lower().endswith(".svg")


def get_product_link(route: str, size: str, size_count: int) -> str:
	"""The product page with the size picked, as its size selector links it. One size needs no pick."""
	path = SEGMENT_CONFIG["products"]["build_path"](route)
	if size_count > 1:
		path += "?" + urlencode({"size": size})
	return absolute_url(page_url(path))


# //// Neoffice — a language of the website profile (the Neoffice theme) has its prefix too: a German feed links German pages.
def page_url(path: str) -> str:
	"""`path` in the language of the feed, Commera's own or the website profile's."""
	link = localized_url(path)
	language = theme_content.get_language()
	return f"/{language}{'' if link == '/' else link}" if language else link


def merchant_id(code: str) -> str:
	"""Keep short SKUs, and reserve a disjoint hashed form for codes longer than Google's limit."""
	if len(code) <= 50 and not code.startswith("h-"):
		return code
	prefix = re.sub(r"[^A-Za-z0-9_-]", "_", code)[:15]
	return f"h-{prefix}-{hashlib.blake2b(code.encode(), digest_size=16).hexdigest()}"


def read_build(key: str) -> dict | None:
	return frappe.cache.get_value(key, use_local_cache=False)


def plain_text(html: str | None) -> str:
	"""A space for each tag, so paragraphs do not run together, and no character XML cannot hold."""
	text = unescape(HTML_TAG.sub(" ", cstr(html)))
	return " ".join(INVALID_XML_CHARACTERS.sub("", text).split())


def add(parent: ElementTree.Element, tag: str, text: str | None):
	if (text := INVALID_XML_CHARACTERS.sub("", cstr(text))).strip():
		ElementTree.SubElement(parent, tag).text = text


def add_google(parent: ElementTree.Element, tag: str, text: str | None):
	add(parent, f"{{{GOOGLE_NAMESPACE}}}{tag}", text)


# //// Neoffice — Google asks to be told of a text made by a model (structured_title, structured_description)
def add_machine_made(parent: ElementTree.Element, tag: str, content: str):
	made = ElementTree.SubElement(parent, f"{{{GOOGLE_NAMESPACE}}}{tag}")
	add_google(made, "digital_source_type", languages.MACHINE)
	add_google(made, "content", content)


def add_options(
	item: ElementTree.Element, axis: str | None, value: str | None, size: str | None, is_variant: bool
):
	"""g:color and g:size, and a g:variant_option for each axis a variant differs by."""
	is_colour = product_schema.is_colour_attribute(axis)
	if is_colour:
		add_google(item, "color", value)
	add_google(item, "size", size)
	if not is_variant:
		return
	if is_colour:
		add_variant_option(item, "color", value)
	elif axis and axis != DEFAULT_OPTION_ATTRIBUTE:
		add_variant_option(item, catalog.translate_term(axis), value)
	add_variant_option(item, "size", size)


def add_variant_option(parent: ElementTree.Element, name: str, value: str | None):
	if value:
		option = ElementTree.SubElement(parent, f"{{{GOOGLE_NAMESPACE}}}variant_option")
		add_google(option, "name", name)
		add_google(option, "value", value[:MAX_OPTION_VALUE_LENGTH])
