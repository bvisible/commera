# //// Neoffice — added file (no upstream equivalent). One product on one page: the shop's sheet, or a reseller's.
"""The shop's own is open to all and says what a visitor reads: the public price, the stock of the day, a code that leads back to
the page. A reseller's wears their brand and their price, and says nothing of the stock, which is not theirs."""

import hashlib
import json
from decimal import Decimal
from urllib.parse import quote

import frappe
from frappe import _
from frappe.utils import nowdate

from commera import guest_gates, shop
from commera.b2b.neo_settings import get_buyer_customer
from commera.commera_b2b.partner_api import counter
from commera.commera_b2b.partner_api.catalogue import site_url
from commera.commera_b2b.reseller_catalogues import access, book, choice, lines, pdf, pictures, profile, store
from commera.commera_b2b.reseller_catalogues.facts import fit_facts
from commera.commera_b2b.reseller_catalogues.pricing import Pricing
from commera.commera_b2b.reseller_catalogues.refusals import Refused
from commera.emails.notifications import get_brand_context
from commera.localization.market_prices import MarketPrices
from commera.platform.store_config import get_store_company
from commera.sdk.format import date as write_day
from commera.sdk.format import money
from commera.taxes.service import are_prices_tax_inclusive
from commera.webshop_catalog.product_page import NOTHING, get_main_settings

PAGE = "Style Attribute Variant"
PICTURE = (1300, 82)
SWITCH = "show_sheet"  # an option of the theme's « Product » section
PRINTS_A_MINUTE = 60  # of all visitors together; a sheet already printed today costs nothing


def find(handle: str) -> frappe._dict | None:
	"""The product behind the address of its page, when this shop sells it."""
	name = frappe.db.get_value(PAGE, {"route": handle, "is_published": 1}, "name")
	return next(iter(choice.find_pages(choice.only(products=[name]))), None) if name else None


# ---------------------------------------------------------------------------------------------
# The two sheets


class PublicPricing:
	"""What a visitor of this shop pays, in the shape a catalogue reads its prices."""

	def __init__(self):
		self.lists = MarketPrices.of(None).for_shop(shop.get_price_list())
		self.currency = self.lists.currency
		self.with_vat = are_prices_tax_inclusive(get_store_company())

	def read(self, codes):
		sale, compare_at = self.lists.get_shown_rates(codes)
		found = {code: self.lists.price(sale.get(code), compare_at.get(code)) for code in codes}
		return {code: (Decimal(str(price)) if price else None, 0) for code, price in found.items()}

	def sell(self, page, cost, rate):
		return {"selling": cost}


def make_shops(page) -> tuple[bytes, str]:
	"""(the PDF, the name of the product): the shop's own sheet of `page`."""
	pricing, issuer = PublicPricing(), get_brand_context()
	prices = lines.NO_PRICE if guest_gates.hides_public_prices() else lines.SELLING
	product = read_one(page, pricing, prices, stock=True)
	notes = []
	if prices == lines.SELLING:
		notes.append(_("VAT included") if pricing.with_vat else _("Without VAT"))
	if says_stock() and any(item.get("availability") == "in_stock" for item in product["items"]):
		notes.append(_("in stock on {0}").format(write_day(nowdate(), "long")))
	sheet = {
		"brand_name": issuer["name"] or "",
		"logo": embed_logo(issuer["logo"]),
		"logo_reads_on_brand": True,
		"colours": {
			"brand": "#171717",
			"on-brand": "#ffffff",
			"ink": "#171717",
			"accent": "#171717",
			"tint": "#f4f4f4",
		},
		"title": product["title"],
		"corner": site_url("").split("//")[-1].strip("/"),
		"foot": " · ".join(filter(None, (issuer["name"], issuer["address"]))),
		"shop_name": "",
		"with_prices": prices == lines.SELLING,
		"currency": pricing.currency,
		"price_note": " · ".join(notes),
		"is_the_shops": True,
	}
	return draw(sheet, product, code=make_code(product["url"])), product["title"]


def says_stock() -> bool:
	return get_main_settings().get("stock_display") != NOTHING


