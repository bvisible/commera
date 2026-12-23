# //// Neoffice — added file (no upstream equivalent): sends the search engines what indexnow.py noted.
"""Every few minutes, one IndexNow request per shop: its pages that are new, changed or gone, in each of its languages."""

from urllib.parse import quote, urlsplit

import frappe
import requests
from frappe.utils import cint, create_batch, cstr, get_url

from commera import guest_gates, shop, shop_catalogue
from commera.commera_b2b.partner_api.catalogue import in_shop
from commera.indexnow import GONE, MOVED, PAGES, get_active_key
from commera.localization.urls import SiteLocales, alternates
from commera.sitemap import SEGMENT_CONFIG, URL_SAFE_CHARACTERS
from commera.storefront_access import is_storefront_published
from commera.utils import IN_CLAUSE_CHUNK_SIZE, get_available_stocks
from commera.webshop_catalog.sources import get_shop_warehouse

ENDPOINT = "https://api.indexnow.org/indexnow"
# The protocol's limit per request.
BATCH_LIMIT = 10000
TIMEOUT_SECONDS = 20
# item -> whether it could be bought when an engine last heard of it.
LAST_STATE = "commera:indexnow:state"


def take(kept_in: str) -> list[str]:
	"""What piled up, which is forgotten; what is noted meanwhile waits for the next time."""
	values = frappe.cache.smembers(kept_in) or set()
	if values:
		frappe.cache.srem(kept_in, *values)
	return sorted(frappe.safe_decode(value) for value in values)


def find_pages_of_flips(item_codes: list) -> set[str]:
	"""The pages of the items that sold out, or came back, since an engine last heard of them. An item seen for the
	first time counts as one: what was said of it before is not known."""
	flipped = []
	for chunk in create_batch(item_codes, IN_CLAUSE_CHUNK_SIZE):
		for code, stock in get_available_stocks(chunk, get_shop_warehouse()).items():
			state = str(cint(stock["in_stock"]))
			if cstr(frappe.cache.hget(LAST_STATE, code)) != state:
				frappe.cache.hset(LAST_STATE, code, state)
				flipped.append(code)
	pages = set()
	for chunk in create_batch(flipped, IN_CLAUSE_CHUNK_SIZE):
		filters = {"item_code": ["in", chunk], "parenttype": shop.PAGE}
		pages.update(frappe.get_all("Color Size Item", filters=filters, pluck="parent"))
	return pages


def send_changes():
	"""Called by the scheduler (hooks.py)."""
	if not (key := get_active_key()):
		return
	pages = sorted({*take(PAGES), *find_pages_of_flips(take(MOVED))})
	gone = take(GONE)
	if not pages and not gone:
		return
	for name in get_open_shops():
		with in_shop(name):
			if base := get_public_base():
				send(key, base, get_addresses(base, [*get_online_routes(pages), *gone]))


def get_open_shops() -> list[str | None]:
	"""The shops an engine can read: online, for everybody, and not in maintenance."""
	names = [row.name for row in shop_catalogue.get_shops() if row.online or row.is_default] or [None]
	return [name for name in names if is_open(name)] if is_storefront_published() else []


def is_open(name: str | None) -> bool:
	with in_shop(name):
		return not (
			shop.is_business_only()
			or shop.is_in_maintenance()
			or guest_gates.is_in_maintenance()
			or guest_gates.requires_sign_in()
		)


def get_public_base() -> str:
	"""https://<domain> of this request's shop, or "" where no engine can come: a bench without a public name."""
	domain = cstr((shop.get_profile() or {}).get("primary_domain")).strip()
	base = f"https://{domain}" if domain else get_url().rstrip("/")
	host = urlsplit(base).hostname or ""
	return "" if "." not in host or host.endswith((".local", ".localhost")) else base


def get_online_routes(names: list) -> list[str]:
	"""The routes of those of `names` this request's shop sells and lets engines keep."""
	routes = []
	for chunk in create_batch(shop.sold_pages(names), IN_CLAUSE_CHUNK_SIZE):
		filters = {**SEGMENT_CONFIG["products"]["filters"], "name": ["in", chunk], "route": ["is", "set"]}
		routes += frappe.get_all(shop.PAGE, filters=filters, pluck="route")
	return routes


def get_addresses(base: str, routes: list) -> list[str]:
	"""Each page in every language and market the sitemap lists it in."""
	locales = SiteLocales.load()
	addresses = {}
	for route in routes:
		path = SEGMENT_CONFIG["products"]["build_path"](route)
		paths = [urlsplit(alternate["href"]).path for alternate in alternates(path, locales)] or [path]
		addresses.update(dict.fromkeys(base + quote(own, safe=URL_SAFE_CHARACTERS) for own in paths))
	return list(addresses)


def send(key: str, base: str, addresses: list) -> None:
	host = urlsplit(base).netloc
	for chunk in create_batch(addresses, BATCH_LIMIT):
		body = {"host": host, "key": key, "keyLocation": f"{base}/{key}.txt", "urlList": list(chunk)}
		try:
			response = requests.post(ENDPOINT, json=body, timeout=TIMEOUT_SECONDS)
		except requests.RequestException as error:
			frappe.log_error("IndexNow: request failed", f"{host}: {error}")
			continue
		# 202: received, the key is still to be checked.
		if response.status_code not in (200, 202):
			frappe.log_error(
				"IndexNow: message refused", f"{host}: HTTP {response.status_code}\n{response.text[:1000]}"
			)
