# //// Neoffice — added file (no upstream equivalent)
"""The shops of the ERP as the merchant sets them up: one per Website Profile of the Neoffice theme, whose own
controller keeps its rules. The profile is a System Manager's record; the shop's admin writes it through here."""

import socket
import ssl

import frappe
from frappe import _
from frappe.model.rename_doc import rename_doc
from frappe.utils import cint, cstr, get_url, now_datetime, strip_html, today

from commera import shop as shops
from commera.roles import has_app_permission, is_commera_admin

PROFILE = "Website Profile"
PAGE = shops.PAGE
LISTING = shops.LISTING
# The theme's field that keeps a page of the site for one shop.
PAGE_SHOP = "neo_website_profile"
STATES = ("online", "offline", "maintenance")
MESSAGE_MAX = 500
FIELDS = ("title", "domain", "audience", "groups", "new_account_group", "price_list", "hide_prices")
FIELDS += ("catalogue", "home_page", "languages")


def check_read() -> None:
	if not has_app_permission():
		raise frappe.PermissionError


def check_write() -> None:
	check_read()
	if not is_commera_admin():
		raise frappe.PermissionError


def require_theme() -> None:
	if not shops.has_profiles():
		frappe.throw(_("Several shops need the Neoffice theme."), frappe.ValidationError)


def get_profile_doc(shop: str, for_update: bool = False):
	require_theme()
	if not shop or not frappe.db.exists(PROFILE, shop):
		frappe.throw(_("This shop does not exist."), frappe.DoesNotExistError)
	return frappe.get_doc(PROFILE, shop, for_update=for_update)


# Reading.


def state_of(doc) -> str:
	if not cint(doc.get("enabled")) or not cint(doc.get("website_online")):
		return "offline"
	return "maintenance" if cint(doc.get("maintenance_mode")) else "online"


def own_host() -> str:
	return get_url().split("://")[-1].split("/")[0].split(":")[0].lower()


def domain_state_of(doc) -> str:
	status = doc.get("ssl_status")
	if status == "Active" or (not status and doc.get("primary_domain") == own_host()):
		return "ok"
	return "error" if status == "Error" else "to_connect"


def groups_of(doc) -> list:
	return [row.customer_group for row in doc.get("allowed_customer_groups") or []]


def count_products(name: str | None = None, only_listed: int = 0) -> int:
	"""The published products (one per model), all of them or those the shop `name` sells."""
	from frappe.query_builder import DocType
	from pypika.terms import ExistsCriterion, ValueWrapper

	page = DocType(PAGE)
	query = frappe.qb.from_(page).select(page.item_style).distinct().where(page.is_published == 1)
	if name and frappe.db.exists("DocType", LISTING):
		listing = DocType(LISTING)
		rows = (
			frappe.qb.from_(listing)
			.select(ValueWrapper(1))
			.where((listing.parent == page.name) & (listing.parenttype == PAGE))
		)
		here = ExistsCriterion(rows.where(listing.shop == name))
		query = query.where(here if only_listed else here | ExistsCriterion(rows).negate())
	return len(query.run())


def summary(doc) -> dict:
	chosen = cint(doc.get(shops.ONLY_LISTED_FIELD))
	price_list = doc.get("price_list") or None
	return {
		"name": doc.name,
		"title": doc.get("title") or doc.name,
		"domain": doc.get("primary_domain") or "",
		"is_main": bool(cint(doc.get("is_default"))),
		"audience": "business" if cint(doc.get("b2b_only")) else "everyone",
		"groups": groups_of(doc),
		"price_list": price_list,
		"price_label": "list" if price_list else "public",
		"hide_prices": bool(cint(doc.get("hide_price_for_guest"))),
		"catalogue": "chosen" if chosen else "all",
		"products": count_products(doc.name, chosen),
		"state": state_of(doc),
		"domain_state": domain_state_of(doc),
	}


