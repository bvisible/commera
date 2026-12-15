# //// Neoffice — added file (no upstream equivalent)
"""What a product page says that Commera had no place for: descriptions, specifications, videos, tabs, offers.

A part that holds nothing answers nothing, so the page keeps its own.
"""

import frappe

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
	"""The item's long page text when it holds one, else None (the page keeps its own)."""
	if not has_item_field(LONG_DESCRIPTION_FIELD):
		return None
	return frappe.db.get_value("Item", item_code, LONG_DESCRIPTION_FIELD) or None


def get_image_alts(page) -> list[str]:
	"""The alt text of each picture of a page, in the pictures' order; empty when none holds a text."""
	alts = [(row.get("image_alt") or "") for row in page.images]
	return alts if any(alts) else []


def get_product_content(item_code: str) -> dict:
	"""The parts of the template item that hold something; an empty dict when none does."""
	item = frappe.get_cached_doc("Item", item_code)
	content = {}
	if item.get(SHORT_DESCRIPTION_FIELD):
		content["short_description"] = item.get(SHORT_DESCRIPTION_FIELD)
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
	"""The item's videos, tabs and offers."""
	blocks = {part: [] for part in BLOCK_PARTS.values()}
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
