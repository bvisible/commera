# //// Neoffice — added file (no upstream equivalent). What each page of "Catalogues" is drawn from.
"""One place for the five pages of the account: who may open them, where a page leads who is not there yet, and what the browser
starts with. What changes afterwards goes through the storefront API."""

import frappe
from babel.dates import format_skeleton
from frappe import _
from frappe.utils import cint, now_datetime

from commera import shop
from commera.b2b.neo_settings import get_buyer_customer
from commera.commera_b2b.reseller_catalogues import (
	CATALOGUE,
	FEED,
	access,
	book,
	brand,
	choice,
	feeds,
	languages,
	lines,
	logo,
	making,
	margins,
	pdf,
	preview,
	profile,
	share,
	words,
)
from commera.commera_b2b.reseller_catalogues.pricing import Pricing
from commera.discovery.seo import apply_title_template, default_seo, get_store_name
from commera.localization import url
from commera.localization.formatter import Formatter
from commera.shop_contact import get_contact_link

HOME = "/account/catalogues"
ADDRESSES = {
	"catalogues": HOME,
	"brand": f"{HOME}/brand",
	"margins": f"{HOME}/margins",
	"feeds": f"{HOME}/feeds",
	"new": f"{HOME}/new",
	"new_feed": f"{HOME}/new?feed=1",
}


def get_catalogue_fonts() -> str:
	"""Jinja: the fonts of a catalogue, for the page that draws one small."""
	return book.get_font_faces(inline=False)


def go_to(address: str):
	frappe.flags.redirect_location = url(address)
	raise frappe.Redirect(302)


def open_page(context, name: str, title: str, stays_when_cut: bool = False) -> frappe._dict:
	"""{customer, kept, …} of who may be here. Anybody else is led to their account: an address of the old shop lands here too."""
	customer = get_buyer_customer()
	if not access.shows_page(customer):
		go_to("/account")
	is_cut = not access.is_open(customer.name)
	if is_cut and not stays_when_cut:
		go_to(HOME)
	kept = profile.read(customer.name)
	page = frappe._dict(
		customer=customer,
		kept=kept,
		active=name,
		is_cut=is_cut,
		has_tabs=bool(kept.brand_saved or kept.margins_saved) and not is_cut,
		address={key: url(address) for key, address in ADDRESSES.items()},
		shop_name=get_store_name(),
	)
	context.no_cache = 1
	context.catalogue_page = page
	context.seo = {**default_seo(), "title": apply_title_template(title), "noindex": True}
	return page


# ---------------------------------------------------------------------------------------------
# The list, or the first steps


def open_list(context) -> None:
	page = open_page(context, "catalogues", _("Catalogues"), stays_when_cut=True)
	name = page.customer.name
	page.rows = [words.describe_catalogue(row) for row in words.list_catalogues(name)]
	if page.is_cut:
		exception = access.get_exception(name)
		page.cut_on = words.say_day(exception.decided_on) if exception and exception.decided_on else ""
		page.contact_link = get_contact_link(_("My catalogues"))
		return
	page.keep_days = making.KEEP_DAYS
	page.share_days = share.DAYS
	page.share_limit = share.MAX_MESSAGE
	page.is_first = not page.rows and not frappe.db.count(FEED, {"customer": name})
	if page.is_first:
		page.steps = describe_steps(page.kept, page.address)
		page.sheets = preview.show_first(name)


def describe_steps(kept, address: dict) -> list[dict]:
	"""The three things to do, with the one to do now."""
	steps = [
		{
			"title": _("My brand"),
			"text": _("Your logo, your colours, your contact details"),
			"address": address["brand"],
			"done": bool(kept.brand_saved),
		},
		{
			"title": _("My margins"),
			"text": _("What you add to our prices"),
			"address": address["margins"],
			"done": bool(kept.margins_saved),
		},
		{
			"title": _("A first catalogue"),
			"text": _("Your products, then how it looks"),
			"address": address["new"],
			"done": False,
		},
	]
	now = next(step for step in steps if not step["done"])
	return [{**step, "now": step is now} for step in steps]


# ---------------------------------------------------------------------------------------------
# The brand, the margins


def open_brand(context) -> None:
	page = open_page(context, "brand", _("My brand"))
	kept = page.kept
	values = {field: kept.get(field) or "" for field in brand.FIELDS}
	if not kept.brand_saved:
		values.update(suggest_brand(page.customer))
	page.form = {
		"values": values,
		"logo": f"data:image/png;base64,{kept.logo}" if kept.logo else "",
		"logo_limit": logo.MAX_BYTES,
		"next": "" if kept.margins_saved else page.address["margins"],
	}
	page.limits = brand.TEXT_LIMITS
	page.address_limit = brand.ADDRESS_LENGTH


def suggest_brand(customer) -> dict:
	"""What the shop knows of them already, to correct rather than to type."""
	return {
		"brand_name": (customer.customer_name or "")[: brand.TEXT_LIMITS["brand_name"]],
		"contact_email": frappe.session.user if "@" in frappe.session.user else "",
		"vat_number": (customer.get("tax_id") or "")[: brand.TEXT_LIMITS["vat_number"]],
	}