def card_of(doc) -> dict:
	month = today()[:7]
	groups, resellers = groups_of(doc), 0
	if groups:
		customers = frappe.get_all("Customer", filters={"customer_group": ["in", groups]}, pluck="name")
		if customers:
			users = frappe.get_all(
				"Portal User",
				filters={"parenttype": "Customer", "parent": ["in", customers]},
				pluck="parent",
			)
			resellers = len(set(users))
	orders = 0
	stamped = shops.get_order_filters(doc.name)
	if stamped:
		filters = [["docstatus", "<", 2], ["transaction_date", ">=", f"{month}-01"]]
		orders = frappe.qb.get_query("Sales Order", fields=["name"], filters=filters)
		orders = len(orders.where(stamped[0]).run())
	return {
		"resellers": resellers,
		"products_on_sale": count_products(doc.name, cint(doc.get(shops.ONLY_LISTED_FIELD))),
		"orders_this_month": orders,
		"month": month,
	}


def detail(doc) -> dict:
	home = doc.get("home_page") or None
	title = None
	if home and frappe.db.exists("DocType", "Builder Page"):
		title = frappe.db.get_value("Builder Page", home, "page_title") or home
	domain = doc.get("primary_domain") or ""
	languages = [row.language for row in doc.get("site_languages") or [] if cint(row.enabled)]
	return {
		**summary(doc),
		"https": doc.get("ssl_status") == "Active",
		"new_account_group": doc.get("default_customer_group") or None,
		"home_page": home,
		"home_page_title": title,
		"languages": [frappe.db.get_value("Language", code, "language_name") or code for code in languages],
		"language_codes": languages,
		"maintenance": {
			"on": bool(cint(doc.get("maintenance_mode"))),
			"message": doc.get("maintenance_message") or "",
		},
		"card": card_of(doc),
		"view_url": f"https://{domain}" if domain else None,
	}


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_shops() -> dict:
	check_read()
	if not shops.has_profiles():
		return {"available": False}
	names = frappe.get_all(PROFILE, order_by="is_default desc, title asc", pluck="name")
	rows = [summary(frappe.get_doc(PROFILE, name)) for name in names]
	return {
		"available": True,
		"totals": {
			"shops": len(rows),
			"products": count_products(),
			"to_connect": sum(row["domain_state"] != "ok" for row in rows),
		},
		"shops": rows,
	}


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_shop(shop: str) -> dict:
	check_read()
	return detail(get_profile_doc(shop))


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_shop_choices() -> dict:
	check_read()
	require_theme()
	pages = []
	if frappe.db.exists("DocType", "Builder Page"):
		of_one_shop = frappe.db.has_column("Builder Page", PAGE_SHOP)
		rows = frappe.get_all(
			"Builder Page",
			filters={"published": 1},
			fields=["name", "page_title", "route", *([PAGE_SHOP] if of_one_shop else [])],
			order_by="page_title asc",
		)
		pages = [
			{
				"name": row.name,
				"title": row.page_title or row.name,
				"route": row.route or "",
				# A page kept for one shop is no choice for the others.
				"shop": row.get(PAGE_SHOP) or None,
			}
			for row in rows
		]
	languages = frappe.get_all(
		"Language", filters={"enabled": 1}, fields=["name", "language_name"], order_by="language_name"
	)
	return {
		"customer_groups": frappe.get_all(
			"Customer Group", filters={"is_group": 0}, pluck="name", order_by="name"
		),
		"price_lists": frappe.get_all(
			"Price List",
			filters={"enabled": 1, "selling": 1},
			fields=["name", "currency"],
			order_by="name",
		),
		"pages": pages,
		"languages": [{"code": row.name, "name": row.language_name or row.name} for row in languages],
		"public_price_label": _("Public price"),
	}


# Writing.


def clean_domain(domain: str, shop: str | None = None) -> str:
	domain = cstr(domain).strip().lower().rstrip(".")
	if "://" in domain or "/" in domain:
		frappe.throw(_("Write the domain without http:// or a path."))
	domain = domain.removeprefix("www.")
	if not domain:
		frappe.throw(_("Write the shop's domain."))
	filters = {"primary_domain": domain}
	if shop:
		filters["name"] = ["!=", shop]
	if other := frappe.db.get_value(PROFILE, filters, ["name", "title"], as_dict=True):
		frappe.throw(_("This domain already belongs to the shop {0}.").format(other.title or other.name))
	return domain


