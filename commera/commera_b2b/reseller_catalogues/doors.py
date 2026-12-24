# //// Neoffice — added file (no upstream equivalent). The addresses that give a catalogue, a feed or a sheet.
"""A page renderer, as the partner API's: the answer is a file, or a page that is the reseller's and not the shop's. A secret
that never was, one that ended and one that was closed answer alike."""

import base64
import hashlib
import re
from urllib.parse import quote

import frappe
from frappe import _
from frappe.website.page_renderers.base_renderer import BaseRenderer
from werkzeug.wrappers import Response

from commera import closure
from commera.commera_b2b.partner_api import counter
from commera.commera_b2b.partner_api.catalogue import in_shop
from commera.commera_b2b.reseller_catalogues import (
	access,
	book,
	feeds,
	making,
	profile,
	refusals,
	share,
	sheet,
	store,
	words,
)
from commera.neo_storefront_access import get_closure

SECRET = "[A-Za-z0-9_-]{20,64}"
PATTERNS = (
	("shared", re.compile(rf"{share.ADDRESS}/(?P<secret>{SECRET})(?:/(?P<part>file|cover))?")),
	("feed", re.compile(rf"{feeds.ADDRESS}/(?P<secret>{SECRET})/products\.(?P<extension>csv|xml|json)")),
	("shops_sheet", re.compile(r"product-sheet/(?P<handle>[^/]{1,280})\.pdf")),
	("resellers_sheet", re.compile(r"account/product-sheet/(?P<handle>[^/]{1,280})\.pdf")),
	("own_file", re.compile(r"account/catalogues/(?P<name>[a-z0-9]{6,20})/(?P<part>file|cover)")),
)
KINDS = {
	"pdf": "application/pdf",
	"xlsx": "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet",
	"csv": "text/csv; charset=utf-8",
	"xml": "application/xml; charset=utf-8",
	"json": "application/json; charset=utf-8",
}
SHARES_A_MINUTE, FEEDS_A_MINUTE, SHEETS_A_MINUTE = 60, 120, 20
MISSES, MISSES_SECONDS = 30, 600


def is_too_many(name: str, limit: int, seconds: int = 60) -> bool:
	return counter.hit(name, counter.peer_ip(), seconds)[0] > limit


def refuse_calls(seconds: int = 60) -> Response:
	response = Response("Too many requests", status=429, content_type="text/plain")
	response.headers["Retry-After"] = str(seconds)
	return response


def give(
	content: bytes, extension: str, name: str, opens: bool = False, cache: str = "private, max-age=0"
) -> Response:
	response = Response(content, content_type=KINDS[extension])
	way = "inline" if opens and extension == "pdf" else "attachment"
	response.headers["Content-Disposition"] = f"{way}; filename*=UTF-8''{quote(name)}"
	return seal(response, cache)


def seal(response: Response, cache: str) -> Response:
	response.headers["Cache-Control"] = cache
	response.headers["X-Robots-Tag"] = "noindex, nofollow"
	response.headers["X-Content-Type-Options"] = "nosniff"
	response.headers["Referrer-Policy"] = "no-referrer"
	return response


