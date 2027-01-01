# //// Neoffice — added file (no upstream equivalent): the shop's quick order, a grid typed at the keyboard.
"""The quick order of the shop: a buyer types a reference, a name or a barcode, the grid of the model opens (the colours
as rows, the sizes as columns) and the quantities go to the shop's cart in one send.

It reads Commera's own catalogue (a model is the item the product pages are styled on, a colour is one of those pages,
a size is a row of it), prices the cells with the rule of the cart (the buyer's own list first) and counts the stock
the way the cart does. It imports nothing of the old shop; `old_shop_quick_order.py` leads the old page's calls here."""

import json

import frappe
from frappe import _
from frappe.query_builder import DocType
from frappe.utils import cint, cstr, flt, strip_html

from commera import guest_gates, shop
from commera.api.storefront import rate_limited_guest_api
from commera.catalog.base_prices import get_sales_units
from commera.catalog.option_rules import (
	DEFAULT_OPTION_ATTRIBUTE,
	DEFAULT_OPTION_VALUE,
	DEFAULT_SIZE_VALUE,
	SIZE_ATTRIBUTE,
	size_sort_key,
)
from commera.catalog.stock import get_available_stocks, get_quantity_available
from commera.catalog.swatches import get_swatch_map
from commera.catalog.variants import get_listed_items
from commera.commera.doctype.commera_cart.commera_cart import get_max_line_quantity, get_session_cart
from commera.commera_loyalty.product import get_gift_card_offer
from commera.localization import url
from commera.localization.market_prices import MarketPrices
from commera.platform.store_config import get_ecommerce_warehouse
from commera.sdk import cart as cart_sdk
from commera.sdk.catalog import translate_term
from commera.sdk.format import money, product_url
from commera.search import references
from commera.search.record_builder import images_for_variants, sizes_for_variants
from commera.search.spellings import holds
from commera.webshop_catalog.website_items import get_variants_off_sale

PAGE = "Style Attribute Variant"
SIZE_ROW = "Color Size Item"
PAGE_ROUTE = "/quick-order"
MAX_LINES = 200
SEARCH_LIMIT = 10
SEARCH_LIMIT_MAX = 25
# Pages that share a style: a search reads this many of them per model it may show.
PAGES_PER_MODEL = 6


# ---- who is offered the page --------------------------------------------------------------------------------------


def is_offered() -> bool:
	"""The cart the quick order fills is open to this reader, and takes orders: a shop that sells on quotes, or that
	shows no price, or that takes no order from a visitor, has no quick order."""
	return not guest_gates.is_cart_closed() and not guest_gates.is_quote_mode()


def require_offer():
	if not is_offered():
		frappe.throw(_("The quick order is not available in this shop."), frappe.PermissionError)


def get_page() -> dict | None:
	"""What the page of the quick order says to this reader, or None where the shop has no such page: `open` (type
	and order), `sign_in` (the shop answers its business buyers, or shows its prices, to signed-in ones only)."""
	if is_offered():
		state = "open"
	elif (
		guest_gates.is_visitor()
		and not guest_gates.takes_no_order()
		and not guest_gates.shows_no_price()
		and (shop.refuses_visitor_orders() or guest_gates.hides_public_prices())
	):
		state = "sign_in"
	else:
		return None
	return {
		"state": state,
		"signed_in": not guest_gates.is_visitor(),
		"max_lines": MAX_LINES,
		"search_limit": SEARCH_LIMIT,
		"cart_url": url("/cart"),
		"login_url": f"/login?redirect-to={PAGE_ROUTE}",
		"currency": MarketPrices.current().currency,
	}