def clean_title(title: str, shop: str | None = None) -> str:
	title = strip_html(cstr(title)).strip()
	if not title:
		frappe.throw(_("Give the shop a name."))
	taken = frappe.db.exists(PROFILE, title)
	if taken and taken != shop:
		frappe.throw(_("A shop already has this name."))
	return title


def set_price_list(doc, price_list: str | None) -> None:
	from commera.b2b.settings import validate_wholesale_list

	name = cstr(price_list).strip() or None
	validate_wholesale_list(name)
	doc.price_list = name


def set_groups(doc, groups) -> None:
	groups = frappe.parse_json(groups) or []
	for group in groups:
		if not frappe.db.exists("Customer Group", {"name": group, "is_group": 0}):
			frappe.throw(_("This customer group does not exist: {0}").format(cstr(group)))
	doc.set("allowed_customer_groups", [{"customer_group": group} for group in dict.fromkeys(groups)])


def set_catalogue(doc, catalogue: str) -> None:
	if catalogue not in ("all", "chosen"):
		frappe.throw(_("A shop sells the whole catalogue or the products chosen for it."))
	doc.set(shops.ONLY_LISTED_FIELD, int(catalogue == "chosen"))


def set_audience(doc, audience: str) -> None:
	if audience not in ("everyone", "business"):
		frappe.throw(_("A shop is open to everyone or reserved for businesses."))
	doc.b2b_only = int(audience == "business")


def set_languages(doc, codes) -> None:
	codes = frappe.parse_json(codes) or []
	for code in codes:
		if not frappe.db.exists("Language", code):
			frappe.throw(_("This language does not exist: {0}").format(cstr(code)))
	kept = {row.language: row for row in doc.get("site_languages") or []}
	rows = []
	for code in dict.fromkeys(codes):
		row = kept.get(code)
		rows.append(row.as_dict() | {"enabled": 1} if row else {"language": code, "enabled": 1})
	doc.set("site_languages", rows)


def apply(doc, values: dict) -> None:
	if "domain" in values:
		domain = clean_domain(values["domain"], doc.name)
		if domain != doc.get("primary_domain"):
			doc.primary_domain, doc.ssl_status, doc.dns_checked_on = domain, "Pending", None
	if "audience" in values:
		set_audience(doc, values["audience"])
	if "groups" in values:
		set_groups(doc, values["groups"])
	if "new_account_group" in values:
		group = cstr(values["new_account_group"]).strip() or None
		if group and not frappe.db.exists("Customer Group", {"name": group, "is_group": 0}):
			frappe.throw(_("This customer group does not exist: {0}").format(group))
		doc.default_customer_group = group
	if "price_list" in values:
		set_price_list(doc, values["price_list"])
	if "hide_prices" in values:
		doc.hide_price_for_guest = cint(values["hide_prices"])
	if "catalogue" in values:
		set_catalogue(doc, values["catalogue"])
	if "home_page" in values:
		home = cstr(values["home_page"]).strip() or None
		if home and not frappe.db.exists("Builder Page", home):
			frappe.throw(_("This page does not exist."))
		doc.home_page = home
	if "languages" in values:
		set_languages(doc, values["languages"])


def require_groups(doc) -> None:
	if cint(doc.get("b2b_only")) and not doc.get("allowed_customer_groups"):
		frappe.throw(_("A shop reserved for businesses needs at least one admitted customer group."))


def save_profile(doc) -> None:
	require_groups(doc)
	# The profile is a System Manager's record: the guard above this write is the shop's admin role.
	doc.flags.ignore_permissions = True
	doc.save()


def rename_shop(old: str, title: str) -> None:
	"""The title is the record's name, which Frappe puts back at each save: the shop is renamed, and its links follow."""
	if "neoffice_theme" in frappe.get_installed_apps():
		from neoffice_theme.website_profiles import rename_website_profile

		rename_website_profile(old, title)
	else:
		rename_doc(PROFILE, old, title, ignore_permissions=True, show_alert=False)


