# //// Neoffice — added file (no upstream equivalent): what the old shop lists answers 200.
"""The old shop's sitemaps and /llms.txt list addresses Commera redirects (a category, a brand) or answers 404.
Each is listed where it leads, or not at all. Delete with the old shop."""

import re
from html import unescape
from urllib.parse import unquote, urlsplit
from xml.sax.saxutils import escape

import frappe
from frappe.query_builder import DocType

from commera import old_addresses, shop  # //// Neoffice
from commera.localization.resolver import strip_language_prefix
from commera.storefront_access import is_storefront_hidden, is_storefront_path
from commera.webshop_catalog import takeover

SITEMAP_KINDS = ("pages", "products", "categories", "brands")
PRODUCT_PREFIX = old_addresses.PRODUCT_PREFIX
CARD_PATH = "llms.txt"
CARD_TYPES = ("text/markdown", "text/plain")
CARD_LINK = re.compile(r"\]\((https?://[^)\s]+)\)")
MAX_HOPS = 3


def get_site_language_codes() -> set[str]:
	"""The languages the website profile answers under a prefix. The theme serves /de/x as /x, so Commera does not
	know them."""
	try:
		from neoffice_theme import localized
	except ImportError:
		return set()
	return set(localized.site_languages())


class ListedAddresses:
	"""What this site answers at an address, read once for a whole list: the addresses recorded as moved, and
	the product addresses that have a live page."""

	def __init__(self):
		self.moved = dict(
			frappe.get_all(
				old_addresses.DOCTYPE, fields=["source", "target"], as_list=True, limit_page_length=0
			)
		)
		self.pages = set(
			frappe.get_all(
				"Style Attribute Variant",
				# //// Neoffice — several shops: a page this shop does not sell answers 404 there.
				filters=shop.leave_out_unsold({"is_published": 1, "route": ["is", "set"]}),
				pluck="route",
				limit_page_length=0,
			)
		)
		if takeover.is_awaited():
			# The webshop still answers at /products/x (old_shop_pages.py): only what it moved itself has moved.
			routes = frappe.get_all(
				"Website Item",
				filters={"published": 1, "route": ["like", f"{PRODUCT_PREFIX}%"]},
				pluck="route",
				limit_page_length=0,
			)
			self.pages |= {route.removeprefix(PRODUCT_PREFIX) for route in routes}
			served = {f"/{route}" for route in routes}
			self.moved = {source: target for source, target in self.moved.items() if target in served}
		self.site_languages = get_site_language_codes()
		self.hosts = {urlsplit(frappe.utils.get_url()).netloc}
		if request := getattr(frappe.local, "request", None):
			self.hosts.add(request.host)

	def resolve(self, address: str, hops: int = 0) -> str | None:
		"""Where `address` is to be listed: itself, the address it moved to, or None when nothing answers there."""
		parts = urlsplit(address)
		if parts.netloc and parts.netloc not in self.hosts:
			return address
		path = old_addresses.normalize(unquote(parts.path))
		prefix, rest = "", path
		if not (target := old_addresses.find(path, parts.query, self.moved.get)):
			prefix, rest = self.split_prefix(path)
			target = prefix and old_addresses.find(rest, parts.query, self.moved.get)
		if target and hops < MAX_HOPS:
			if "://" in target:
				return target
			origin = f"{parts.scheme}://{parts.netloc}" if parts.netloc else ""
			return self.resolve(f"{origin}{prefix}{target}", hops + 1)
		route = old_addresses.normalize(rest)
		# Commera owns every address under /products: one that no live page has answers 404.
		if route.startswith(PRODUCT_PREFIX) and route.removeprefix(PRODUCT_PREFIX) not in self.pages:
			return None
		return address

	def split_prefix(self, path: str) -> tuple[str, str]:
		"""The language prefix of a normalized path, as `/de`, and the rest: a language of the shop or of the site."""
		first = path.split("/")[0]
		language, rest = strip_language_prefix(path)
		if not language and first not in self.site_languages:
			return "", path
		return f"/{first}", old_addresses.normalize(rest if language else path.removeprefix(first))

	def resolve_xml(self, written: str) -> str | None:
		"""`resolve` for an address as a sitemap writes it, with `&` written `&amp;`."""
		address = unescape(written)
		listed = self.resolve(address)
		if listed is None:
			return None
		return written if listed == address else escape(listed)