def get_labels() -> dict:
	"""Every word the page's script writes, said in the reader's language (the page's own words are in its template)."""
	return {
		"pieces": _("pieces"),
		"lines": _("lines"),
		"variant_count": _("{0} variants"),
		"variants": _("Model · {0} variants"),
		"variant": _("Variant"),
		"open_grid": _("↵ open the grid"),
		"no_result": _("No model matches “{0}”."),
		"unknown_code": _("No item carries the code {0}."),
		"ambiguous_code": _("Several items carry this reference: give the name or the colour."),
		"model_unavailable": _("This model is not available in this shop."),
		"available": _("{0} in stock"),
		"few_left": _("Only {0} left"),
		"sold_out": _("Sold out"),
		"on_request": _("Price on request"),
		"in_stock": _("In stock"),
		"capped": _("Brought down to {0}"),
		"all_to_zero": _("All to zero"),
		"close": _("Close"),
		"add": _("Add"),
		"added": _("Pieces added to the cart: {0}."),
		"capped_line": _("{0}: {1} asked, {2} kept ({3} available)"),
		"brought_down": _("Brought down to the stock:"),
		"not_added": _("Not added:"),
		"view_cart": _("View the cart"),
		"nothing_to_send": _("Enter at least one quantity."),
		"too_many": _("{0} lines at most per send: nothing was added. Send in parts."),
		"resume": _("Resume the entry of {0} ({1} lines, {2} pieces)?"),
		"resume_yes": _("Resume"),
		"resume_no": _("Start again"),
		"full_screen": _("Full screen"),
		"leave_full_screen": _("Leave full screen"),
		"error": _("Something went wrong. Try again."),
		"decrease": _("One less"),
		"increase": _("One more"),
		"quantity": _("Quantity"),
		"list_price": _("{0} list price"),
	}


# ---- the lines of a send ------------------------------------------------------------------------------------------


def parse_lines(lines) -> dict:
	"""{item code: quantity} of a send: the same item asked twice is one wish; a blank or empty line is no line."""
	if isinstance(lines, str):
		try:
			lines = json.loads(lines)
		except ValueError:
			lines = None
	if not isinstance(lines, list):
		frappe.throw(_("The lines are invalid."))
	if len(lines) > MAX_LINES:
		frappe.throw(_("At most {0} lines per submission.").format(MAX_LINES))
	wanted = {}
	for line in lines:
		if not isinstance(line, dict):
			continue
		item_code, qty = cstr(line.get("item_code")).strip(), cint(line.get("qty"))
		if item_code and qty > 0:
			wanted[item_code] = wanted.get(item_code, 0) + qty
	return wanted


def get_shelf(item_codes: list) -> frappe._dict:
	"""What the shop says of these items: which it sells (listed, in this shop, not off sale), which carry a price for
	this buyer, what its stock holds (None: no count), the gift card's item, the most of one item a cart holds."""
	codes = list(item_codes)
	card = get_gift_card_offer()
	return frappe._dict(
		for_sale=get_listed_items(codes, sellable_only=True)
		- shop.get_unsold_items(codes)
		- get_variants_off_sale(codes),
		priced=set(codes) - MarketPrices.current().get_unavailable(codes),
		stocks=get_stocks(codes),
		card_item=card["item_code"] if card else None,
		most=get_max_line_quantity(),
	)


def check_lines(wanted: dict, held: dict, shelf: frappe._dict) -> tuple[list, list, list]:
	"""(accepted [(item, qty)], capped, refused): each item the shop cannot serve is named with its reason; a quantity
	over what the stock or a cart line allows is brought down and said. `held` is what the cart already holds."""
	accepted, capped, refused = [], [], []
	for item_code, qty in wanted.items():
		reason = get_refusal(item_code, shelf)
		stock = shelf.stocks.get(item_code)
		kept_before = cint(held.get(item_code))
		ceiling = shelf.most if stock is None else min(cint(stock), shelf.most)
		if not reason and ceiling - kept_before <= 0:
			if stock is not None and cint(stock) - kept_before <= 0:
				if kept_before:
					reason = _("Out of stock: {0} already in the cart, nothing more available.").format(
						item_code
					)
				else:
					reason = _("Out of stock: nothing available for {0}.").format(item_code)
			else:
				reason = _("You can add at most {0} of an item.").format(shelf.most)
		if reason:
			refused.append({"item_code": item_code, "qty": qty, "reason": reason})
			continue
		room = ceiling - kept_before
		if qty > room:
			capped.append({"item_code": item_code, "asked": qty, "kept": room, "available": ceiling})
			qty = room
		accepted.append((item_code, qty))
	return accepted, capped, refused