@frappe.whitelist(methods=["POST"])
def create_shop(
	title: str,
	domain: str,
	audience: str = "everyone",
	catalogue: str = "all",
	price_list: str | None = None,
	groups: list | str | None = None,
) -> dict:
	"""A new shop, born offline."""
	check_write()
	require_theme()
	title = clean_title(title)
	doc = frappe.new_doc(PROFILE)
	doc.title, doc.primary_domain = title, clean_domain(domain)
	doc.enabled, doc.website_online, doc.is_default = 1, 0, 0
	doc.ssl_status = "Pending"
	set_audience(doc, audience)
	doc.site_kind = "B2B" if audience == "business" else "B2C"
	set_catalogue(doc, catalogue)
	set_price_list(doc, price_list)
	set_groups(doc, groups)
	require_groups(doc)
	doc.flags.ignore_permissions = True
	doc.insert()
	return {**detail(frappe.get_doc(PROFILE, doc.name)), "created": True}


@frappe.whitelist(methods=["POST"])
def save_shop(shop: str, values: dict | str) -> dict:
	"""Only the fields sent change."""
	check_write()
	values = frappe.parse_json(values) or {}
	if unknown := sorted(set(values) - set(FIELDS)):
		frappe.throw(_("These fields cannot be changed here: {0}").format(", ".join(unknown)))
	doc = get_profile_doc(shop, for_update=True)
	title = clean_title(values["title"], doc.name) if "title" in values else doc.name
	apply(doc, values)
	save_profile(doc)
	if title != doc.name:
		rename_shop(doc.name, title)
	return detail(frappe.get_doc(PROFILE, title))


@frappe.whitelist(methods=["POST"])
def set_shop_state(shop: str, state: str, message: str | None = None) -> dict:
	"""Online, offline or in maintenance; going online runs the theme's own guard (a page, a home that resolves)."""
	check_write()
	if state not in STATES:
		frappe.throw(_("A shop is online, offline or in maintenance."))
	doc = get_profile_doc(shop, for_update=True)
	doc.website_online = int(state != "offline")
	doc.maintenance_mode = int(state == "maintenance")
	if state != "offline":
		doc.enabled = 1
	if state == "maintenance" and message is not None:
		doc.maintenance_message = strip_html(cstr(message)).strip()[:MESSAGE_MAX]
	doc.flags.ignore_permissions = True
	doc.save()
	return detail(frappe.get_doc(PROFILE, doc.name))


def addresses_of(host: str) -> set:
	try:
		return {entry[4][0] for entry in socket.getaddrinfo(host, 443, proto=socket.IPPROTO_TCP)}
	except OSError:
		return set()


def has_certificate(domain: str, address: str) -> bool:
	try:
		with socket.create_connection((address, 443), timeout=5) as raw:
			with ssl.create_default_context().wrap_socket(raw, server_hostname=domain):
				return True
	except OSError:
		return False


@frappe.whitelist(methods=["POST"])
def check_shop_domain(shop: str) -> dict:
	"""Whether the shop's domain leads to this server with a valid certificate; the profile remembers the answer."""
	check_write()
	doc = get_profile_doc(shop, for_update=True)
	domain, host = doc.get("primary_domain") or "", own_host()
	found = addresses_of(domain) if domain else set()
	# Only our own addresses are ever connected to: the merchant names a domain, never a machine to reach.
	ours = found & addresses_of(host)
	if not ours:
		status = "Pending"
		message = _("Point the domain {0} to {1} at your registrar.").format(domain, host)
	elif not has_certificate(domain, sorted(ours)[0]):
		status = "Error"
		message = _("The domain leads here; its certificate is not ready yet. Try again later.")
	else:
		status, message = "Active", ""
	frappe.db.set_value(PROFILE, doc.name, {"ssl_status": status, "dns_checked_on": now_datetime()})
	doc.ssl_status = status
	return {"domain_state": domain_state_of(doc), "https": status == "Active", "message": message}
