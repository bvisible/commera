# //// Neoffice — added file (no upstream equivalent): what our shops add to Commera's Google feed.
"""Commera's Google Merchant feed (merchant_feed.py), as our shops send it: the prices of the shop asked for, the choices
of the old shop's Google Shopping tab (merchant_feed_rules.py), a feed per language of the website profile
(merchant_feed_languages.py), and the report the merchant reads."""

import hashlib
import json
from xml.etree import ElementTree

import frappe
from frappe.utils import create_batch, cstr, flt

from commera import guest_gates, shop
from commera import merchant_feed_languages as languages
from commera import merchant_feed_rules as rules
from commera.booked_items import get_booked_items
from commera.commera_loyalty.sales import get_card_items
from commera.discovery.merchant_feed import (
	FEED_CACHE_SECONDS,
	FEED_DOMAINS,
	GOOGLE_NAMESPACE,
	MAX_DESCRIPTION_LENGTH,
	MerchantFeed,
	ProductBatch,
	add_google,
	plain_text,
	read_build,
)
from commera.localization import get_localization, theme_content
from commera.localization.market_prices import MarketPrices
from commera.platform.store_config import IN_CLAUSE_CHUNK_SIZE
from commera.sdk import catalog
from commera.storefront.cache import is_cache_enabled, is_domain_dirty
from commera.webshop_catalog import shop_sheet, sold_units
from commera.webshop_catalog.condition import FEED_VALUES, get_conditions


def new_report() -> dict:
	"""`sent` and `left_out` count the sizes, as Google does; `pages` the products, and names those to look at."""
	return {"sent": 0, "left_out": {}, "pages": {"sent": 0, "left_out": {}, "to_complete": []}}


def still_sold(products: list) -> list:
	"""Those of `products` this request's shop sells, without the used units already sold."""
	names = set(sold_units.leave_out_gone(shop.sold_pages([product.name for product in products])))
	return [product for product in products if product.name in names]


def serve() -> str:
	"""The feed Google asks for. There is none for a merchant who hides his prices from visitors (guest_gates.py), nor when
	the old shop's settings say no: the feed switched off, or asked for without its token."""
	if guest_gates.hides_public_prices() or not rules.is_served(frappe.form_dict.get("token")):
		raise frappe.DoesNotExistError
	xml = ShopFeed().get_xml()
	rules.note_reading(frappe.get_request_header("User-Agent"))
	return xml


class ShopFeed(MerchantFeed):
	def __init__(self, prices: MarketPrices | None = None):
		super().__init__(prices or MarketPrices.of(get_localization().market).for_shop(shop.get_price_list()))
		self.sends_second_hand = rules.sends_second_hand()
		self.sends_weight = rules.sends_weight()
		self.excluded_groups = rules.get_excluded_groups()
		# Google takes no gift card.
		self.gift_cards = get_card_items()
		self.report = new_report()
		self.start_page()

	# -- the cached build, and the report it was made with ---------------------------------------
	def get_cache_key(self) -> str:
		# Named, not super(): what a build stands on besides the catalogue is read without a whole feed too.
		parts = [theme_content.get_cache_suffix(), shop.get_cache_suffix(), rules.get_cache_part()]
		digest = hashlib.blake2b(json.dumps(parts).encode(), digest_size=16).hexdigest()
		return f"{MerchantFeed.get_cache_key(self)}:{digest}"

	def get_report_key(self, xml: str) -> str:
		"""One report per build: a stale build served during a rebuild still says what it holds."""
		return f"{self.get_cache_key()}:report:{hashlib.blake2b(xml.encode(), digest_size=16).hexdigest()}"

	def get_xml(self) -> str:
		self.report = None
		xml = super().get_xml()
		if self.report is None:
			self.report = read_build(self.get_report_key(xml))
		return xml if self.report else self.build()

	def build(self) -> str:
		xml = super().build()
		if is_cache_enabled() and not is_domain_dirty(FEED_DOMAINS):
			# It is written before its build and must outlive it.
			frappe.cache.set_value(
				self.get_report_key(xml), self.report, expires_in_sec=2 * FEED_CACHE_SECONDS
			)
		return xml

	def iter_xml(self):
		self.report = new_report()
		yield from super().iter_xml()

	# -- the products --------------------------------------------------------------------------
	def make_batch(self, products: list, prices: MarketPrices, warehouse: str | None):
		products = still_sold(products)
		return ShopBatch(products, prices, warehouse) if products else frappe._dict(products=[])

	def start_page(self):
		"""Forget the page before: what it sent, why its sizes were left out, and whether it was read to its end."""
		self.page_sent, self.page_complete, self.page_read, self.reasons = False, True, False, []

	def iter_product_xml(self, batch: "ShopBatch", product):
		self.start_page()
		yield from super().iter_product_xml(batch, product)
		if not self.page_read:  # an error stopped it, and is in the log
			self.count("error")
		self.note_page(product)

	def get_items(self, batch: "ShopBatch", product):
		"""Commera's own rules for a size, each size left out with its reason."""
		has_images = bool(batch.images.get(product.name))
		for size in batch.sizes.get(product.name, []):
			if size["item_code"] not in batch.items:
				continue
			if reason := self.get_left_out(batch, product, size) or (None if has_images else "no_image"):
				self.count(reason)
				continue
			variant = batch.get_variant(size)
			if flt(variant["price"], self.precision) <= 0:
				self.count("no_price")
			elif batch.texts is not None and product.item_style not in batch.texts:
				# French text in a German feed gets the product refused: Google reads the page too.
				self.count(languages.NOT_TRANSLATED)
			else:
				self.report["sent"] += 1
				item = self.get_item(batch, product, size, variant)
				self.page_sent = True
				# Google barely knows a product that has neither a barcode nor a brand.
				self.page_complete = self.page_complete and has_google(item, "gtin", "brand")
				yield item
		self.page_read = True

	def get_left_out(self, batch: "ShopBatch", product, size: dict) -> str | None:
		"""Why the merchant's choices keep this size out of the feed, or None. The products list says the same thing."""
		code = size["item_code"]
		if {code, product.item_style} & self.gift_cards:
			return "gift_card"
		if code in batch.booked_items:
			return "booked"
		return rules.why_left_out(
			code,
			product.item_style,
			product.item_group,
			batch.items[code].get("condition"),
			batch.excluded_items,
			self.excluded_groups,
			self.sends_second_hand,
		)

	def count(self, reason: str):
		self.report["left_out"][reason] = self.report["left_out"].get(reason, 0) + 1
		self.reasons.append(reason)

	def note_page(self, product):
		"""The product, once, on the merchant's page: sent, or left out for the reason of its first size."""
		pages = self.report["pages"]
		if self.page_sent:
			pages["sent"] += 1
			if not self.page_complete:
				pages["to_complete"].append(product.name)
		elif self.reasons:
			pages["left_out"].setdefault(self.reasons[0], []).append(product.name)

	def get_item(self, batch: "ShopBatch", product, size: dict, variant: dict) -> ElementTree.Element:
		item = super().get_item(batch, product, size, variant)
		code = size["item_code"]
		title = item.findtext("title")
		if batch.texts is not None:
			self.name_group(item, title)
		self.add_machine_made(item, batch, product, title)
		# A used unit is not announced as new.
		find_google(item, "condition").text = FEED_VALUES.get(batch.items[code].get("condition"), "new")
		add_google(item, "google_product_category", batch.categories.get(code))
		if self.sends_weight:
			row = batch.items[code]
			add_google(
				item,
				"shipping_weight",
				rules.format_weight(row.get("weight_per_unit"), row.get("weight_uom")),
			)
		return item

	def name_group(self, item: ElementTree.Element, title: str | None):
		"""In a language of the website profile, the product's translated name says its group too."""
		if (group := find_google(item, "item_group_id")) is None:
			return
		if (group_title := find_google(item, "item_group_title")) is None:
			group_title = ElementTree.Element(f"{{{GOOGLE_NAMESPACE}}}item_group_title")
			item.insert(list(item).index(group) + 1, group_title)
		group_title.text = title

	def add_machine_made(self, item: ElementTree.Element, batch: "ShopBatch", product, title: str | None):
		"""Google asks to be told of a text a model wrote."""
		title_by_machine, body_by_machine = batch.get_machine_made(product)
		made = []
		if title_by_machine:
			made.append(make_machine_made("structured_title", title))
		text = batch.content[product.name]["description"] if body_by_machine else None
		if body := plain_text(text)[:MAX_DESCRIPTION_LENGTH]:
			made.append(make_machine_made("structured_description", body))
		place = list(item).index(item.find("link"))
		for offset, element in enumerate(made):
			item.insert(place + offset, element)


