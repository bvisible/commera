# //// Neoffice — added file (no upstream equivalent). What the pages show before anything is made.
"""Their brand on a page, what their margins make of a few products, what a choice holds, the pages or the lines to come: read as
the real thing is, on a few products, and written nowhere."""

import frappe
from frappe import _

from commera import shop
from commera.commera_b2b.reseller_catalogues import (
	book,
	brand,
	choice,
	files,
	languages,
	lines,
	logo,
	making,
	profile,
	refusals,
)
from commera.commera_b2b.reseller_catalogues.margins import BRAND, CATEGORY, PRODUCT
from commera.commera_b2b.reseller_catalogues.pricing import Pricing
from commera.commera_b2b.reseller_catalogues.refusals import Refused
from commera.commera_b2b.reseller_catalogues.words import say_lines
from commera.discovery.merchant_feed import get_images
from commera.sdk.format import money, number

MAX_SHOWN = 240
PAGE_SAMPLE, FILE_SAMPLE, SHOWN_LINES = 12, 6, 5
SMALL_PICTURE, CARD_PICTURE = 160, 320
FILE_COLUMNS = ("code", "name", "category", "brand", "purchase_price", "price", "availability", "image")
SHOPIFY_SHOWN = ("Title", "URL handle", "Vendor", "SKU", "Price", "Cost per item", "Status")


def show_first(customer: str) -> dict:
	"""{styles, contents, cover, page}: three pages in plain colours, for who has not begun."""
	kept = profile.read(customer)
	kept.brand_name = kept.brand_name or frappe.get_cached_value("Customer", customer, "customer_name")
	return draw_example(customer, kept)


def draw_example(customer: str, kept) -> dict:
	pricing = Pricing(customer, kept, shop.get_shop())
	pages = choice.pick_page()
	sample = lines.read_products(pages, pricing, stock=False)
	drawn = book.preview(kept, _("Catalogue"), sample, sample, making.clean_options({}), 0, pricing)
	return {
		"styles": drawn["styles"],
		"cover": drawn["covers"]["full"],
		"page": drawn["pages"].get("products", ""),
		"contents": drawn["pages"].get("contents", ""),
	}


def show_brand(customer: str, values: dict, image: str | None, remove_logo: bool) -> dict:
	"""{styles, cover, page}: what is typed so far; a box that cannot be read yet shows what was saved."""
	kept = profile.read(customer)
	for field in brand.FIELDS:
		try:
			kept[field] = brand.clean_field(field, values.get(field))
		except Refused:
			continue
	if image:
		kept.logo = logo.read_upload(image)
	elif remove_logo:
		kept.logo = None
	return draw_example(customer, kept)


def price_examples(customer: str, wanted) -> dict:
	"""{currency, vat_rate, rows}: `wanted`, the margins as profile.clean_margins gives them."""
	kept = profile.read(customer)
	kept.update(wanted)
	pricing = Pricing(customer, kept, shop.get_shop())
	pages = choice.pick_examples(kept.margins, pricing.lists.price_lists)
	by_name, rows = {page.name: page for page in pages}, []
	for product in lines.read_products(pages, pricing, lines.BOTH, stock=False):
		priced = [item for item in product["items"] if item["selling"] is not None]
		if not priced:
			continue
		item = min(priced, key=lambda item: item["selling"])
		sold = pricing.sell(by_name[product["name"]], item["cost"], item["vat_rate"])
		rows.append(
			{
				"title": product["title"],
				"image": first_image(product, SMALL_PICTURE),
				"cost": number(float(sold["cost"]), 2),
				"percent": number(sold["percent"], 0 if float(sold["percent"]).is_integer() else 1),
				"source": say_source(sold["source"], sold["source_name"]),
				"price": number(float(sold["selling"]), 2),
				"gain": number(float(sold["gain"]), 2),
			}
		)
	return {"currency": pricing.currency, "rows": rows}


def say_source(kind: str | None, name: str | None) -> str:
	if kind == PRODUCT:
		return _("This product")
	if kind == CATEGORY:
		return choice.get_labels([name]).get(name, name)
	return name if kind == BRAND else _("All the rest")


def first_image(product: dict, width: int) -> str:
	return book.at_width(product["images"][0], width) if product["images"] else ""


def search(customer: str, text: str) -> list[dict]:
	found = choice.search(text)
	images = get_images([row.name for row in found]) if found else {}
	return [
		{
			"name": row.name,
			"title": row.display_name or row.item_style,
			"reference": row.item_style,
			"image": book.at_width(images[row.name][0], SMALL_PICTURE) if images.get(row.name) else "",
		}
		for row in found
	]


