# //// Neoffice — added file (no upstream equivalent). A choice of products as a file: Excel, CSV, Shopify, Google, JSON.
"""Excel is worded for a person, in the language asked for. The others are read by a machine: their column names never change
with the language. One line an item that can be bought, and a text that begins like a formula is never run."""

import csv
import html
import io
import json
import re
import unicodedata
from xml.etree import ElementTree

from frappe import _
from frappe.utils import formatdate, nowdate
from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter

from commera.commera_b2b.reseller_catalogues.lines import BOTH, COST, NO_PRICE, SELLING
from commera.discovery.merchant_feed import (
	GOOGLE_NAMESPACE,
	MAX_ADDITIONAL_IMAGES,
	MAX_DESCRIPTION_LENGTH,
	MAX_TITLE_LENGTH,
	add,
	add_google,
	merchant_id,
)
from commera.discovery.product_schema import is_colour_attribute

AMOUNTS = ("price", "purchase_price")
TEXTS_THAT_WRAP = ("description", "more_images")
MAX_WIDTH = 60
SAMPLE = 200


def get_columns(prices: str) -> list[str]:
	columns = [
		"code",
		"model",
		"name",
		"options",
		"category",
		"brand",
		"barcode",
		"manufacturer_code",
		"unit",
	]
	if prices != NO_PRICE:
		columns.append("currency")
		if prices in (COST, BOTH):
			columns.append("purchase_price")
		if prices in (SELLING, BOTH):
			columns += ["price", "price_includes_vat"]
		columns.append("vat_rate")
	return [*columns, "availability", "description", "image", "more_images", "url", "condition"]


def get_options(product: dict, item: dict) -> list[tuple[str, str]]:
	options = [product["option"]] if product["option"] else []
	return [*options, *([(_("Size"), item["size"])] if item["size"] else [])]


def to_lines(products: list[dict], currency: str, with_vat: bool) -> list[dict]:
	"""One dict an item, with every column a file can hold."""
	lines = []
	for product in products:
		images = product["images"]
		for item in product["items"]:
			lines.append(
				{
					"code": item["code"],
					"model": product["model"] if len(product["items"]) > 1 or product["option"] else "",
					"name": product["title"],
					"options": get_options(product, item),
					"brand": product["brand"],
					"category": product["category_label"],
					"barcode": item["barcode"],
					"manufacturer_code": item["manufacturer_code"],
					"unit": item["unit"],
					"currency": currency,
					"purchase_price": item.get("cost"),
					"price": item.get("selling"),
					"price_includes_vat": with_vat,
					"vat_rate": item.get("vat_rate"),
					"availability": item.get("availability", ""),
					"description": product["text"],
					"image": images[0] if images else "",
					"more_images": images[1 : MAX_ADDITIONAL_IMAGES + 1],
					"url": item["url"],
					"condition": item["condition"],
				}
			)
	return lines


def say_amount(value) -> str:
	"""A dot, and two decimals: 80.00."""
	return f"{value:.2f}"


def say_options(options) -> str:
	return "; ".join(f"{name}: {value}" for name, value in options)


# ---------------------------------------------------------------------------------------------
# CSV and JSON


def as_text(value: str) -> str:
	"""A text that a spreadsheet would run as a formula when the file is opened by hand, quoted. "+2.00" and "-5 °C" run
	nothing and stay as they are: another program compares them. The dash of a list becomes a longer one."""
	if value.startswith("- "):
		return f"\u2013{value[1:]}"
	runs = value.startswith(("=", "@", "\t", "\r")) or re.match(r"[+-].*[(|!]", value, re.DOTALL)
	return f"'{value}" if runs else value


