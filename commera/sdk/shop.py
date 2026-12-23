from urllib.parse import urlencode  # //// Neoffice — the query string of the confirmation link

import frappe
from frappe import _
from frappe.utils import add_to_date, get_datetime, get_url, now_datetime, validate_email_address
from frappe.utils.data import cint, cstr, sha256_hash  # //// Neoffice — newsletter double opt-in

from commera import localization, storefront_access  # //// Neoffice — the menus of a closed shop
from commera.branding import get_brand_assets
from commera.commera_ecommerce.doctype.shop_web_page.shop_web_page import (
	get_page_by_route,
	get_translated_page,
	translate_pages,
)
from commera.localization import address_states
from commera.localization.address_countries import AddressCountries
from commera.sdk.catalog import get_seo
from commera.sdk.types import (
	AddressFormat,
	ContentPage,
	ContentPageLink,
	Country,
	FooterSection,
	Localization,
	MarketCountries,
	Menu,
	MenuItem,
	Shop,
	Sitemap,
	SitemapEntry,
)
from commera.shop_data import get_storefront_menu
from commera.sitemap import SEGMENT_CONFIG, get_segment_filters, get_urls_per_page
from commera.store_frame import get_shop_details, get_storefront_footer
from commera.utils import get_country_list, get_store_company, get_store_currency

__all__ = [
	"confirm_newsletter_subscription",  # //// Neoffice — the link of the confirmation mail lands here
	"get_address_format",
	"get_localization",
	"get_menu",
	"get_page",
	"get_shop",
	"get_sitemap",
	"list_countries",
	"list_other_market_countries",
	"list_pages",
	"subscribe_to_newsletter",
]

NEWSLETTER_EMAIL_GROUP = "Newsletter"
# //// Neoffice — newsletter double opt-in: the pending confirmations, their life in days, the mail cap per address.
NEWSLETTER_CONFIRMATION = "Commera Newsletter Confirmation"
NEWSLETTER_CONFIRMATION_DAYS = 3
NEWSLETTER_REQUESTS_PREFIX = "commera:newsletter_requests:"
MAX_NEWSLETTER_REQUESTS_PER_HOUR = 3

SITEMAP_KINDS = tuple(SEGMENT_CONFIG)


def get_localization() -> Localization:
	"""The language of the current request, the default language and the languages shoppers can pick."""
	return localization.get_localization().as_dict()


def get_shop() -> Shop:
	"""Store identity, the storefront menu and the footer, in the request language."""
	details = get_shop_details()
	brand = get_brand_assets()
	return {
		"name": get_shop_name(details),
		"description": details.description,
		"currency": get_store_currency(),
		"country": get_store_country(),
		"logo": brand.logo,
		"favicon": brand.favicon,
		"menu": get_main_menu_items(),
		"footer": get_footer_sections(),
	}


def get_shop_name(details: frappe._dict) -> str:
	"""The store name of get_shop_details(), else the site's app name."""
	return details.name or frappe.get_website_settings("app_name") or "Commera"


def get_menu(handle: str) -> Menu | None:
	menu = read_menu(handle)
	# //// Neoffice — the pages a closed shop keeps open (its sign-in, the request of an account) name no category of it.
	if menu and storefront_access.is_storefront_hidden():
		menu["items"] = storefront_access.keep_open_links(menu["items"])
	return menu


def read_menu(handle: str) -> Menu | None:
	if handle == "main-menu":
		return {"handle": handle, "title": _("Main menu"), "items": get_main_menu_items()}
	if handle == "footer":
		return {
			"handle": handle,
			"title": _("Footer", context="Storefront navigation"),
			"items": [get_footer_menu_item(section) for section in get_footer_sections()],
		}
	return None


def get_store_country() -> str | None:
	company = get_store_company()
	return (company and frappe.get_cached_value("Company", company, "country")) or (
		frappe.defaults.get_global_default("country")
	)


def list_countries() -> list[Country]:
	"""The countries of the request's market: an address may be in these only."""
	return get_country_options(AddressCountries.current().within(get_country_list()))


def get_address_format(country: str) -> AddressFormat:
	return address_states.get_address_format(cstr(country) or None)


def list_other_market_countries() -> list[MarketCountries]:
	"""The countries of every other enabled market, by market. Picking one means switching to it.
	`title` labels the group: the market's name, or "Other countries" for the primary market."""
	countries = AddressCountries.current()
	return [
		{
			"market": market.handle,
			"title": countries.group_label(market),
			"currency": market.currency or get_store_currency(),
			"countries": get_country_options(rows),
		}
		for market, rows in countries.group_others(get_country_list())
	]


