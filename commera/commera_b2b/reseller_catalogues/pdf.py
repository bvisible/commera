# //// Neoffice — added file (no upstream equivalent). Pages to a PDF, through the Chromium of Frappe's PDF generator.
"""Pages to a PDF, through the Chromium that Frappe keeps for its own. One level below `frappe.utils.pdf_generator.Browser`: these
pages are whole sheets, with no letterhead to merge. Every page and every connection opened here is closed, whatever happens."""

import base64
import os
from contextlib import contextmanager, suppress

import frappe

PRINT = {
	"printBackground": True,
	"preferCSSPageSize": True,
	"displayHeaderFooter": False,
	"marginTop": 0,
	"marginBottom": 0,
	"marginLeft": 0,
	"marginRight": 0,
	"transferMode": "ReturnAsStream",
}
FACE_WIDTH = 440


def is_available() -> bool:
	"""Whether this server has the engine. One that has none would download it in the middle of a request."""
	return bool(frappe.conf.get("chromium_remote_debugging_port")) or os.path.isdir(
		os.path.join(frappe.utils.get_bench_path(), "chromium")
	)


def get_engine_address(generator, again: bool = False) -> str:
	# our Frappe 15 watches over the one Chromium its workers share; Frappe 16 starts one in each process
	if hasattr(generator, "ensure_devtools_url"):
		return generator.ensure_devtools_url(force=again)
	if again or not generator._devtools_url:
		generator._set_devtools_url()
	return generator._devtools_url


@contextmanager
def open_page():
	from frappe.utils.pdf_generator.cdp_connection import CDPSocketClient
	from frappe.utils.pdf_generator.chrome_pdf_generator import ChromePDFGenerator
	from frappe.utils.pdf_generator.page import Page

	generator = ChromePDFGenerator()
	browser = frappe.generate_hash(length=10)
	generator.add_browser(browser)
	session = page = None
	try:
		session = CDPSocketClient(get_engine_address(generator))
		try:
			session.connect()
		except OSError:  # restarted since its address was read
			session = CDPSocketClient(get_engine_address(generator, again=True))
			session.connect()
		context, error = session.send("Target.createBrowserContext", {"disposeOnDetach": True})
		if error:
			raise RuntimeError(f"no browser context: {error}")
		page = Page(session, context["browserContextId"], "body")
		yield page
	finally:
		if page:
			with suppress(Exception):
				page.close()
		if session:
			with suppress(Exception):
				session.disconnect()
		generator.remove_browser(browser)


def load(page, html: str) -> None:
	page.set_content(html)
	page.wait_for_set_content()
	# the fonts are inside the page: laid out only once they are read
	page.evaluate("document.fonts.ready.then(() => true)", await_promise=True)


def render(html: str) -> bytes:
	with open_page() as page:
		load(page, html)
		result, error = page.send("Page.printToPDF", dict(PRINT))
		if error or "stream" not in result:
			raise RuntimeError(f"the PDF was not printed: {error or 'no stream'}")
		return page.get_pdf_from_stream(result["stream"], raw=True)


def take_picture(html: str, width: float, height: float) -> bytes:
	"""The top of the page as a small JPEG: the cover on the list, on the page of a link and in its e-mail."""
	with open_page() as page:
		page.set_media_emulation("screen")
		load(page, html)
		clip = {"x": 0, "y": 0, "width": width, "height": height, "scale": FACE_WIDTH / width}
		result, error = page.send(
			"Page.captureScreenshot",
			{"format": "jpeg", "quality": 82, "clip": clip, "captureBeyondViewport": True},
		)
		if error:
			raise RuntimeError(f"the cover was not taken: {error}")
		return base64.b64decode(result["data"])