def open_margins(context) -> None:
	page = open_page(context, "margins", _("My margins"))
	kept = page.kept
	pricing = Pricing(page.customer.name, kept, shop.get_shop())
	page.vat_label = ""
	if pricing.charges_vat:
		rate = say_percent(pricing.standard_rate) if pricing.standard_rate else ""
		page.vat_label = _("{0} % VAT included").format(rate) if rate else _("VAT included")
	page.currency = pricing.currency
	page.roundings = [
		("0.05", _("5 ct.")),
		("0.10", _("10 ct.")),
		("1.00", _("1 franc") if pricing.currency == "CHF" else "1"),
		("none", _("No", context="No rounding")),
	]
	page.rounding_lines = {
		"0.05": _("Rounded to 5 centimes"),
		"0.10": _("Rounded to 10 centimes"),
		"1.00": _("Rounded to the franc") if pricing.currency == "CHF" else _("Rounded to 1"),
		"none": _("Not rounded"),
	}
	page.form = {
		"percent": say_percent(kept.margin_percent),
		"rounding": kept.rounding,
		"with_vat": cint(kept.with_vat),
		"rules": describe_rules(kept.margins),
		"next": ""
		if frappe.db.count(CATALOGUE, {"customer": page.customer.name})
		else page.address["catalogues"],
		"is_first": not kept.margins_saved,
	}
	page.offer = page.form["offer"] = choice.get_offer()
	page.max_rules = margins.MAX_RULES


def say_percent(value) -> str:
	"""60, 12.5: as it is typed in a box of numbers."""
	return f"{float(value or 0):g}"


def describe_rules(rules: list) -> list[dict]:
	"""The margins of their own with the name and the picture a person knows them by. One for something gone keeps its row, to
	be taken away."""
	products = preview.describe_products([rule.target for rule in rules if rule.kind == margins.PRODUCT])
	labels = choice.get_labels([rule.target for rule in rules if rule.kind == margins.CATEGORY])
	described = []
	for rule in rules:
		known = products.get(rule.target, {}) if rule.kind == margins.PRODUCT else {}
		described.append(
			{
				"kind": rule.kind,
				"target": rule.target,
				"percent": say_percent(rule.percent),
				"label": known.get("title") or labels.get(rule.target) or rule.target,
				"image": known.get("image") or "",
			}
		)
	return described


# ---------------------------------------------------------------------------------------------
# The feeds


def open_feeds(context) -> None:
	page = open_page(context, "feeds", _("Product feeds"))
	page.rows = [words.describe_feed(row) for row in words.list_feeds(page.customer.name)]
	page.max_feeds = feeds.MAX_FEEDS
	page.unread_days = feeds.UNREAD_DAYS


# ---------------------------------------------------------------------------------------------
# Making a catalogue, or a feed


def open_making(context) -> None:
	"""`?from=<catalogue>`: its choice and its look to start from. `?feed=1`: the same two steps make a feed."""
	is_feed = bool(cint(frappe.form_dict.get("feed")))
	page = open_page(
		context, "feeds" if is_feed else "catalogues", _("New feed") if is_feed else _("New catalogue")
	)
	if not page.kept.margins_saved:
		go_to(HOME)
	if is_feed and frappe.db.count(FEED, {"customer": page.customer.name}) >= feeds.MAX_FEEDS:
		go_to(ADDRESSES["feeds"])
	page.is_feed = is_feed
	page.formats = describe_feed_formats() if is_feed else describe_formats()
	page.languages = languages.get_offer()
	page.offer = choice.get_offer()
	page.form = {
		"is_feed": is_feed,
		"title": name_catalogue() if not is_feed else _("My online shop"),
		"title_limit": feeds.MAX_TITLE if is_feed else making.MAX_TITLE,
		"chosen": choice.only(),
		"options": {
			"format": pick_format(page.kept, is_feed),
			"prices": lines.SELLING,
			"order_form": True,
			"language": languages.get_own(),
			**making.DEFAULTS,
		},
		"offer": page.offer,
		"brand_saved": bool(page.kept.brand_saved),
		"home": page.address["feeds" if is_feed else "catalogues"],
	}
	if not is_feed:
		start_from(page, frappe.form_dict.get("from"))
	# A switch bound to a number stays off, whatever the number says.
	page.form["options"]["order_form"] = bool(page.form["options"]["order_form"])


def pick_format(kept, is_feed: bool) -> str:
	if is_feed:
		return feeds.GOOGLE
	return making.PDF if pdf.is_available() and kept.brand_saved else making.EXCEL


def start_from(page, name) -> None:
	if not name:
		return
	row = making.find(page.customer.name, name)
	page.form["title"] = row.title
	page.form["chosen"] = choice.from_doc(CATALOGUE, row.name)
	offered = [language["code"] for language in page.languages]
	for key in page.form["options"]:
		if key != "language" or row.language in offered:
			page.form["options"][key] = row.get(key)


def name_catalogue() -> str:
	"""Catalogue December 2026: a name to start from."""
	month = format_skeleton("yMMMM", now_datetime(), locale=Formatter.current().date_locale)
	return _("Catalogue {0}", context="Catalogue December 2026").format(month)


def describe_formats() -> list[dict]:
	formats = [
		(making.PDF, "book_open", _("For your customers: a cover, pages, an order form")),
		(making.EXCEL, "sheet", _("A table to open and to sort")),
		(making.CSV, "table", _("For another program")),
		(making.SHOPIFY, "bag", _("Imports into your Shopify shop")),
	]
	return [
		{"value": value, "label": making.name_kind(value), "icon": icon, "text": text}
		for value, icon, text in formats
		if value != making.PDF or pdf.is_available()
	]


def describe_feed_formats() -> list[dict]:
	return [
		{"value": value, "label": making.name_kind(value), "icon": icon, "text": text}
		for value, icon, text in (
			(feeds.GOOGLE, "store", _("For a price comparison site or Google")),
			(feeds.CSV, "table", _("For your online shop")),
			(feeds.JSON, "braces", _("For a developer")),
		)
	]
