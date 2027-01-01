# //// Neoffice — added file (no upstream equivalent). What a page of one product lists under its text.
"""What the page of the product lists, then what identifies it, and no more than the paper holds under a text of that
length (paper.css)."""

import math

from frappe import _
from frappe.utils import cstr

from commera.discovery.merchant_feed import plain_text
from commera.webshop_catalog.content import get_product_content

MAX_FACTS, MAX_FACT = 10, 120
# What stands above and below the facts, in the units of paper.css.
ROOM, FACT, TEXT_LINE, SCAN = 761 - 226 - 78 - 22 - 72, 38, 21.75, 90
LETTERS_A_LINE = 82


def get_facts(product: dict) -> list[tuple[str, str]]:
	facts = [
		(cstr(row["label"]), plain_text(row["value"]))
		for row in get_product_content(product["style"]).get("specifications") or []
	]
	items = product["items"]
	sizes = [item["size"] for item in items if item["size"]]
	facts += [
		(_("Brand"), product["brand"]),
		product["option"] or ("", ""),
		(_("Size") if len(sizes) == 1 else _("Sizes"), ", ".join(map(str, sizes))),
		(_("Barcode"), items[0]["barcode"] if len(items) == 1 else ""),
	]
	kept, seen = [], set()
	for label, value in facts:
		value = cstr(value).strip()
		if label and value and label.casefold() not in seen:
			seen.add(label.casefold())
			kept.append((label, value[:MAX_FACT]))
	return kept[:MAX_FACTS]


def fit_facts(product: dict, scanned: bool = False) -> list[tuple[str, str]]:
	"""As many as the page holds; `scanned`: with the code of the shop's sheet under them."""
	text = min(6, math.ceil(len(product["text"]) / LETTERS_A_LINE)) * TEXT_LINE
	left = ROOM - text - (SCAN if scanned else 0)
	return get_facts(product)[: max(0, int(left // FACT))]