def get_refusal(item_code: str, shelf: frappe._dict) -> str | None:
	if item_code not in shelf.for_sale:
		return _("This item is not available in this shop.")
	if item_code == shelf.card_item:
		return _("Gift cards do not go through the quick order.")
	if item_code not in shelf.priced:
		return _("No price for this item on your price list (price on request).")
	return None


@rate_limited_guest_api("POST", limit=600, seconds=60 * 60)
def add_lines(lines=None):
	"""Puts the lines in the shop's cart, one at a time, so that a line the cart refuses leaves the others in.
	Answers {added, capped, refused, cart}: each ask the shop could not serve as asked is named."""
	require_offer()
	wanted = parse_lines(lines)
	held = get_held_quantities()
	accepted, capped, refused = check_lines(wanted, held, get_shelf(list(wanted)))

	added = []
	for item_code, qty in accepted:
		line = {"item_code": item_code, "qty": cint(qty), "attributes": None}
		if reason := add_one_line(line):
			refused.append({"item_code": item_code, "qty": line["qty"], "reason": reason})
		else:
			added.append({"item_code": item_code, "qty": line["qty"]})

	priced = cart_sdk.get_priced_cart()
	total = flt(priced["total"]) if priced else 0
	return {
		"added": added,
		"capped": capped,
		"refused": refused,
		"cart": {
			"qty": sum(line["qty"] for line in priced["lines"]) if priced else 0,
			"total": total,
			"formatted_total": money(total, priced["currency"] if priced else None),
			"url": url("/cart"),
		},
	}


def add_one_line(line: dict) -> str | None:
	"""Put one line in the shop's cart; the cart's reason when it refuses it (no price in this market, the cart full)."""
	frappe.db.savepoint("quick_order_line")
	try:
		cart_sdk.add_lines([line])
	except frappe.ValidationError as error:
		frappe.db.rollback(save_point="quick_order_line")
		frappe.clear_last_message()
		return strip_html(cstr(error))
	return None


def get_held_quantities() -> dict:
	"""What the shop's cart already holds, per item."""
	cart = get_session_cart(for_update=False)
	held = {}
	for line in cart.lines if cart else []:
		held[line.item_code] = held.get(line.item_code, 0) + cint(line.qty)
	return held


def get_stocks(item_codes: list) -> dict:
	"""{item code: what the shop can still sell, None where it keeps no count (made to order, on backorder)}."""
	codes = list(item_codes)
	details = get_available_stocks(codes, get_ecommerce_warehouse()) if codes else {}
	return {code: get_quantity_available(details[code]) if code in details else 0.0 for code in codes}


# ---- the grid of a model ------------------------------------------------------------------------------------------


def get_pages_by_style(styles: list) -> dict:
	"""{style: its published product pages this shop sells, in the order the merchant gave them}."""
	styles = [style for style in dict.fromkeys(styles) if style]
	if not styles:
		return {}
	rows = frappe.get_all(
		PAGE,
		filters={"item_style": ["in", styles], "is_published": 1},
		fields=["name", "route", "item_style", "display_name", "attribute_value", "configurator"],
		order_by="idx asc, attribute_value asc",
	)
	sold = set(shop.sold_pages([row.name for row in rows]))
	by_style = {}
	for row in rows:
		if row.name in sold:
			by_style.setdefault(row.item_style, []).append(row)
	return by_style


def get_pages(style: str) -> list:
	return get_pages_by_style([style]).get(style, [])


