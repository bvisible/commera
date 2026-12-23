# //// Neoffice — added file (no upstream equivalent). The gift card as a picture, for an e-mail.
"""No mail reader shows an SVG: the drawing of card_art.py is laid out by WeasyPrint, which Frappe brings, and its
page is read back as a PNG by PDFium."""

import base64
import io

import frappe

# The words of the page take the shop's font; a picture takes Frappe's own Inter, which is on every bench.
FACES = {500: "Inter-Medium.woff2", 600: "Inter-SemiBold.woff2"}
SCALE = 2
LOGO_PAGE = "720px 2880px"


def rasterize(svg: str | bytes, width: int | None = None, height: int | None = None, css: str = "") -> bytes:
	"""A drawing as a PNG with a transparent ground: a card at SCALE pixels per unit, a logo at one."""
	import pypdfium2
	from weasyprint import HTML

	source = base64.b64encode(svg if isinstance(svg, bytes) else svg.encode()).decode()
	if width and height:
		body, page = svg, f"{width}px {height}px"
	else:
		# A logo: as wide as the page, which is tall enough for a narrow one. Who asks cuts it to its size.
		body, page = (
			f'<img src="data:image/svg+xml;base64,{source}" style="display:block;width:720px">',
			LOGO_PAGE,
		)
	html = f"<style>@page{{size:{page};margin:0}}body{{margin:0}}svg{{display:block}}{css}</style>{body}"
	document = pypdfium2.PdfDocument(HTML(string=html, url_fetcher=get_fetcher()).write_pdf())
	try:
		# 96 units to the inch in a page, 72 in a PDF.
		scale = SCALE if width and height else 1
		image = document[0].render(scale=scale * 96 / 72, fill_color=(0, 0, 0, 0)).to_pil()
	finally:
		document.close()
	out = io.BytesIO()
	image.save(out, "PNG", optimize=True)
	return out.getvalue()


def get_fetcher():
	"""A logo is a file a merchant uploaded: what it names outside itself is not fetched."""
	from weasyprint.urls import URLFetcher

	class OwnFilesOnly(URLFetcher):
		def fetch(self, url, headers=None):
			if url.startswith(("data:", f"file://{get_font_folder()}/")) and ".." not in url[:200]:
				return super().fetch(url, headers)
			raise ValueError("Only what the drawing holds is loaded")

	return OwnFilesOnly()


def get_font_folder() -> str:
	return frappe.get_app_path("frappe", "public", "css", "fonts", "inter")


def get_card_png(amount: float, *, currency: str | None = None, stamp: str | None = None) -> bytes:
	from commera.commera_loyalty.card_art import HEIGHT, WIDTH
	from commera.commera_loyalty.card_look import draw_gift_card

	faces = "".join(
		f'@font-face{{font-family:"Card";font-weight:{weight};src:url("file://{get_font_folder()}/{name}")}}'
		for weight, name in FACES.items()
	)
	svg = draw_gift_card(amount, currency=currency, stamp=stamp, font="Card")
	return rasterize(svg, WIDTH, HEIGHT, css=faces)