def get_website_items_without_article() -> set[str]:
	"""Published Website Items whose Item is gone: they have a page nowhere."""
	if not frappe.db.table_exists("Website Item"):
		return set()
	website_item, item = DocType("Website Item"), DocType("Item")
	return set(
		frappe.qb.from_(website_item)
		.left_join(item)
		.on(item.name == website_item.item_code)
		.select(website_item.name)
		.where(website_item.published == 1)
		.where(item.name.isnull())
		.run(pluck=True)
	)


def keep_listed(links: list[dict]) -> list[dict]:
	"""The links of a sitemap with each address where it leads, and without the ones nothing answers."""
	listed = ListedAddresses()
	without_article = get_website_items_without_article()
	kept, seen = [], set()
	for link in links:
		if link.get("name") in without_article:
			continue
		loc = listed.resolve_xml(link["loc"])
		if loc is None or loc in seen:
			continue
		seen.add(loc)
		entry = {**link, "loc": loc}
		if "alternates" in link:
			entry["alternates"] = keep_listed_alternates(listed, link["alternates"] or [])
		kept.append(entry)
	return kept


def keep_listed_alternates(listed: ListedAddresses, alternates: list[dict]) -> list[dict]:
	kept, seen = [], set()
	for alternate in alternates:
		href = listed.resolve_xml(alternate["href"])
		if href is not None and href not in seen:
			seen.add(href)
			kept.append({**alternate, "href": href})
	return kept


def is_webshop_installed() -> bool:
	return "webshop" in frappe.get_installed_apps()


def read_shop_links(kind: str) -> list[dict]:
	"""The links the old shop's own sitemap of this kind lists."""
	module = frappe.get_module(f"webshop.www.sitemap_{kind}")
	return module.get_context(frappe._dict())["links"]


def get_sitemap_links(kind: str) -> list[dict]:
	"""The links of `/sitemap_<kind>.xml`. Without the old shop there is no such sitemap, and a closed shop lists nothing of
	its catalogue there either: the old shop empties its lists by its own settings, which nobody opens again."""
	if not is_webshop_installed():
		raise frappe.DoesNotExistError
	hidden = is_storefront_hidden() and not takeover.is_awaited()
	if hidden and kind != "pages":
		return []
	links = keep_listed(read_shop_links(kind))
	return leave_out_the_shop(links) if hidden else links


def leave_out_the_shop(links: list[dict]) -> list[dict]:
	"""The website's own pages, its home with them: beside a closed shop, it stays open."""
	listed = ListedAddresses()
	kept = []
	for link in links:
		_prefix, path = listed.split_prefix(old_addresses.normalize(unquote(urlsplit(link["loc"]).path)))
		if not path or not is_storefront_path(path):
			kept.append(link)
	return kept


def follow_card_links(text: str) -> str:
	"""The Markdown card of the old shop with each link of this site where it leads; a link nothing answers
	takes its line with it."""
	listed = ListedAddresses()
	lines = (follow_line(listed, line) for line in text.split("\n"))
	return "\n".join(line for line in lines if line is not None)


def follow_line(listed: ListedAddresses, line: str) -> str | None:
	unanswered = []

	def follow(match):
		address = listed.resolve(match.group(1))
		if address is None:
			unanswered.append(match.group(1))
			return match.group(0)
		return f"]({address})"

	followed = CARD_LINK.sub(follow, line)
	return None if unanswered else followed


def follow_the_card(response, request):
	"""after_request: the old shop answers `/llms.txt`; its categories and brands are addresses Commera redirects."""
	if request.method not in ("GET", "HEAD"):
		return
	if response.status_code != 200 or response.mimetype not in CARD_TYPES:
		return
	_language, rest = strip_language_prefix(old_addresses.normalize(request.path))
	if old_addresses.normalize(rest) == CARD_PATH:
		response.set_data(follow_card_links(response.get_data(as_text=True)))