def get_sizes(page_names: list) -> dict:
	"""{page: [{size, item_code}]}: the sizes the shop offers, in the merchant's order."""
	return sizes_for_variants(list(page_names))


def get_images(page_names: list) -> dict:
	return {
		page: row["image"] for page, row in images_for_variants(list(page_names)).items() if row.get("image")
	}


def get_swatches(attribute: str) -> dict:
	return get_swatch_map(attribute)


def get_colour_attribute(configurator: str | None) -> str:
	"""The attribute the colours of a model are values of (Title where it has no colour)."""
	if not configurator:
		return DEFAULT_OPTION_ATTRIBUTE
	return (
		frappe.get_cached_value(PAGE_CONFIGURATOR, configurator, "item_attribute") or DEFAULT_OPTION_ATTRIBUTE
	)


PAGE_CONFIGURATOR = "Style Attribute Configurator"


def get_rates(item_codes: list, prices: MarketPrices) -> dict:
	"""{item code: (price, struck price)} as the cart charges this buyer: None where no list prices the item."""
	sale, compare_at = prices.get_shown_rates(item_codes)
	rates = {}
	for code in item_codes:
		price = prices.price(sale.get(code), compare_at.get(code))
		rates[code] = (price, prices.compare_at(price, compare_at.get(code)))
	return rates


def get_model_name(style: str, pages: list) -> str:
	"""A model sold in several colours has one page per colour, whose name often says that colour: the model is then
	called by its item's name, not by its first colour's."""
	names = {page.display_name for page in pages}
	return (pages[0].display_name if len(names) == 1 else None) or get_item_name(style)


def get_item_name(item_code: str) -> str:
	return frappe.get_cached_value("Item", item_code, "item_name") or item_code


@rate_limited_guest_api("POST", limit=1800, seconds=60 * 60)
def get_matrix(template=None):
	"""The grid of a model: its cells (one per size of each colour) with their price for this buyer and their stock,
	and the axes to draw (a model of one colour has no colour axis, a model of one size no size axis)."""
	require_offer()
	style = cstr(template).strip()
	pages = get_pages(style)
	sizes_by_page = get_sizes([page.name for page in pages])
	if not any(sizes_by_page.get(page.name) for page in pages):
		frappe.throw(_("This model is not available in this shop."), frappe.DoesNotExistError)

	colour_attribute = get_colour_attribute(pages[0].configurator)
	show_colour = len(pages) > 1 or any(page.attribute_value != DEFAULT_OPTION_VALUE for page in pages)
	all_sizes = {row["size"] for page in pages for row in sizes_by_page.get(page.name, [])}
	show_size = any(size != DEFAULT_SIZE_VALUE for size in all_sizes)

	cells = [
		(page, row)
		for page in pages
		for row in sorted(sizes_by_page.get(page.name, []), key=lambda row: size_sort_key(row["size"]))
	]
	item_codes = [row["item_code"] for _page, row in cells]
	prices = MarketPrices.current()
	rates, stocks, units = get_rates(item_codes, prices), get_stocks(item_codes), get_sales_units(item_codes)

	variants = []
	for page, row in cells:
		item_code = row["item_code"]
		price, struck = rates.get(item_code, (None, None))
		attrs, name = {}, [page.display_name or get_item_name(style)]
		if show_colour:
			attrs[colour_attribute] = page.attribute_value
			colour = translate_term(page.attribute_value)
			# A page often carries its colour in its name already ("Tee - Black"): it is not said twice.
			if f" {colour.lower()} " not in f" {name[0].lower()} ":
				name.append(colour)
		if show_size:
			attrs[SIZE_ATTRIBUTE] = row["size"]
			name.append(translate_term(row["size"]))
		variants.append(
			{
				"item_code": item_code,
				"item_name": " · ".join(name),
				"attrs": attrs,
				"price": price,
				"formatted_price": None if price is None else money(price, prices.currency),
				"list_price": struck,
				"formatted_list_price": None if struck is None else money(struck, prices.currency),
				"stock": stocks.get(item_code, 0.0),
				"uom": units.get(item_code),
			}
		)

	attributes = []
	if show_colour:
		values = list(dict.fromkeys(page.attribute_value for page in pages))
		swatches = get_swatches(colour_attribute)
		attributes.append(
			{
				"attribute": colour_attribute,
				"label": translate_term(colour_attribute),
				"values": values,
				"labels": {value: translate_term(value) for value in values},
				"swatches": {value: swatches[value] for value in values if value in swatches},
			}
		)
	if show_size:
		values = sorted(all_sizes, key=size_sort_key)
		attributes.append(
			{
				"attribute": SIZE_ATTRIBUTE,
				"label": translate_term(SIZE_ATTRIBUTE),
				"values": values,
				"labels": {},
				"swatches": {},
			}
		)

	images = get_images([page.name for page in pages])
	image = next((images[page.name] for page in pages if page.name in images), None)
	return {
		"template": {
			"item_code": style,
			"name": get_model_name(style, pages),
			"image": image,
			"route": product_url(pages[0].route),
		},
		"attributes": attributes,
		"variants": variants,
		"currency": prices.currency,
		"simple": not attributes and len(variants) == 1,
	}