def get_country_options(rows: list[dict]) -> list[Country]:
	names = [row["name"] for row in rows]
	countries = [{"name": name, "title": _(name)} for name in names]
	return sorted(countries, key=lambda country: country["title"])


def get_main_menu_items() -> list[MenuItem]:
	return [get_menu_item(node) for node in get_storefront_menu() if node.get("visible", 1)]


def get_footer_menu_item(section: FooterSection) -> MenuItem:
	return {
		"title": section["title"],
		"type": None,
		"target": None,
		"url": None,
		"items": [
			{"title": link["title"], "type": "url", "target": link["url"], "url": link["url"], "items": []}
			for link in section["links"]
		],
	}


# //// Neoffice — upstream subscribes any address on one request (a stranger could undo an opt-out): here it
# joins only when the link of a confirmation mail is used. Waiting links: Commera Newsletter Confirmation.
def subscribe_to_newsletter(email: str) -> None:
	"""Mail `email` a link to confirm the Newsletter subscription: nobody joins before the link is used.
	An address that already receives it, or asked three times this hour, gets no mail and the same answer."""
	# One spelling per address, so the group never holds the same person twice in two cases.
	email = validate_email_address(cstr(email).strip(), throw=True).lower()
	if is_newsletter_member(email) or is_newsletter_request_limit_reached(email):
		return

	code = frappe.generate_hash(length=32)
	# In the database, not the cache: a flush or an eviction of the cache must not kill a link the shopper
	# still has days to use.
	frappe.get_doc(
		{
			"doctype": NEWSLETTER_CONFIRMATION,
			"code_hash": get_newsletter_confirmation_name(code),
			"email": email,
			"expires_on": add_to_date(now_datetime(), days=NEWSLETTER_CONFIRMATION_DAYS),
		}
	).insert(ignore_permissions=True)
	# Imported here, as send_otp does: the notifications module loads most of the app.
	from commera.notifications import get_brand_context, send_customer_email

	brand = get_brand_context()
	send_customer_email(
		"newsletter_confirmation",
		[email],
		{
			"brand": brand,
			"store_name": brand["name"],
			"confirm_url": get_url(
				f"{localization.url('/storefront-newsletter')}?{urlencode({'code': code})}"
			),
			"expires_in_days": NEWSLETTER_CONFIRMATION_DAYS,
		},
		now=True,
	)


# //// Neoffice — see subscribe_to_newsletter.
def confirm_newsletter_subscription(code: str) -> bool:
	"""Add the address the mail was sent to, once. False for a code that is unknown, used or expired.
	The address and the spent code change in one transaction: an error keeps the link."""
	name = get_newsletter_confirmation_name(code)
	pending = frappe.db.get_value(
		NEWSLETTER_CONFIRMATION, name, ["email", "expires_on"], as_dict=True, for_update=True
	)
	if not pending or get_datetime(pending.expires_on) < now_datetime():
		return False
	add_newsletter_member(pending.email)
	frappe.db.delete(NEWSLETTER_CONFIRMATION, {"name": name})
	return True


def delete_expired_newsletter_confirmations() -> None:
	frappe.db.delete(NEWSLETTER_CONFIRMATION, {"expires_on": ("<", now_datetime())})


def get_newsletter_confirmation_name(code: str) -> str:
	# Hashed, so a copy of the table holds no code that still works.
	return sha256_hash(cstr(code))


def is_newsletter_member(email: str) -> bool:
	return bool(
		frappe.db.exists(
			"Email Group Member", {"email_group": NEWSLETTER_EMAIL_GROUP, "email": email, "unsubscribed": 0}
		)
	)


def is_newsletter_request_limit_reached(email: str) -> bool:
	"""Counts one more request for `email`, whatever the spelling: a stranger cannot fill an inbox."""
	key = frappe.cache.make_key(f"{NEWSLETTER_REQUESTS_PREFIX}{email.lower()}")
	requests = frappe.cache.incrby(key, 1)
	if requests == 1:
		frappe.cache.expire(key, 60 * 60)
	return requests > MAX_NEWSLETTER_REQUESTS_PER_HOUR


