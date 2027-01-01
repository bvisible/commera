# //// Neoffice — added file (no upstream equivalent). The pages of a catalogue: what is on each, and how they are drawn.
"""Every block of a page has a known height (paper.css), so the pages are counted before anything is made, the contents tell
the right page, a long catalogue is printed in parts, and the preview is the very page that will be printed."""

import io
from itertools import groupby
from urllib.parse import unquote, urlsplit

import frappe
from frappe import _

from commera.commera_b2b.reseller_catalogues import brand, choice, pdf, pictures
from commera.commera_b2b.reseller_catalogues.facts import fit_facts
from commera.commera_b2b.reseller_catalogues.refusals import Refused
from commera.discovery.merchant_feed import get_images
from commera.discovery.seo import get_store_name
from commera.sdk.format import image_url, money

TEMPLATE = "templates/reseller_catalogues/paper.html"
SHEET = (620, 876.6)
ZOOM = 1.2801  # 620 units are the 210 mm of an A4 page
MAX_PAGES = 400
MAX_BYTES = 150 * 1024 * 1024
PART_PAGES, PART_BYTES = 24, 10 * 1024 * 1024
LAYOUTS = ("grid", "list", "product")
COVERS = ("full", "picture", "sober")
# the long side of a picture, in pixels: {quality: ({layout: side}, side of a cover's, JPEG quality)}
QUALITIES = {
	"light": ({"grid": 360, "list": 160, "product": 900}, 900, 68),
	"standard": ({"grid": 620, "list": 260, "product": 1500}, 1500, 80),
	"print": ({"grid": 1100, "list": 460, "product": 2400}, 2400, 88),
}

# Heights, as paper.css draws them.
BODY = 761
HEADING_FIRST, HEADING_NEXT = 86, 90
ROWS = {"grid": (3, 210, 12), "list": (1, 87, 0)}  # how many side by side, height, gap
CONTENTS, CONTENTS_TIGHT = 9, 16
ORDER_FIRST, ORDER_NEXT = 17, 19
LINE_NAME, LINE_CODE = 52, 14  # two small lines of a name, one line of a reference


# ---------------------------------------------------------------------------------------------
# What is on each page


def get_sections(products: list) -> list[tuple[str, list]]:
	"""The products under the heading of their category, in their order."""
	labels = choice.get_labels({product["item_group"] for product in products})
	return [
		(labels.get(group) or _("Other products"), list(held))
		for group, held in groupby(products, key=lambda product: product["item_group"])
	]


def lay_out(products: list, layout: str, cover: str, order_lines: int, order_form: bool) -> list[dict]:
	"""The pages, numbered. `products`: anything that has an "item_group". `order_lines`: how many lines the form has."""
	sections = get_sections(products)
	inside, starts = [], []
	for label, held in sections:
		starts.append(place(inside, label, held, layout))
	forms = split(range(order_lines), ORDER_FIRST, ORDER_NEXT) if order_form and order_lines else []
	entries = [
		{"label": label, "many": say_count(len(held)), "at": start}
		for (label, held), start in zip(sections, starts, strict=True)
	]
	if forms:
		entries.append({"label": _("Order form"), "many": "", "at": len(inside)})
	tight = len(entries) > CONTENTS
	indexes = split(entries, CONTENTS_TIGHT, CONTENTS_TIGHT) if len(sections) > 1 else []
	before = 1 + len(indexes)
	for entry in entries:
		entry["page"] = entry.pop("at") + before + 1
	pages = [{"kind": "cover", "cover": cover, "pictures": []}]
	pages += [{"kind": "contents", "entries": part, "tight": tight} for part in indexes]
	pages += inside
	pages += [{"kind": "order", "rows": part, "first": index == 0} for index, part in enumerate(forms)]
	for number, page in enumerate(pages, start=1):
		page["number"] = number
	for entry in entries:
		pages[entry["page"] - 1].setdefault("bookmark", entry["label"])
	return pages


