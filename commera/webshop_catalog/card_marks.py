# //// Neoffice — added file (no upstream equivalent)
"""What a card says and offers beyond its price, in the words the merchant chose for the page. Everything is read for the
whole list at once: a card more costs no query more."""

from dataclasses import dataclass
from html import unescape

import frappe
from frappe import _
from frappe.utils import cint, flt, strip_html
from frappe.utils.caching import request_cache

from commera import guest_gates
from commera.booked_items import get_booked_items
from commera.catalog.option_rules import DEFAULT_OPTION_ATTRIBUTE, SIZE_ATTRIBUTE, VARIANT_OPTION_VALUE
from commera.catalog.stock import get_quantity_available
from commera.commera_loyalty.sales import get_card_items
from commera.localization import theme_content
from commera.localization.market_prices import MarketPrices
from commera.sdk import format as formats
from commera.shop_contact import get_contact
from commera.webshop_catalog import condition, content, restock, shop_sheet
from commera.webshop_catalog.product_page import NOTHING, get_main_settings, get_stock_line, make_line
from commera.webshop_catalog.quantities import get_measured_units
from commera.webshop_catalog.sold_units import get_sold_items
from commera.webshop_catalog.used_units import get_grade, get_grades

# One click adds the product, opens the choice of its size, asks for the e-mail of its return, asks for its price, or
# leads to the page where its day is chosen.
PRODUCT_DOCTYPE = "Style Attribute Variant"
ADD, CHOOSE, NOTIFY, ASK, BOOK = "add", "choose", "notify", "ask", "book"
SUMMARY_LENGTH = 160
DEFAULT_ANSWER = "We reply within one working day."


@dataclass
class Facts:
	"""What the cards of a list need, each read once for all of them."""

	settings: dict
	sizes: dict[str, frappe._dict]
	stock: dict[str, dict]
	sellable: set[str]
	used: set[str]
	sold: set[str]
	units: dict[str, str]
	grades: dict[str, str]
	gift_cards: set[str]
	sells_here: bool
	writes_back: bool
	answer: str | None
	with_other_options: set[str]
	with_film: set[str]
	summaries: dict[str, str]
	prices: dict[str, tuple[float, int]]
	booked: dict[str, str]


def add_card_marks(product_cards: list[dict], cards: list[dict], stock: dict, sellable: set[str]) -> None:
	"""Add to each `product_card` the parts that hold something. `cards` are the rows they were made from, in the same
	order; `stock` and `sellable` are what the list has read of their sizes."""
	if not product_cards:
		return
	facts = read_facts(cards, stock, sellable)
	for product_card, card in zip(product_cards, cards, strict=True):
		sizes = [size["item_code"] for size in card["sizes"]]
		style = card.get("item_style")
		marks = {
			"action": (action := get_action(product_card, sizes, facts)),
			"choice": action == CHOOSE and card["name"] in facts.with_other_options and "option",
			"booking": action == BOOK and get_booking(sizes, facts),
			"stock_line": get_card_line(product_card, sizes, facts),
			"condition": get_shared_condition(sizes, facts),
			"has_video": style in facts.with_film,
			"reference": get_reference(style, sizes, facts),
			"summary": facts.summaries.get(style),
			**(get_price_words(sizes, facts) if product_card["price"] is not None else {}),
		}
		product_card["size_count"] = len(sizes)
		product_card.update({name: value for name, value in marks.items() if value})
		if product_card.get("summary") == product_card["title"]:
			del product_card["summary"]


def read_facts(cards: list[dict], stock: dict, sellable: set[str]) -> Facts:
	codes = list(dict.fromkeys(size["item_code"] for card in cards for size in card["sizes"]))
	styles = list(dict.fromkeys(card["item_style"] for card in cards if card.get("item_style")))
	sizes = read_sizes(codes)
	used = {code for code, size in sizes.items() if size.get(condition.FIELD) in condition.FEED_VALUES}
	gone = [code for code in used if code not in sellable]
	settings = get_main_settings()
	return Facts(
		settings=settings,
		sizes=sizes,
		stock=stock,
		sellable=sellable,
		used=used,
		sold=get_sold_items(gone) if gone else set(),
		units=get_measured_units(codes),
		grades=get_grades() if used else {},
		gift_cards=get_card_items(),
		sells_here=not (guest_gates.takes_no_order() or guest_gates.hides_prices()),
		writes_back=bool(settings.get("show_notify")) and restock.is_offered(),
		answer=get_answer(settings),
		with_other_options=read_pages_with_other_options([card["name"] for card in cards]),
		with_film=read_pages_with_film(styles),
		summaries=read_summaries(styles),
		prices=read_prices(cards),
		booked=get_booked_items(codes),
	)