def to_csv(lines: list[dict], columns: list[str]) -> bytes:
	def cell(key, value):
		if value is None:
			return ""
		if isinstance(value, bool):
			return "true" if value else "false"
		if key in AMOUNTS:
			return say_amount(value)
		if key == "options":
			value = say_options(value)
		elif key == "more_images":
			value = ",".join(value)
		return as_text(str(value))

	out = io.StringIO(newline="")
	writer = csv.writer(out, lineterminator="\r\n")
	writer.writerow(columns)
	for line in lines:
		writer.writerow([cell(key, line[key]) for key in columns])
	return out.getvalue().encode("utf-8")


def to_json(lines: list[dict], columns: list[str], made_at: str) -> bytes:
	products = []
	for line in lines:
		product = {key: line[key] for key in columns}
		product["options"] = dict(line["options"])
		for key in AMOUNTS:
			if product.get(key) is not None:
				product[key] = float(say_amount(product[key]))
		products.append(product)
	return json.dumps(
		{"made_at": made_at, "count": len(products), "products": products}, ensure_ascii=False, indent=1
	).encode("utf-8")


# ---------------------------------------------------------------------------------------------
# Shopify: the columns of its product import, spelled as its help spells them (read on 2026-12-23)

SHOPIFY_COLUMNS = [
	"Title",
	"URL handle",
	"Description",
	"Vendor",
	"Type",
	"Tags",
	"Published on online store",
	"Status",
	"SKU",
	"Barcodes",
	"Option1 name",
	"Option1 value",
	"Option2 name",
	"Option2 value",
	"Price",
	"Cost per item",
	"Charge tax",
	"Inventory tracker",
	"Continue selling when out of stock",
	"Requires shipping",
	"Fulfillment service",
	"Product image URL",
	"Image position",
	"Image alt text",
	"Variant image URL",
	"Gift card",
	"SEO title",
	"SEO description",
]
SHOPIFY_IMAGES = 20
ALT_LENGTH, SEO_TITLE_LENGTH, SEO_TEXT_LENGTH = 512, 70, 320


def make_handle(text: str) -> str:
	plain = unicodedata.normalize("NFKD", text or "").encode("ascii", "ignore").decode()
	return re.sub(r"[^a-z0-9]+", "-", plain.lower()).strip("-") or "product"


def read_shopify(products: list[dict]) -> list[dict]:
	"""A model with all its colours and sizes is one Shopify product. An item without a selling price is left out: Shopify would
	sell it for 0. The stock is not in the file, so nothing is counted there until the reseller counts it."""
	models, handles = {}, set()
	for product in products:
		if any(item.get("selling") is not None for item in product["items"]):
			models.setdefault(product["model"], []).append(product)
	return [row for pages in models.values() for row in get_shopify_rows(pages, handles)]


def to_shopify(products: list[dict]) -> bytes:
	out = io.StringIO(newline="")
	writer = csv.DictWriter(out, fieldnames=SHOPIFY_COLUMNS, lineterminator="\n", restval="")
	writer.writeheader()
	for row in read_shopify(products):
		writer.writerow({key: "" if value is None else as_text(str(value)) for key, value in row.items()})
	return out.getvalue().encode("utf-8")