# //// Neoffice — see subscribe_to_newsletter.
def add_newsletter_member(email: str):
	if not frappe.db.exists("Email Group", NEWSLETTER_EMAIL_GROUP):
		frappe.get_doc({"doctype": "Email Group", "title": NEWSLETTER_EMAIL_GROUP}).insert(
			ignore_permissions=True
		)
	member = frappe.db.get_value(
		"Email Group Member", {"email_group": NEWSLETTER_EMAIL_GROUP, "email": email}
	)
	if member:
		frappe.db.set_value("Email Group Member", member, "unsubscribed", 0)
		return
	frappe.get_doc(
		{"doctype": "Email Group Member", "email_group": NEWSLETTER_EMAIL_GROUP, "email": email}
	).insert(ignore_permissions=True)


def get_page(handle: str) -> ContentPage | None:
	"""A published Shop Web Page by its route, or None. Text is in the request language; the handle is not.
	`title` is the page title; `seo` is shaped as on a collection, with `custom_title`."""
	page = get_page_by_route(cstr(handle))
	if not page or not page.published:
		return None
	values = get_translated_page(page)
	title = values["title"].value
	return {
		"handle": page.route,
		"title": title,
		"body_html": values["content"].value,
		"seo": get_seo(values["meta_title"].value, title, values["meta_description"].value, page.noindex),
		"updated_at": str(page.modified),
	}


def list_pages() -> list[ContentPageLink]:
	"""Every published Shop Web Page, by title in the request language."""
	pages = frappe.get_all("Shop Web Page", filters={"published": 1}, fields=["name", "route", "modified"])
	translated = translate_pages(pages, ("title",))
	links = [
		{"handle": page.route, "title": values["title"].value, "updated_at": str(page.modified)}
		for page, values in zip(pages, translated, strict=True)
	]
	return sorted(links, key=lambda link: (link["title"], link["handle"]))


def get_sitemap(kind: str | None = None, page: int = 1) -> Sitemap:
	"""One page of indexable handles with their last change, for `kind` or else for every kind. `total`
	counts the handles of each returned kind."""
	if kind is not None and kind not in SITEMAP_KINDS:
		frappe.throw(_("Sitemap kind must be one of {0}.").format(", ".join(SITEMAP_KINDS)))
	page, page_size = max(cint(page), 1), get_urls_per_page()
	sitemap = {"total": {}, "page": page, "page_size": page_size}
	for each_kind in [kind] if kind else SITEMAP_KINDS:
		sitemap[each_kind], sitemap["total"][each_kind] = get_sitemap_entries(each_kind, page, page_size)
	return sitemap


def get_sitemap_entries(kind: str, page: int, page_size: int) -> tuple[list[SitemapEntry], int]:
	config = SEGMENT_CONFIG[kind]
	filters = get_segment_filters(config)
	rows = frappe.get_all(
		config["doctype"],
		filters=filters,
		fields=[f"{config['route_field']} as handle", "modified as updated_at"],
		# A stable order, so a change to a record does not move it to another page.
		order_by="name asc",
		offset=(page - 1) * page_size,
		limit=page_size,
	)
	entries = [{"handle": row.handle, "updated_at": str(row.updated_at)} for row in rows]
	return entries, frappe.db.count(config["doctype"], filters)


def get_menu_item(node: dict, root_slug: str | None = None) -> MenuItem:
	root_slug = root_slug or node["route_slug"]
	link_type, target = get_menu_link(node, root_slug)
	return {
		"title": node["label"],
		"type": link_type,
		"target": target,
		"url": node.get("href"),
		"items": [
			get_menu_item(child, root_slug) for child in node.get("children") or [] if child.get("visible", 1)
		],
	}


def get_menu_link(node: dict, root_slug: str) -> tuple[str | None, str | None]:
	"""A nested Item Group entry links its tab's collection: collections are the tabs only."""
	if node["link_type"] == "URL":
		return ("url", node["url"]) if node["url"] else (None, None)
	if node["link_type"] == "Brand" and node["brand"]:
		return "brand", node["brand"]
	if node["link_type"] == "Product" and node.get("link_resolved"):
		return "product", node["link_route"]
	if node["link_type"] == "Page" and node.get("link_resolved"):
		return "page", node["link_route"]
	if node["link_type"] == "Collection" and node.get("link_route") and node.get("link_resolved"):
		return "collection", node["link_route"]
	if (node["link_type"] in ("Item Group", "Collection") and node["item_groups"]) or not node["parent"]:
		return ("collection", root_slug) if root_slug else ("all", None)
	return None, None


def get_footer_sections() -> list[FooterSection]:
	return [
		{
			"title": section.title,
			"links": [{"title": link.title, "url": localization.url(link.url)} for link in section.links],
		}
		for section in get_storefront_footer()
	]