def read_sizes(item_codes: list[str]) -> dict[str, frappe._dict]:
	"""{size: the delay its Item says, its state as its sheet says it}"""
	if not item_codes:
		return {}
	said = shop_sheet.read_sizes(item_codes, shop_sheet.CONDITION_FIELDS)
	rows = frappe.get_all("Item", filters={"name": ("in", item_codes)}, fields=["name", "lead_time_days"])
	return {row.name: frappe._dict(said.get(row.name, {}), **row) for row in rows}


# Sizes that do not cost the same


def read_prices(cards: list[dict]) -> dict[str, tuple[float, int]]:
	"""{size: (its price, the percent taken off its own old price)}, for the products of several sizes"""
	codes = [size["item_code"] for card in cards if len(card["sizes"]) > 1 for size in card["sizes"]]
	if not codes or guest_gates.hides_prices():
		return {}
	market = MarketPrices.current()
	sale, compare_at = market.get_shown_rates(codes)
	prices = {}
	for code in codes:
		price = market.price(sale.get(code), compare_at.get(code))
		if price is not None:
			before = market.compare_at(price, compare_at.get(code))
			prices[code] = price, round((1 - price / before) * 100) if before else 0
	return prices


def get_price_words(sizes: list[str], facts: Facts) -> dict[str, str]:
	"""A card shows the price of its cheapest size: the words around it when the others cost more, or save something else."""
	priced = [facts.prices[code] for code in sizes if code in facts.prices]
	words = {}
	if len({price for price, _percent in priced}) > 1:
		words["price_from"] = _("from {0}", context="A price")
	if len(percents := {percent for _price, percent in priced}) > 1:
		words["top_saving"] = _("up to \u2212{0}%").format(max(percents))
	return words


# What one click does


def get_action(product_card: dict, sizes: list[str], facts: Facts) -> str | None:
	if product_card.get("price_on_request"):
		return ASK
	if (booking := get_booking(sizes, facts)) is not None:  # the cart asks for no day
		return BOOK if booking and not product_card.get("prices_hidden") else None
	if not facts.sells_here or product_card.get("sign_in_to_order") or product_card["price"] is None:
		return None
	if facts.gift_cards.intersection(sizes):  # its amount is chosen on its page
		return None
	if product_card["available"]:
		return ADD if len(sizes) == 1 else CHOOSE
	# A used unit never comes back: there is no e-mail to promise.
	return NOTIFY if facts.writes_back and not facts.used.issuperset(sizes) else None


def get_booking(sizes: list[str], facts: Facts) -> str | None:
	"""Where one of these sizes is booked for a day, "" where the site takes no booking; None for what a cart takes."""
	return next((facts.booked[code] for code in sizes if code in facts.booked), None)


def read_pages_with_other_options(pages: list[str]) -> set[str]:
	"""The pages where a buyer chooses something else than a size: a length, a pack, a voltage."""
	filters = {
		"parenttype": PRODUCT_DOCTYPE,
		"parent": ("in", pages),
		"attribute": ("not in", (SIZE_ATTRIBUTE, _(SIZE_ATTRIBUTE), DEFAULT_OPTION_ATTRIBUTE)),
	}
	return set(frappe.get_all(VARIANT_OPTION_VALUE, filters=filters, pluck="parent", distinct=True))


# The state


def get_card_line(product_card: dict, sizes: list[str], facts: Facts) -> dict | None:
	"""{text, tone}: what the page says of the size, or of what all its sizes hold together."""
	if product_card.get("price_on_request"):
		return facts.answer and {"text": facts.answer, "tone": "green"}
	if product_card["price"] is None and not product_card.get("prices_hidden"):
		return None  # the line of the price already says that it is not for sale
	if get_booking(sizes, facts) is not None:
		return None  # the page where it is booked says what is free
	line = get_line_of_all(sizes, facts) if product_card["available"] else get_sold_out_line(sizes, facts)
	return line and {"text": line["text"], "tone": line["tone"]}


def get_sold_out_line(sizes: list[str], facts: Facts) -> dict:
	if facts.sold.issuperset(sizes):
		return make_line(_("Sold", context="A used unit"), "gray")
	return make_line(_("Sold out"), "gray")


def get_line_of_all(sizes: list[str], facts: Facts) -> dict | None:
	for_sale = [code for code in sizes if code in facts.sellable]
	delays = {code: get_delay(code, facts) for code in for_sale}
	on_the_shelf = [code for code in for_sale if delays[code] is None]
	if not on_the_shelf:
		return get_card_order_line(list(delays.values()))
	quantities = [get_shelf_quantity(facts.stock[code]) for code in on_the_shelf]
	quantity = None if None in quantities else sum(quantities)
	if facts.used.issuperset(sizes):
		return get_used_line(on_the_shelf[0], quantity, facts)
	units = {facts.units.get(code) for code in on_the_shelf}
	size = {"price": 0, "available": True, "quantity_available": quantity}
	return get_stock_line(size, facts.settings, units.pop() if len(units) == 1 else None)


