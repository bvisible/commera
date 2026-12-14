# //// Neoffice — added file (no upstream equivalent)
"""What a product page says that Commera had no place for: descriptions, specifications, videos, tabs, offers.

Each part has its own key and answers nothing when off, so a page stays what it was.
"""

import frappe

from commera.webshop_catalog.keys import is_on

BLOCK_PARTS = {"Video": "videos", "Tab": "tabs", "Offer": "offers"}
BLOCKS_FIELD = "custom_product_blocks"
SHORT_DESCRIPTION_FIELD = "custom_short_description"
LONG_DESCRIPTION_FIELD = "custom_long_description"
# Where a video or its picture may come from: the web or a public file. Anything else is never linked.
PUBLIC_ADDRESSES = ("https://", "http://", "/files/")


def as_public_address(value) -> str | None:
	value = (value or "").strip()
	return value if value.lower().startswith(PUBLIC_ADDRESSES) else None


def get_long_description(item_code: str) -> str | None:
	"""The item's long page text when the part is on and it holds one, else None (the page keeps its own)."""
	if not is_on("descriptions") or not has_item_field(LONG_DESCRIPTION_FIELD):
		return None
	return frappe.db.get_value("Item", item_code, LONG_DESCRIPTION_FIELD) or None


def get_image_alts(page) -> list[str]:
	"""The alt text of each picture of a page, in the pictures' order; empty when none holds a text."""
	if not is_on("image_alt"):
		return []
	alts = [(row.get("image_alt") or "") for row in page.images]
	return alts if any(alts) else []


def get_product_content(item_code: str) -> dict:
	"""The parts that are on, for the template item; an empty dict when none is on or none holds anything."""
	if not any(is_on(name) for name in ("descriptions", "specifications", *BLOCK_PARTS.values())):
		return {}
	item = frappe.get_cached_doc("Item", item_code)
	content = {}
	if is_on("descriptions") and item.get(SHORT_DESCRIPTION_FIELD):
		content["short_description"] = item.get(SHORT_DESCRIPTION_FIELD)
	if is_on("specifications"):
		rows = [
			{"label": row.label, "value": row.description}
			for row in item.get("website_specifications") or []
			if row.label
		]
		if rows:
			content["specifications"] = rows
	for part, rows in get_blocks(item).items():
		if rows:
			content[part] = rows
	return content


def get_blocks(item) -> dict[str, list[dict]]:
	"""The item's videos, tabs and offers, only for the parts that are on."""
	blocks = {part: [] for part in BLOCK_PARTS.values() if is_on(part)}
	for row in item.get(BLOCKS_FIELD) or []:
		part = BLOCK_PARTS.get(row.block_type)
		if part not in blocks:
			continue
		if part == "videos":
			web, file = as_public_address(row.url), as_public_address(row.file)
			if web or file:
				blocks[part].append(
					{
						"title": row.title,
						"url": web or file,
						"poster": as_public_address(row.poster),
						"is_file": not web,
					}
				)
		elif part == "tabs":
			blocks[part].append({"title": row.title, "content": row.content})
		else:
			blocks[part].append({"title": row.title, "subtitle": row.subtitle, "content": row.content})
	return blocks


def has_item_field(fieldname: str) -> bool:
	return bool(frappe.get_meta("Item").has_field(fieldname))