def get_shopify_rows(pages: list[dict], handles: set[str]) -> list[dict]:
	first = pages[0]
	title = first["model_title"] if len(pages) > 1 else first["title"]
	handle = base = make_handle(title)
	number = 1
	while handle in handles:
		number += 1
		handle = f"{base}-{number}"
	handles.add(handle)
	images = list(dict.fromkeys(image for page in pages for image in page["images"]))[:SHOPIFY_IMAGES]
	rows = []
	for page in pages:
		for item in page["items"]:
			if item.get("selling") is None:
				continue
			row = {
				"URL handle": handle,
				"SKU": item["code"],
				"Barcodes": item["barcode"],
				"Price": say_amount(item["selling"]),
				"Cost per item": say_amount(item["cost"]) if item.get("cost") is not None else "",
				"Charge tax": "true",
				"Continue selling when out of stock": "deny",
				"Requires shipping": "true",
				"Fulfillment service": "manual",
				"Variant image URL": page["images"][0] if page["images"] and len(pages) > 1 else "",
			}
			options = get_options(page, item) or [("Title", "Default Title")]
			for index, (name, value) in enumerate(options, start=1):
				row[f"Option{index} name"], row[f"Option{index} value"] = name, value
			rows.append(row)
	rows[0].update(
		{
			"Title": title,
			"Description": f"<p>{html.escape(first['text'])}</p>" if first["text"] else "",
			"Vendor": first["brand"],
			"Type": first["category_label"],
			"Tags": first["category_label"].replace(",", " "),
			"Published on online store": "true",
			"Status": "active",
			"Gift card": "false",
			"SEO title": title[:SEO_TITLE_LENGTH],
			"SEO description": first["text"][:SEO_TEXT_LENGTH],
		}
	)
	for position, image in enumerate(images, start=1):
		if position > len(rows):
			rows.append({"URL handle": handle})
		rows[position - 1].update(
			{"Product image URL": image, "Image position": position, "Image alt text": title[:ALT_LENGTH]}
		)
	return rows


# ---------------------------------------------------------------------------------------------
# Google Merchant Center


GOOGLE_STOCK = {"in_stock": "in_stock", "backorder": "backorder", "out_of_stock": "out_of_stock"}


def to_google(products: list[dict], currency: str, title: str, website: str) -> bytes:
	"""The reseller's products at their selling prices. An item without a price is left out, Google refuses it. The link is the
	shop's page: a reseller whose own shop reads this file puts its own page in its place."""
	ElementTree.register_namespace("g", GOOGLE_NAMESPACE)
	feed = ElementTree.Element("rss", {"version": "2.0"})
	channel = ElementTree.SubElement(feed, "channel")
	add(channel, "title", title)
	add(
		channel,
		"link",
		website if re.match("https?://", website) else f"https://{website}" if website else "",
	)
	add(channel, "description", title)
	for product in products:
		for item in product["items"]:
			if item.get("selling") is None:
				continue
			entry = ElementTree.SubElement(channel, "item")
			add_google(entry, "id", merchant_id(item["code"]))
			add(entry, "title", product["title"][:MAX_TITLE_LENGTH])
			add(entry, "description", (product["text"] or product["title"])[:MAX_DESCRIPTION_LENGTH])
			add(entry, "link", item["url"])
			for index, image in enumerate(product["images"][: MAX_ADDITIONAL_IMAGES + 1]):
				add_google(entry, "additional_image_link" if index else "image_link", image)
			add_google(entry, "availability", GOOGLE_STOCK.get(item.get("availability"), "out_of_stock"))
			add_google(entry, "price", f"{say_amount(item['selling'])} {currency}")
			add_google(entry, "condition", item["condition"])
			add_google(entry, "brand", product["brand"])
			add_google(
				entry, "gtin", item["barcode"] if re.fullmatch(r"\d{8}|\d{12,14}", item["barcode"]) else ""
			)
			add_google(entry, "mpn", item["manufacturer_code"])
			if len(product["items"]) > 1 or product["option"]:
				add_google(entry, "item_group_id", merchant_id(product["model"]))
			if product["option"] and is_colour_attribute(product["option"][0]):
				add_google(entry, "color", product["option"][1])
			add_google(entry, "size", item["size"])
			add_google(entry, "product_type", product["category_label"])
	return ElementTree.tostring(feed, encoding="utf-8", xml_declaration=True)


# ---------------------------------------------------------------------------------------------
# Excel