class ShopBatch(ProductBatch):
	"""The rows of a batch, with the texts the page shows and what the merchant said of each item."""

	def __init__(self, products: list, prices: MarketPrices, warehouse: str | None):
		super().__init__(products, prices, warehouse)
		self.excluded_items = rules.get_excluded_items(set(self.items))
		# Google takes goods that are sent: not a class nor a room, booked for a day.
		self.booked_items = get_booked_items(self.items)
		self.categories = rules.get_categories(
			(size["item_code"], product.item_style, product.item_group)
			for product in self.products
			for size in self.sizes.get(product.name, [])
		)

	def get_content(self, products: list) -> dict[str, dict]:
		self.read_item_fields()
		self.texts = self.get_language_texts()
		self.machine_written = self.get_machine_written()
		# The long text of the page, where the shop has one, in place of the item's description (shop_sheet.py).
		sources = [
			{
				**product,
				"description": self.get_long_text(product.item_style)
				or cstr(self.items[product.item_style].description),
			}
			for product in products
		]
		translated = catalog.translate_products(sources, ("display_name", "description"))
		contents = {product.name: content for product, content in zip(products, translated, strict=True)}
		# The feed of a language of the website profile says what the page says in that language.
		for product in products:
			if texts := (self.texts or {}).get(product.item_style):
				body = texts.description.text if texts.description else ""
				contents[product.name] = {"display_name": texts.title.text, "description": body}
		return contents

	def read_item_fields(self):
		"""The weights, the long text and the condition, beside what Commera reads of each item."""
		fields = ["name", "weight_per_unit", "weight_uom"]
		for chunk in create_batch(list(self.items), IN_CLAUSE_CHUNK_SIZE):
			for row in frappe.get_all("Item", filters={"name": ("in", chunk)}, fields=fields):
				self.items[row.name].update(row)
		for name, condition in get_conditions(self.items).items():
			self.items[name]["condition"] = condition
		self.long_texts = shop_sheet.get_long_texts(self.items)

	def get_long_text(self, item_style: str) -> str:
		return self.long_texts.get(item_style, "")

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


def find_google(item: ElementTree.Element, tag: str) -> ElementTree.Element | None:
	return item.find(f"{{{GOOGLE_NAMESPACE}}}{tag}")


def has_google(item: ElementTree.Element, *tags: str) -> bool:
	return any(find_google(item, tag) is not None for tag in tags)


def make_machine_made(tag: str, content: str | None) -> ElementTree.Element:
	made = ElementTree.Element(f"{{{GOOGLE_NAMESPACE}}}{tag}")
	add_google(made, "digital_source_type", languages.MACHINE)
	add_google(made, "content", content)
	return made