def place(pages: list[dict], label: str, products: list, layout: str) -> int:
	"""Put a section after the others, on the page they left when a row fits there. Returns the index of its first page."""
	if layout == "product":
		start = len(pages)
		pages += [{"kind": "product", "product": product} for product in products]
		return start
	side_by_side, height, gap = ROWS[layout]
	rows = [products[index : index + side_by_side] for index in range(0, len(products), side_by_side)]
	start = None
	while rows:
		page = pages[-1] if pages else None
		used = page["used"] if page else BODY
		heading = HEADING_NEXT if page else HEADING_FIRST
		fits = int((BODY - used - heading + gap) // (height + gap))
		if fits < 1:
			page, heading = {"kind": "products", "blocks": [], "used": 0}, HEADING_FIRST
			pages.append(page)
			fits = int((BODY - heading + gap) // (height + gap))
		taken, rows = rows[:fits], rows[fits:]
		page["blocks"].append({"label": label, "products": [product for row in taken for product in row]})
		page["used"] += heading + len(taken) * (height + gap) - gap
		start = len(pages) - 1 if start is None else start
	return start


def split(rows, first: int, following: int) -> list[list]:
	rows = list(rows)
	parts = [rows[:first]]
	parts += [rows[index : index + following] for index in range(first, len(rows), following)]
	return [part for part in parts if part]


def count_pages(products: list, options: dict, order_lines: int) -> int:
	return len(lay_out(products, options["layout"], options["cover"], order_lines, options["order_form"]))


def say_count(count: int) -> str:
	return _("1 product") if count == 1 else _("{0} products").format(count)


# ---------------------------------------------------------------------------------------------
# How they are drawn


def describe_brand(profile) -> dict:
	"""What the pages say and wear of the reseller."""
	primary, secondary = profile.primary_colour, profile.secondary_colour
	ink = pictures.get_ink(profile.logo) if profile.logo else None
	return {
		"brand_name": profile.brand_name or _("Your brand"),
		"logo": f"data:image/png;base64,{profile.logo}" if profile.logo else "",
		"logo_reads_on_brand": bool(ink and brand.get_contrast(ink, primary) >= 3),
		"colours": {
			"brand": primary,
			"on-brand": brand.get_ink_on(primary),
			"ink": brand.get_ink_on_paper(primary),
			"accent": secondary,
			"tint": mix(secondary, 0.13),
		},
	}


def name_website(profile) -> str:
	"""comptoir.example, for the corner of a page."""
	return (profile.contact_website or "").split("//")[-1].removeprefix("www.").strip("/")


def mix(colour: str, share: float) -> str:
	"""`colour` laid thin on white."""
	parts = (int(colour[index : index + 2], 16) for index in (1, 3, 5))
	return "#" + "".join(f"{round(255 - (255 - part) * share):02x}" for part in parts)


def describe(profile, title: str, products: list, options: dict, pricing=None) -> dict:
	"""What every page of one catalogue shares."""
	with_prices = options["prices"] != "none"
	shares = [profile.contact_phone or profile.contact_email, None, profile.footer_text]
	if with_prices and pricing and not pricing.with_vat:
		shares[1] = _("Prices without VAT")
	labels = [label for label, _held in get_sections(products)]
	summary = say_count(len(products))
	if 1 < len(labels) <= 3:
		summary = _("{0}: {1}", context="42 products: Table, Kitchen").format(summary, ", ".join(labels))
	return {
		**describe_brand(profile),
		"title": title,
		"corner": title,
		"summary": summary,
		"foot": " · ".join(share for share in shares if share),
		"shop_name": get_store_name(),
		"layout": options["layout"],
		"with_prices": with_prices,
		"currency": pricing.currency if pricing else "",
		"price_note": (_("VAT included") if pricing.with_vat else _("Without VAT")) if pricing else "",
		"is_the_shops": False,
	}


def get_styles(colours: dict, faces: str = "") -> str:
	with open(
		frappe.get_app_path("commera", "templates", "reseller_catalogues", "paper.css"), encoding="utf-8"
	) as handle:
		sheet = handle.read()
	variables = "".join(f"--{name}:{colour};" for name, colour in colours.items())
	return f"{faces}\n.a4{{{variables}}}\n{sheet}"


FONTS = (
	("Paper Title", "commera", ("public", "fonts", "Forum", "Forum-Regular.woff2"), "400"),
	("Paper Sans", "frappe", ("public", "css", "fonts", "inter", "InterVariable.woff2"), "100 900"),
)


def get_font_faces(inline: bool) -> str:
	"""`inline`: inside the page, for the print engine; else at their addresses, for a page of the shop."""
	faces = []
	for family, app, path, weight in FONTS:
		if inline:
			source = pictures.to_data(read_font(app, path), "font/woff2")
		else:
			source = f"/assets/{app}/" + "/".join(path[1:])
		faces.append(
			f'@font-face{{font-family:"{family}";src:url("{source}") format("woff2");font-weight:{weight};font-display:swap}}'
		)
	return "".join(faces)


def read_font(app: str, path: tuple) -> bytes:
	with open(frappe.get_app_path(app, *path), "rb") as handle:
		return handle.read()


def draw(book: dict, pages: list[dict]) -> str:
	return frappe.render_template(
		TEMPLATE, {"book": frappe._dict(book), "pages": [frappe._dict(page) for page in pages]}
	)


def to_document(book: dict, drawn: str) -> str:
	"""A whole page of HTML for the print engine, one A4 sheet a page."""
	sheet = f"@page{{size:A4;margin:0}}html,body{{margin:0;background:#fff}}body{{zoom:{ZOOM}}}.a4{{break-after:page}}.a4:last-child{{break-after:auto}}"
	styles = get_styles(book["colours"], get_font_faces(inline=True))
	language = frappe.local.lang or "en"
	return f'<!DOCTYPE html><html lang="{language}"><head><meta charset="utf-8"><style>{styles}{sheet}</style></head><body>{drawn}</body></html>'


# ---------------------------------------------------------------------------------------------
# From products to pages


def dress(product: dict, book: dict, picture: str) -> frappe._dict:
	"""A product of lines.py, worded for the paper."""
	price = product.get("price")
	return frappe._dict(
		title=product["title"],
		reference=product["reference"],
		text=product["text"],
		picture=picture,
		price_text=money(float(price), book["currency"]) if price is not None else "",
		price_varies=product.get("price_varies"),
		facts=product.get("facts") or [],
	)


def name_line(title: str, option: str) -> str:
	"""The product, then what tells this item from the next one: a long title is cut, the option never, nor said twice."""
	first = option.partition(", ")[0]
	if first and title.casefold().endswith(first.casefold()):
		title = title[: -len(first)].rstrip(" -\u2013\u2014,/(") or title
	room = max(LINE_NAME - len(option), 12)
	if len(title) > room:
		title = title[: room - 1].rstrip(" -,") + "…"
	return f"{title}, {option}" if option else title


def get_order_lines(products: list[dict], currency: str) -> list[frappe._dict]:
	"""One line an item that can be ordered."""
	lines = []
	for product in products:
		option = [product["option"][1]] if product["option"] and len(product["items"]) > 1 else []
		for item in product["items"]:
			amount = item.get("selling")
			lines.append(
				frappe._dict(
					code=item["code"],
					name=name_line(
						product["title"], ", ".join([*option, *([item["size"]] if item["size"] else [])])
					),
					amount=f"{amount:.2f}" if amount is not None else "",
				)
			)
	return lines


def fill(page: dict, book: dict, lines: list, embed) -> dict:
	"""The page with its products worded and their pictures: `embed(address)` says how a picture is put on it."""

	def ready(product):
		return dress(product, book, embed(product["images"][0]) if product["images"] else "")

	if page["kind"] == "products":
		blocks = [
			frappe._dict(label=block["label"], products=[ready(product) for product in block["products"]])
			for block in page["blocks"]
		]
		return {**page, "blocks": blocks}
	if page["kind"] == "product":
		return {**page, "product": ready({**page["product"], "facts": fit_facts(page["product"])})}
	if page["kind"] == "order":
		long_codes = any(len(line.code) > LINE_CODE for line in lines)  # one width for the whole form
		return {
			**page,
			"lines": [lines[row] for row in page["rows"] if row < len(lines)],
			"long_codes": long_codes,
		}
	return page


def pick_cover_pictures(products: list, how_many: int = 3) -> list[str]:
	"""One picture a category, then the next ones."""
	first, others = [], []
	for _label, held in get_sections(products):
		shown = [product["images"][0] for product in held[:12] if product.get("images")]
		first += shown[:1]
		others += shown[1:]
	return [*first, *others][:how_many]


def make(profile, title: str, products: list[dict], options: dict, pricing, progress=None) -> dict:
	"""{content, pages, face}: the PDF, how many pages it has, and its cover as a small JPEG."""
	if not pdf.is_available():
		raise Refused("no_engine")
	book = describe(profile, title, products, options, pricing)
	lines = get_order_lines(products, book["currency"])
	pages = lay_out(products, options["layout"], options["cover"], len(lines), options["order_form"])
	if len(pages) > MAX_PAGES:
		raise Refused("too_many_pages", MAX_PAGES)
	sides, cover_side, quality = QUALITIES[options["pictures"]]
	pages[0]["pictures"] = [
		embedded
		for address in pick_cover_pictures(products)
		if (embedded := pictures.embed(address, cover_side, quality))
	]
	face = pdf.take_picture(to_document(book, draw(book, pages[:1])), SHEET[0] * ZOOM, SHEET[1] * ZOOM)

	side = sides[options["layout"]]
	parts, waiting, weight, total = [], [], 0, 0
	for index, page in enumerate(pages, start=1):
		drawn = draw(book, [fill(page, book, lines, lambda address: pictures.embed(address, side, quality))])
		waiting.append(drawn)
		weight += len(drawn)
		if weight > PART_BYTES or len(waiting) == PART_PAGES or index == len(pages):
			parts.append(pdf.render(to_document(book, "".join(waiting))))
			total += len(parts[-1])
			if total > MAX_BYTES:
				raise Refused("too_heavy")
			waiting, weight = [], 0
			if progress:
				progress(index, len(pages))
	content = bind(
		parts,
		title,
		profile.brand_name,
		[(page["bookmark"], page["number"]) for page in pages if page.get("bookmark")],
	)
	return {"content": content, "pages": len(pages), "face": face}


def bind(parts: list[bytes], title: str, author: str | None, bookmarks: list[tuple[str, int]]) -> bytes:
	"""The parts as one file, with its bookmarks."""
	from pypdf import PdfReader, PdfWriter

	writer = PdfWriter()
	for part in parts:
		writer.append(PdfReader(io.BytesIO(part)), import_outline=False)
	for label, number in bookmarks:
		if number <= len(writer.pages):
			writer.add_outline_item(title=label, page_number=number - 1)
	writer.add_metadata({"/Title": title, "/Author": author or ""})
	if len(parts) > 1 and hasattr(writer, "compress_identical_objects"):
		writer.compress_identical_objects()  # each part brings the same fonts
	out = io.BytesIO()
	writer.write(out)
	return out.getvalue()


# ---------------------------------------------------------------------------------------------
# The preview


def preview(
	profile, title: str, rows: list, sample: list[dict], options: dict, order_lines: int, pricing
) -> dict:
	"""{styles, pages: {cover, products, contents, order}, covers, count}: the pages a browser shows small, drawn from the first
	products (`sample`) of the choice (`rows`)."""
	book = describe(profile, title, rows, options, pricing)
	known = {product["name"]: product for product in sample}
	pages = lay_out(rows, options["layout"], options["cover"], order_lines, options["order_form"])
	lines = get_order_lines(sample, book["currency"])
	found = {}
	for page in pages:
		found.setdefault("products" if page["kind"] == "product" else page["kind"], page)
	names = [held[0]["name"] for _label, held in get_sections(rows)[:3]]
	images = get_images(names) if names else {}
	shown = [images[name][0] for name in names if images.get(name)]
	shown += [
		product["images"][0] for product in sample if product["images"] and product["images"][0] not in shown
	]
	shown = [small for address in shown if (small := at_width(address, 480))][:3]
	drawn = {}
	if page := found.get("products"):
		drawn["products"] = draw(
			book, [fill(keep_known(page, known), book, lines, lambda address: at_width(address, 320))]
		)
	if page := found.get("contents"):
		drawn["contents"] = draw(book, [page])
	if page := found.get("order"):
		drawn["order"] = draw(book, [fill(page, book, lines, str)])
	return {
		"styles": get_styles(book["colours"]),
		"covers": {
			kind: draw(book, [{"kind": "cover", "cover": kind, "pictures": shown}]) for kind in COVERS
		},
		"pages": drawn,
		"count": len(pages),
	}


def keep_known(page: dict, known: dict) -> dict:
	if page["kind"] == "product":
		return {**page, "product": known.get(page["product"]["name"]) or next(iter(known.values()))}
	blocks = [
		{**block, "products": [known[row["name"]] for row in block["products"] if row["name"] in known]}
		for block in page["blocks"]
	]
	return {**page, "blocks": [block for block in blocks if block["products"]]}


def at_width(address: str, width: int) -> str:
	"""The shop's own small copy of a picture, for a page of the shop."""
	if not pictures.get_path(address):
		return ""  # the file made could not print it either
	path = unquote(urlsplit(address).path)
	return image_url(path, width) if path.startswith(pictures.FILES) else path