def name_columns() -> dict[str, str]:
	return {
		"code": _("Reference"),
		"model": _("Model"),
		"name": _("Product"),
		"options": _("Options"),
		"brand": _("Brand"),
		"category": _("Category"),
		"barcode": _("Barcode"),
		"manufacturer_code": _("Manufacturer's reference"),
		"unit": _("Unit"),
		"currency": _("Currency"),
		"purchase_price": _("What I pay, without VAT"),
		"price": _("My selling price"),
		"price_includes_vat": _("VAT included"),
		"vat_rate": _("VAT, %"),
		"availability": _("Stock"),
		"description": _("Description"),
		"image": _("Picture"),
		"more_images": _("More pictures"),
		"url": _("Page"),
		"condition": _("Condition"),
	}


def name_values() -> dict[str, dict[str, str]]:
	return {
		"availability": {
			"in_stock": _("In stock"),
			"out_of_stock": _("Out of stock"),
			"backorder": _("On order"),
		},
		"condition": {"new": _("New"), "refurbished": _("Refurbished"), "used": _("Second-hand")},
	}


def to_excel(lines: list[dict], columns: list[str], facts: list[tuple[str, str]]) -> bytes:
	"""A sheet of products, and one that says what the file is."""
	named, words = name_columns(), name_values()

	def cell(key, value):
		if value is None:
			return None
		if isinstance(value, bool):
			return _("Yes") if value else _("No")
		if key in AMOUNTS:
			return float(say_amount(value))
		if key == "vat_rate":
			return float(value)
		if key == "options":
			value = say_options(value)
		elif key == "more_images":
			value = "\n".join(value)
		return ILLEGAL_CHARACTERS_RE.sub("", str(words.get(key, {}).get(value, value)))

	workbook = Workbook()
	sheet = workbook.active
	sheet.title = _("Products")[:31]
	sheet.append([named[key] for key in columns])
	for head in sheet[1]:
		head.font = Font(bold=True)
		head.fill = PatternFill("solid", fgColor="EFE9DD")
		head.alignment = Alignment(vertical="center")
	widths = [len(named[key]) for key in columns]
	for number, line in enumerate(lines):
		sheet.append([cell(key, line[key]) for key in columns])
		for index, written in enumerate(sheet[sheet.max_row]):
			keep_as_text(written)
			if columns[index] in AMOUNTS:
				written.number_format = "0.00"
			elif columns[index] in TEXTS_THAT_WRAP:
				written.alignment = Alignment(wrap_text=True, vertical="top")
			if number < SAMPLE:
				widths[index] = max(widths[index], len(str(written.value or "").split("\n")[0]))
	for index, width in enumerate(widths, start=1):
		sheet.column_dimensions[get_column_letter(index)].width = min(width + 2, MAX_WIDTH)
	sheet.freeze_panes = "A2"
	sheet.auto_filter.ref = sheet.dimensions

	about = workbook.create_sheet(_("About this file")[:31])
	for label, value in facts:
		about.append([label, ILLEGAL_CHARACTERS_RE.sub("", str(value))])
		about.cell(row=about.max_row, column=1).font = Font(bold=True)
		for written in about[about.max_row]:
			keep_as_text(written)
	about.column_dimensions["A"].width, about.column_dimensions["B"].width = 28, 60

	out = io.BytesIO()
	workbook.save(out)
	return out.getvalue()


def keep_as_text(cell) -> None:
	"""openpyxl makes a formula of a text that begins with "="."""
	if isinstance(cell.value, str):
		cell.data_type = "s"


def get_facts(
	title: str, issuer: str, count: int, prices: str, currency: str, with_vat: bool
) -> list[tuple[str, str]]:
	facts = [
		(_("Name"), title),
		(_("Made for"), issuer),
		(_("Made on"), formatdate(nowdate())),
		(_("Lines"), count),
	]
	if prices != NO_PRICE:
		facts.append((_("Currency"), currency))
	if prices in (SELLING, BOTH):
		facts.append((_("My selling prices"), _("VAT included") if with_vat else _("Without VAT")))
	if prices in (COST, BOTH):
		facts.append((_("What I pay"), _("Without VAT. Keep this file for yourself.")))
	return facts
