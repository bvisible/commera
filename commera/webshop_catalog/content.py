# //// Neoffice — added file (no upstream equivalent)
"""What a product page says that Commera had no place for: descriptions, specifications, videos, tabs, offers.

A part that holds nothing answers nothing, so the page keeps its own.
"""

from commera.webshop_catalog import shop_sheet

# Where a video or its picture may come from: the web or a public file. Anything else is never linked.
PUBLIC_ADDRESSES = ("https://", "http://", "/files/")


def as_public_address(value) -> str | None:
	value = (value or "").strip()
	return value if value.lower().startswith(PUBLIC_ADDRESSES) else None


def get_long_description(item_code: str) -> str | None:
	"""The product's long page text when it holds one, else None (the page keeps its own)."""
	return shop_sheet.get_long_texts([item_code]).get(item_code)


def get_image_alts(page) -> list[str]:
	"""The alt text of each picture of a page, in the pictures' order; empty when none holds a text."""
	alts = [(row.get("image_alt") or "") for row in page.images]
	return alts if any(alts) else []


def get_product_content(item_code: str) -> dict:
	"""The parts of the product that hold something; an empty dict when none does."""
	sheet = shop_sheet.read_products(
		[item_code],
		[shop_sheet.SHORT_TEXT, shop_sheet.OTHER_VIDEO],
		[shop_sheet.SPECIFICATIONS, shop_sheet.VIDEOS, shop_sheet.TABS, shop_sheet.OFFERS],
	)[item_code]
	parts = {
		"short_description": sheet[shop_sheet.SHORT_TEXT],
		"specifications": [
			{"label": row.label, "value": row.description}
			for row in sheet[shop_sheet.SPECIFICATIONS]
			if row.label
		],
		"videos": get_shown_videos(sheet),
		"tabs": [{"title": row.label, "content": row.content} for row in sheet[shop_sheet.TABS] if row.label],
		"offers": [
			{"title": row.offer_title, "subtitle": row.offer_subtitle, "content": row.offer_details}
			for row in sheet[shop_sheet.OFFERS]
			if row.offer_title or row.offer_subtitle
		],
	}
	return {part: said for part, said in parts.items() if said}


def get_videos(sheet) -> list[dict]:
	"""The videos of a sheet, the one the former shop kept in a field of its own last: {title, url, poster}."""
	videos = [
		{
			"title": row.title,
			"url": (row.file if row.source == "Hosted file" else row.url) or row.url or row.file,
			"poster": row.poster,
		}
		for row in sheet[shop_sheet.VIDEOS]
	]
	if alone := sheet.get(shop_sheet.OTHER_VIDEO):
		videos.append({"title": None, "url": alone, "poster": None})
	return videos


def get_shown_videos(sheet) -> list[dict]:
	"""Those the page can play: an address that is neither the web's nor a public file's is never linked."""
	return [
		{
			"title": video["title"],
			"url": url,
			"poster": as_public_address(video["poster"]),
			"is_file": url.lower().startswith("/files/"),
		}
		for video in get_videos(sheet)
		if (url := as_public_address(video["url"]))
	]