def get_delay(item_code: str, facts: Facts) -> int | None:
	"""The days a size takes when nothing of it waits on the shelf (0: nobody knows); None when some of it does."""
	held = facts.stock[item_code]
	source = held.get("source")
	if source and source["from_supplier"]:
		return cint(source["days"])
	if held.get("backorder") and flt(held["stock_qty"]) <= 0:
		return cint(facts.sizes[item_code].get("lead_time_days"))
	return None


def get_shelf_quantity(held: dict) -> float | None:
	"""What the page announces: the first stock it offers when it offers several, never what two of them add up to."""
	source = held.get("source")
	return get_quantity_available(held) if held.get("unlimited") or not source else source["quantity"]


def get_card_order_line(delays: list[int]) -> dict:
	"""Of several sizes, the longest delay: nobody then waits longer than the card said."""
	days = max(delays) if all(delays) else 0
	if not days:
		return make_line(_("On backorder"), "amber")
	return make_line(_("On order, 1 day") if days == 1 else _("On order, {0} days").format(days), "amber")


def get_used_line(item_code: str, quantity: float | None, facts: Facts) -> dict | None:
	grade = facts.grades.get(get_grade(facts.sizes[item_code]))
	left = int(flt(quantity))
	if left <= 0 or facts.settings.get("stock_display") == NOTHING:
		return make_line(grade, "green") if grade else None
	pieces = _("1 piece") if left == 1 else _("{0} pieces").format(formats.number(left))
	if not grade:
		return make_line(pieces, "green")
	text = _("{0}, {1}", context="The condition of a used unit, then how many are left").format(grade, pieces)
	return make_line(text, "green")


def get_answer(settings) -> str | None:
	"""How fast the shop answers who asks for a price: the merchant's own line, the default one in fewer words."""
	note = unescape(settings.get("price_request_note") or "").strip()
	if not note or not get_contact().get("email"):
		return None
	return _("Reply within one working day") if note in (DEFAULT_ANSWER, _(DEFAULT_ANSWER)) else note


# The mark, the film, the reference and the text


def get_shared_condition(sizes: list[str], facts: Facts) -> str | None:
	"""« Second-hand » on a card whose every size is; the page says it size by size."""
	if not sizes or not facts.used.issuperset(sizes):
		return None
	return _(facts.sizes[sizes[0]][condition.FIELD])


def get_reference(style: str | None, sizes: list[str], facts: Facts) -> str | None:
	"""The code of the size when there is one, else the one the sizes share."""
	if not facts.settings.get("show_reference"):
		return None
	return sizes[0] if len(sizes) == 1 else style


def read_pages_with_film(styles: list[str]) -> set[str]:
	if not styles:
		return set()
	sheets = shop_sheet.read_products(styles, [shop_sheet.OTHER_VIDEO], [shop_sheet.VIDEOS])
	return {style for style, sheet in sheets.items() if content.get_shown_videos(sheet)}


def read_summaries(styles: list[str]) -> dict[str, str]:
	"""{product: a line of text}: its short text, else the start of what its page says, in the reader's language."""
	if not styles:
		return {}
	rows = frappe.get_all("Item", filters={"name": ("in", styles)}, fields=["name", "description"])
	sheets = shop_sheet.read_products(styles, [shop_sheet.SHORT_TEXT])
	own_texts = {style: sheet[shop_sheet.SHORT_TEXT] for style, sheet in sheets.items()}
	short_texts = theme_content.get_short_texts([style for style, text in own_texts.items() if text])
	long_texts = shop_sheet.get_long_texts([style for style in styles if not own_texts.get(style)])
	in_their_language = theme_content.get_long_texts(list(long_texts))
	descriptions = theme_content.read("Item", styles, ["description"])
	summaries = {}
	for row in rows:
		if own_texts.get(row.name):
			text = short_texts.get(row.name) or own_texts[row.name]
		elif long_texts.get(row.name):
			text = in_their_language.get(row.name) or long_texts[row.name]
		else:
			text = descriptions.get((row.name, "description")) or row.description
		if text := shorten(text):
			summaries[row.name] = text
	return summaries


def shorten(text: str | None) -> str:
	"""The words of a text without its markup, cut at the end of a word."""
	# A space before each tag: two paragraphs are two sentences, not one word.
	words = " ".join(unescape(strip_html((text or "").replace("<", " <"))).split())
	if len(words) <= SUMMARY_LENGTH:
		return words
	return words[: SUMMARY_LENGTH - 1].rsplit(" ", 1)[0].rstrip(" ,;:.") + "…"


# The reader


@request_cache
def get_card_reader() -> dict[str, set]:
	"""Jinja: what the shopper saved and what he waits for, read once for a page. Nothing for a visitor: his pages are
	kept and served to others."""
	user = frappe.session.user
	if user == "Guest":
		return {"saved": set(), "awaited": set()}
	saved = frappe.get_all("Commera Wishlist Item", filters={"user": user}, pluck="product")
	awaited = frappe.get_all(restock.SUBSCRIPTION, filters={"user": user, "notified": 0}, pluck="item")
	return {"saved": set(saved), "awaited": set(awaited)}