# ---- finding a model ----------------------------------------------------------------------------------------------


def find_items(code: str) -> list:
	"""The items a code typed whole names: a barcode first, then an item code, then a reference (a manufacturer's or
	a supplier's, see search/references.py): a reference shorter than three characters is a fragment, not a code."""
	if barcode_item := frappe.db.get_value("Item Barcode", {"barcode": code, "parenttype": "Item"}, "parent"):
		return [barcode_item]
	if frappe.db.exists("Item", code):
		return [code]
	if len(code) >= references.SHORTEST:
		return list(references.referenced_items(code))
	return []


def locate(item_code: str) -> frappe._dict | None:
	"""Where the shop sells this item: its model, its page, its size, how many cells the model has. An item that is
	the model itself (the item the pages are styled on) is found without a size. None where the shop sells it nowhere."""
	rows = frappe.get_all(
		SIZE_ROW, filters={"item_code": item_code, "parenttype": PAGE}, fields=["parent", "size"]
	)
	size_of = {row.parent: row.size or "" for row in rows}
	page, size = None, None
	if size_of:
		sold = shop.sold_pages(list(size_of))
		published = frappe.get_all(
			PAGE,
			filters={"name": ["in", sold], "is_published": 1},
			fields=["name", "route", "item_style", "display_name", "attribute_value", "configurator"],
			order_by="idx asc, attribute_value asc",
		)
		if published:
			page, size = published[0], size_of[published[0].name]
	if not page:
		pages = get_pages(item_code)
		page = pages[0] if pages else None
	if not page:
		return None
	pages = get_pages(page.item_style)
	sizes = get_sizes([each.name for each in pages])
	if size is not None and not any(row["item_code"] == item_code for row in sizes.get(page.name, [])):
		return None  # off sale
	image = get_images([page.name]).get(page.name)
	return frappe._dict(
		style=page.item_style,
		page=page,
		size=size,
		cells=sum(len(rows) for rows in sizes.values()),
		route=product_url(page.route),
		image=image,
	)


def resolve(code) -> frappe._dict | None:
	"""The item a typed or scanned code names, with its model and (where the model has several cells) its cell;
	`ambiguous` where several items carry the reference; None where nothing the shop sells carries it."""
	code = cstr(code).strip()
	found = find_items(code) if code else []
	if not found:
		return None
	if len(found) > 1:
		return frappe._dict(ambiguous=True)
	place = locate(found[0])
	if not place:
		return None
	attrs = {}
	if place.cells > 1 and place.size is not None:
		if place.page.attribute_value and place.page.attribute_value != DEFAULT_OPTION_VALUE:
			attrs[get_colour_attribute(place.page.configurator)] = place.page.attribute_value
		if place.size and place.size != DEFAULT_SIZE_VALUE:
			attrs[SIZE_ATTRIBUTE] = place.size
	return frappe._dict(
		item_code=found[0],
		item_name=get_item_name(found[0]),
		template=place.style,
		attrs=attrs,
		route=place.route,
		image=place.image,
	)