def is_offered() -> bool:
	"""The merchant's option on the page of a product: it opens the shop's sheet to all."""
	return bool(get_main_settings().get(SWITCH))


def get_product_sheets(handle: str, offered: bool = False) -> list[dict]:
	"""Jinja, on the page of a product: [{title, about, address}] of the sheets its reader may open. `offered`: the option of
	the section that asks."""
	customer = get_buyer_customer() if frappe.session.user != "Guest" else None
	kept = profile.read(customer.name) if customer and access.is_open(customer.name) else None
	is_reseller = bool(kept and kept.brand_saved and kept.margins_saved)
	page = find(handle) if (offered or is_reseller) and pdf.is_available() else None
	if not page:
		return []
	sheets = []
	if offered:
		sheets.append(
			{
				"title": _("Product sheet"),
				"about": _("PDF, without prices")
				if guest_gates.hides_public_prices()
				else _("PDF, with the price of the shop"),
				"address": f"/product-sheet/{quote(handle, safe='')}.pdf",
			}
		)
	if is_reseller:
		pricing = Pricing(customer.name, kept, shop.get_shop())
		found = lines.read_products([page], pricing, lines.SELLING, stock=False)
		price = found[0]["price"] if found else None
		about = ("PDF", kept.brand_name, money(float(price), pricing.currency) if price is not None else "")
		sheets.append(
			{
				"title": _("Sheet in my brand"),
				"about": ", ".join(filter(None, about)),
				"address": f"/account/product-sheet/{quote(handle, safe='')}.pdf",
			}
		)
	return sheets


def make_resellers(page, customer: str) -> tuple[bytes, str]:
	kept = profile.read(customer)
	if not kept.brand_saved:
		raise Refused("no_brand")
	if not kept.margins_saved:
		raise Refused("no_margins")
	pricing = Pricing(customer, kept, shop.get_shop())
	product = read_one(page, pricing, lines.SELLING, stock=False)
	sheet = book.describe(
		kept, product["title"], [product], {"layout": "product", "prices": lines.SELLING}, pricing
	)
	sheet["title"] = book.name_website(kept) or kept.brand_name
	return draw(sheet, product), product["title"]


def read_one(page, pricing, prices: str, stock: bool) -> dict:
	products = lines.read_products([page], pricing, prices, stock=stock)
	if not products:
		raise frappe.DoesNotExistError
	return products[0]


def draw(sheet: dict, product: dict, code: str = "") -> bytes:
	"""The PDF, made once a day for the same words: the same sheet asked for again is the one kept."""
	if not pdf.is_available():
		raise Refused("no_engine")
	product = {**product, "facts": fit_facts(product, bool(code))}
	picture = product["images"][0] if product["images"] else None
	said = [
		frappe.local.lang,
		sheet,
		{key: value for key, value in product.items() if key != "items"},
		code,
		nowdate(),
	]
	key = hashlib.sha256(json.dumps(said, default=str, sort_keys=True).encode()).hexdigest()
	if kept := store.read("sheet", key, "pdf"):
		return kept
	if counter.hit("sheets-of-the-shop", frappe.local.site, 60)[0] > PRINTS_A_MINUTE:
		raise Refused("too_fast")
	page = {
		"kind": "product",
		"product": book.dress(product, sheet, pictures.embed(picture, *PICTURE)),
		"code": code,
		"number": "",
	}
	content = pdf.render(book.to_document(sheet, book.draw(sheet, [page])))
	content = book.bind([content], product["title"], sheet["brand_name"], [])
	store.write("sheet", key, "pdf", content)
	return content


def embed_logo(address: str | None) -> str:
	path = pictures.get_path(address)
	if not path:
		return ""
	if path.lower().endswith(".svg"):  # the merchant's own file, shown as a picture: nothing in it runs
		with open(path, "rb") as handle:
			return pictures.to_data(handle.read(500_000), "image/svg+xml")
	return pictures.embed_png(address, 700)


def make_code(address: str) -> str:
	"""A code to scan that opens `address`, with the library Frappe draws its own with."""
	import pyqrcode

	return f"data:image/png;base64,{pyqrcode.create(address, error='M').png_as_base64_str(scale=5, quiet_zone=1)}"