class CatalogueDoors(BaseRenderer):
	def can_render(self):
		for kind, pattern in PATTERNS:
			if found := pattern.fullmatch(self.path):
				self.kind, self.asked = kind, found.groupdict()
				return True
		return False

	def render(self):
		try:
			return getattr(self, f"give_{self.kind}")(**self.asked)
		except (frappe.DoesNotExistError, frappe.PermissionError):
			return self.say(404, _("There is nothing here"), "")
		except refusals.Refused as refusal:
			return self.say(409, refusals.say(refusal.code, refusal.number, refusal.field), "")

	# -----------------------------------------------------------------------------------------
	# The link of a catalogue

	def give_shared(self, secret, part):
		if is_too_many("catalogue-reads", SHARES_A_MINUTE):
			return refuse_calls()
		row = share.find(secret)
		if not row:
			return self.miss() or self.draw_page({"title": None}, 404)
		if part == "cover":
			return self.give_cover(row)
		if part == "file":
			found = making.get_file(row)
			if not found:
				return self.draw_page({"title": None}, 404)
			share.record_opening(row)
			content, name = found
			return give(content, making.EXTENSIONS[row.format], name, opens=not frappe.form_dict.get("save"))
		share.record_opening(row)
		with in_shop(row.shop):
			return self.draw_page(self.describe_share(row, secret))

	def describe_share(self, row, secret) -> dict:
		kept = profile.read(row.customer)
		about = [book.say_count(row.products)]
		if row.pages:
			about.append(words.say_pages(row.pages))
		return {
			**book.describe_brand(kept),
			# a table is made without a brand: whoever receives it reads who sent it
			"brand_name": kept.brand_name
			or frappe.get_cached_value("Customer", row.customer, "customer_name"),
			"title": row.title,
			"about": f"{', '.join(about)} · {making.name_kind(row.format)}, {making.say_size(row.file_size)}",
			"kind": making.name_kind(row.format),
			"address": f"/{share.ADDRESS}/{secret}",
			"has_cover": bool(row.face),
			"opens": row.format == making.PDF,
			"email": kept.contact_email,
			"phone": kept.contact_phone,
			"until": words.say_day(row.share_until),
		}

	def draw_page(self, page: dict, status: int = 200) -> Response:
		page.setdefault(
			"colours", {"brand": "#171717", "on-brand": "#ffffff", "ink": "#171717", "tint": "#f4f4f4"}
		)
		html = frappe.render_template(
			"templates/reseller_catalogues/shared.html",
			{**page, "faces": book.get_font_faces(inline=False), "language": frappe.local.lang},
		)
		response = Response(html, status=status, content_type="text/html; charset=utf-8")
		response.headers["Content-Security-Policy"] = (
			"default-src 'none'; img-src 'self' data:; style-src 'unsafe-inline'; font-src 'self'; base-uri 'none'; "
			"form-action 'none'; frame-ancestors 'none'"
		)
		return seal(response, "private, no-store")

	def say(self, status: int, title: str, text: str) -> Response:
		return seal(Response(title, status=status, content_type="text/plain; charset=utf-8"), "no-store")

	def give_cover(self, row) -> Response:
		if not row.face:
			raise frappe.DoesNotExistError
		return seal(Response(base64.b64decode(row.face), content_type="image/jpeg"), "private, max-age=3600")

	def miss(self) -> Response | None:
		"""Whoever tries secrets is slowed; whoever has an old link reads why it is dead."""
		if is_too_many("catalogue-misses", MISSES, MISSES_SECONDS):
			return refuse_calls(MISSES_SECONDS)
		return None

	# -----------------------------------------------------------------------------------------
	# A feed

	def give_feed(self, secret, extension):
		if is_too_many("feed-reads", FEEDS_A_MINUTE):
			return refuse_calls()
		row = feeds.find_by_secret(secret)
		if not row or feeds.EXTENSIONS[row.format] != extension:
			return self.miss() or self.say(404, "Not found", "")
		if closure.find():
			response = Response("The shop is closed for now", status=503, content_type="text/plain")
			response.headers["Retry-After"] = str(closure.get_words()["retry_after"])
			return seal(response, "no-store")
		feeds.record_reading(row)
		content = store.read("feed", row.name, extension)
		if content is None:  # its first making is not done
			response = Response("Not ready yet", status=503, content_type="text/plain")
			response.headers["Retry-After"] = "120"
			return seal(response, "no-store")
		response = Response(content, content_type=KINDS[extension])
		response.set_etag(hashlib.sha256(content).hexdigest()[:32])
		response.make_conditional(frappe.request)
		return seal(response, "private, no-cache")

	# -----------------------------------------------------------------------------------------
	# A product's sheet

	def give_shops_sheet(self, handle):
		if (
			get_closure() or not sheet.is_offered()
		):  # a shop closed to this visitor shows no product here either
			raise frappe.DoesNotExistError
		return self.give_sheet(handle, sheet.make_shops)

	def give_resellers_sheet(self, handle):
		customer = access.require_open()
		return self.give_sheet(handle, lambda page: sheet.make_resellers(page, customer))

	def give_sheet(self, handle, make):
		if is_too_many("sheets", SHEETS_A_MINUTE):
			return refuse_calls()
		page = sheet.find(handle)
		if not page:
			raise frappe.DoesNotExistError
		try:
			content, title = make(page)
		except refusals.Refused as refusal:
			if refusal.code == "too_fast":
				return refuse_calls()
			raise
		return give(content, "pdf", making.name_file(title, "pdf"), opens=True)

	# -----------------------------------------------------------------------------------------
	# A reseller's own files

	def give_own_file(self, name, part):
		row = making.find(access.require_open(), name)
		if part == "cover":
			return self.give_cover(row)
		found = making.get_file(row)
		if not found:
			raise frappe.DoesNotExistError
		return give(found[0], making.EXTENSIONS[row.format], found[1], opens=not frappe.form_dict.get("save"))