@rate_limited_guest_api("POST", limit=1800, seconds=60 * 60)
def resolve_code(code=None):
	"""A code scanned or typed whole: the item it names with its model, `unknown`, or `ambiguous`."""
	require_offer()
	code = cstr(code).strip()
	found = resolve(code)
	if not found:
		return {"unknown": True, "code": code}
	if found.ambiguous:
		return {"ambiguous": True, "code": code}
	return {
		"item_code": found.item_code,
		"item_name": found.item_name,
		"template": found.template,
		"attrs": found.attrs,
		"route": found.route,
		"image": found.image,
	}


def escape_like(text: str) -> str:
	return text.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")


def find_styles(query: str, limit: int) -> list:
	"""The models whose name, code or size code holds what was typed, by name, only those this shop sells."""
	page, size, item = DocType(PAGE), DocType(SIZE_ROW), DocType("Item")
	typed = escape_like(query)
	rows = (
		frappe.qb.from_(page)
		.left_join(size)
		.on((size.parent == page.name) & (size.parenttype == PAGE))
		.left_join(item)
		.on(item.name == page.item_style)
		.select(page.name, page.item_style, page.display_name)
		.distinct()
		.where(page.is_published == 1)
		.where(
			holds(page.display_name, typed)
			| holds(item.item_name, typed)
			| holds(page.item_style, typed)
			| holds(size.item_code, typed)
		)
		.orderby(page.display_name)
		.orderby(page.name)
		.limit(limit * PAGES_PER_MODEL)
		.run(as_dict=True)
	)
	sold = set(shop.sold_pages([row.name for row in rows]))
	styles = []
	for row in rows:
		if row.name in sold and row.item_style and row.item_style not in styles:
			styles.append(row.item_style)
	return styles[:limit]


def build_cards(styles: list) -> list:
	"""The suggestion of each model: its name, its picture, its page, how many cells its grid has."""
	by_style = get_pages_by_style(styles)
	names = [page.name for pages in by_style.values() for page in pages]
	sizes, images = get_sizes(names), get_images(names)
	cards = []
	for style in styles:
		pages = by_style.get(style)
		if not pages:
			continue
		count = sum(len(sizes.get(page.name, [])) for page in pages)
		if not count:
			continue
		cards.append(
			{
				"kind": "template" if count > 1 else "item",
				"item_code": style,
				"name": get_model_name(style, pages),
				"image": next((images[page.name] for page in pages if page.name in images), None),
				"route": product_url(pages[0].route),
				"variant_count": count,
			}
		)
	return cards


@rate_limited_guest_api("POST", limit=1800, seconds=60 * 60)
def search_references(query=None, limit=SEARCH_LIMIT):
	"""The models to suggest for what was typed. A code typed whole comes first: as its cell where the model has
	several, as the model where it has one."""
	require_offer()
	query = cstr(query).strip()
	if len(query) < 2:
		return []
	limit = min(max(cint(limit) or SEARCH_LIMIT, 1), SEARCH_LIMIT_MAX)
	exact = resolve(query)
	styles = find_styles(query, limit)
	cards = []
	if exact and not exact.ambiguous:
		if exact.attrs:
			cards.append(
				{
					"kind": "variant",
					"item_code": exact.item_code,
					"name": exact.item_name,
					"template": exact.template,
					"attrs": exact.attrs,
					"image": exact.image,
					"route": exact.route,
					"variant_count": 0,
				}
			)
			styles = [style for style in styles if style != exact.template]
		else:
			styles = [exact.template, *(style for style in styles if style != exact.template)]
	return cards + build_cards(styles[:limit])