def describe_products(names: list[str]) -> dict[str, dict]:
	"""{product: {title, image}} of those the shop still has."""
	if not names:
		return {}
	images = get_images(names)
	return {
		row.name: {
			"title": row.display_name or row.item_style,
			"image": book.at_width(images[row.name][0], SMALL_PICTURE) if images.get(row.name) else "",
		}
		for row in frappe.get_all(
			PRODUCT, filters={"name": ["in", names]}, fields=["name", "display_name", "item_style"]
		)
	}


def show_choice(customer: str, raw: dict, shown: int) -> dict:
	"""{count, summary, refusal, products}: the first `shown` products of the choice as cards."""
	try:
		chosen = choice.clean(raw)
	except Refused as refusal:
		if refusal.code != "nothing_chosen":
			raise
		return {"count": 0, "said": book.say_count(0), "summary": "", "refusal": "", "products": []}
	pages = choice.find_pages(chosen)
	pricing = Pricing(customer, profile.read(customer), shop.get_shop())
	shown = min(max(shown, 1), MAX_SHOWN)
	products = lines.read_products(pages[:shown], pricing, lines.BOTH, stock=False)
	too_many = len(pages) > choice.MAX_PRODUCTS
	return {
		"count": len(pages),
		"said": book.say_count(len(pages)),
		"summary": say_choice(chosen),
		"refusal": refusals.say("too_many_products", choice.MAX_PRODUCTS) if too_many else "",
		"products": [describe_card(product, pricing.currency) for product in products],
	}


def say_choice(chosen: dict) -> str:
	"""3 categories, 1 brand, 1 product added, 1 removed."""
	added, removed = len(chosen["products"]), choice.count_removed(chosen)
	counts = (
		(len(chosen["categories"]), _("1 category"), _("{0} categories")),
		(len(chosen["brands"]), _("1 brand"), _("{0} brands")),
		(added, _("1 product added"), _("{0} products added")),
		(removed, _("1 taken out"), _("{0} taken out")),
	)
	return ", ".join(one if count == 1 else many.format(count) for count, one, many in counts if count)


def describe_card(product: dict, currency: str) -> dict:
	costs = [item["cost"] for item in product["items"] if item["cost"] is not None]
	price = money(float(product["price"]), currency) if product["price"] is not None else ""
	return {
		"name": product["name"],
		"title": product["title"],
		"reference": product["reference"],
		"image": first_image(product, CARD_PICTURE),
		"price": _("from {0}", context="A price").format(price)
		if price and product["price_varies"]
		else price or _("Price on request"),
		"cost": _("I pay {0}").format(number(float(min(costs)), 2)) if costs else "",
	}


def show_catalogue(customer: str, title: str, raw: dict, values: dict) -> dict:
	"""The pages of a PDF, or the first lines of a file, with what is counted."""
	chosen, options = choice.clean(raw), making.clean_options(values)
	pages = choice.read(chosen)
	kept = profile.read(customer)
	counted = lines.count_lines(pages)
	pricing = Pricing(customer, kept, shop.get_shop())
	with languages.speaking(options.language):
		if options.format == making.PDF:
			sample = lines.read_products(pages[:PAGE_SAMPLE], pricing, options.prices, stock=False)
			drawn = book.preview(kept, title or _("Catalogue"), pages, sample, options, counted, pricing)
		else:
			sample = lines.read_products(pages[:FILE_SAMPLE], pricing, options.prices)
			drawn = show_file(sample, options, pricing)
	return {
		**drawn,
		"products": len(pages),
		"lines": counted,
		"said": say_size(len(pages), counted, drawn, options),
	}


def say_size(products: int, counted: int, drawn: dict, options) -> str:
	if options.format == making.PDF:
		return _("{0}, about {1} pages").format(book.say_count(products), number(drawn["count"]))
	return f"{book.say_count(products)}, {say_lines(counted, options.format)}"


def show_file(sample: list[dict], options, pricing) -> dict:
	"""{heads, rows}: a few columns of the first lines, as the file will spell them."""
	if options.format == making.SHOPIFY:
		rows = [row for row in files.read_shopify(sample) if row.get("SKU")][:SHOWN_LINES]
		heads = [head for head in SHOPIFY_SHOWN if head != "Cost per item" or options.prices == lines.BOTH]
		return {"heads": heads, "rows": [[row.get(head, "") for head in heads] for row in rows]}
	columns = [name for name in files.get_columns(options.prices) if name in FILE_COLUMNS]
	written = files.to_lines(sample, pricing.currency, pricing.with_vat)[:SHOWN_LINES]
	is_excel = options.format == making.EXCEL
	named, worded = files.name_columns(), files.name_values()["availability"]

	def cell(name, value):
		if value is None:
			return ""
		if name in files.AMOUNTS:
			return files.say_amount(value)
		if name == "image":
			return f"{value.partition('://')[0]}://…"
		return worded.get(value, value) if is_excel and name == "availability" else str(value)

	return {
		"heads": [named[name] if is_excel else name for name in columns],
		"rows": [[cell(name, line[name]) for name in columns] for line in written],
	}
