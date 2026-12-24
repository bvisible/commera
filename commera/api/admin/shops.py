# //// Neoffice — added file (no upstream equivalent)
"""The shops of the ERP as the merchant sets them up: one per Website Profile of the Neoffice theme, whose own
controller keeps its rules. The profile is a System Manager's record; the shop's admin writes it through here."""

import os
import socket
import ssl
from ipaddress import ip_address

import frappe
from frappe import _
from frappe.model.rename_doc import rename_doc
from frappe.utils import cint, cstr, get_datetime, get_url, now_datetime, strip_html, today

from commera import guest_gates, shop_catalogue
from commera import shop as shops
from commera.api.admin.orders import WEB_ORDER_FILTERS
from commera.b2b import quote_settings
from commera.b2b.neo_settings import is_sold_in_a_market, validate_sold_list
from commera.b2b.settings import is_b2b_enabled
from commera.commera_b2b.method_rules import get_group_lineage
from commera.core import get_default_customer_group
from commera.localization.language_names import get_name_in
from commera.roles import has_app_permission, is_commera_admin

PROFILE = "Website Profile"
PAGE = shops.PAGE
LISTING = shops.LISTING
# The theme's field that keeps a page of the site for one shop.
PAGE_SHOP = "neo_website_profile"
STATES = ("online", "offline", "maintenance")
MESSAGE_MAX = 500
# The width of the record's name.
TITLE_MAX = 140
FIELDS = ("title", "domain", "audience", "groups", "new_account_group", "price_list", "hide_prices")
FIELDS += ("catalogue", "home_page", "languages", "login_required", "buying")
# The name servers systemd-resolved asks: asked itself, it answers from the server's own hosts file.
UPSTREAM_SERVERS = "/run/systemd/resolve/resolv.conf"
DNS_SECONDS = 4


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


def read_json(value, kind: type):
	"""What a screen sent, as text or as it is; something else than `kind` is refused, not an error."""
	try:
		value = frappe.parse_json(value)
	except ValueError:
		value = False
	if value is None or value == "":
		return kind()
	if not isinstance(value, kind):
		frappe.throw(_("What was sent cannot be read."))
	return value


def read_moment(value: str):
	"""The theme refuses an hour already past."""
	if not cstr(value).strip():
		return None
	try:
		return get_datetime(value)
	except (ValueError, OverflowError, frappe.ValidationError):
		frappe.throw(_("What was sent cannot be read."))


def get_profile_doc(shop: str, for_update: bool = False):
	require_theme()
	if not shop or not frappe.db.exists(PROFILE, shop):
		frappe.throw(_("This shop does not exist."), frappe.DoesNotExistError)
	return frappe.get_doc(PROFILE, shop, for_update=for_update)


# Reading.


def state_of(doc) -> str:
	if not cint(doc.get("enabled")) or not cint(doc.get("website_online")):
		return "offline"
	return "maintenance" if is_closed(doc) else "online"


# What a shop does is its own choice or the one made for every shop at once (guest_gates.py): its sheet shows what
# applies there.


def is_closed(doc) -> bool:
	return shops.is_closed_for_now(doc) or guest_gates.is_in_maintenance()


def hides_prices(doc) -> bool:
	return bool(cint(doc.get("hide_price_for_guest"))) or (
		guest_gates.get_prices_shown() != guest_gates.PRICES_EVERYONE
	)


def get_buying_mode(doc) -> str:
	mode = shops.BUYING_OPTIONS.get(doc.get(shops.BUYING_FIELD), shops.ONLINE)
	return shops.QUOTE if mode == shops.ONLINE and guest_gates.takes_requests_everywhere() else mode


def new_account_field(doc) -> str:
	"""Where a shop keeps the group of its new accounts: the one a business gets on approval is the theme's field, the
	one whoever signs up joins is ours. A value written for the first is never read for the second."""
	return "default_customer_group" if cint(doc.get("b2b_only")) else shops.NEW_ACCOUNT_FIELD


def get_store_wide() -> list[str]:
	"""What is decided for the whole store, that no shop can leave by its own sheet: the shops all closed, the online
	purchase switched off (both in the Website space), the prices shown to nobody."""
	return [
		key
		for key, applies in (
			("maintenance", guest_gates.is_in_maintenance()),
			("buying", guest_gates.is_purchase_switched_off()),
			("hide_prices", guest_gates.shows_no_price()),
		)
		if applies
	]


def get_quote_requesters() -> str:
	"""Who may ask for a quote, chosen for the whole store: a shop on quotation has no cart at all for anybody else."""
	if not quote_settings.takes_requests():
		return "nobody"
	return "wholesale" if quote_settings.get_requesters() == quote_settings.WHOLESALE else "everyone"


def own_host() -> str:
	return get_url().split("://")[-1].split("/")[0].split(":")[0].lower()


def domain_state_of(doc) -> str:
	"""What the last check found: a domain nobody checked yet is "unchecked", never "to_connect"."""
	status = doc.get("ssl_status")
	if status == "Active":
		return "ok"
	if status == "Error":
		return "error"
	return "to_connect" if doc.get("dns_checked_on") else "unchecked"


def get_charged_list(doc) -> str | None:
	"""The list the shop charges. None, the store's public price: the main shop always, and a list no market sells."""
	name = None if cint(doc.get("is_default")) else doc.get("price_list")
	return name if name and is_sold_in_a_market(name) else None


def groups_of(doc) -> list:
	return [row.customer_group for row in doc.get("allowed_customer_groups") or []]


def count_products(name: str | None = None, only_listed: int = 0) -> int:
	"""The published products (one per model), all of them or those the shop `name` sells."""
	from frappe.query_builder import DocType
	from pypika.terms import ExistsCriterion, ValueWrapper

	page, item = DocType(PAGE), DocType("Item")
	# As the products list counts them: archiving a product leaves its pages published.
	query = frappe.qb.from_(page).join(item).on(item.name == page.item_style).select(page.item_style)
	query = query.distinct().where((page.is_published == 1) & (item.disabled == 0))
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
	price_list = get_charged_list(doc)
	return {
		"name": doc.name,
		"title": doc.get("title") or doc.name,
		"domain": doc.get("primary_domain") or "",
		"is_main": bool(cint(doc.get("is_default"))),
		"audience": "business" if cint(doc.get("b2b_only")) else "everyone",
		"groups": groups_of(doc),
		"price_list": price_list,
		"price_label": "list" if price_list else "public",
		"hide_prices": hides_prices(doc),
		"catalogue": "chosen" if chosen else "all",
		"products": count_products(doc.name, chosen),
		"state": state_of(doc),
		"domain_state": domain_state_of(doc),
		"domain_checked_on": cstr(doc.get("dns_checked_on") or "") or None,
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
		# The main shop's orders name it or no shop: without these, every order of the ERP would be one of them.
		filters = [["docstatus", "<", 2], ["transaction_date", ">=", f"{month}-01"], *WEB_ORDER_FILTERS]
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
		"new_account_group": doc.get(new_account_field(doc)) or None,
		"login_required": bool(cint(doc.get(shops.LOGIN_FIELD)))
		or bool(cint(guest_gates.get_rule(guest_gates.LOGIN_REQUIRED))),
		"buying": get_buying_mode(doc),
		"quote_requests": get_quote_requesters(),
		"store_wide": get_store_wide(),
		"home_page": home,
		"home_page_title": title,
		"languages": [get_name_in(code, frappe.local.lang) for code in languages],
		"language_codes": languages,
		"maintenance": {
			"on": is_closed(doc),
			"message": doc.get("maintenance_message") or "",
			"ends": cstr(doc.get("maintenance_ends") or "") or None if is_closed(doc) else None,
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
			"to_connect": sum(row["domain_state"] in ("to_connect", "error") for row in rows),
			"requests": count_account_requests(),
		},
		"shops": rows,
	}


def count_account_requests() -> int:
	"""The business accounts waiting for an answer, for the count on the « Wholesale » tab."""
	if not is_b2b_enabled() or not frappe.has_permission("Customer", ptype="read"):
		return 0
	return len(
		frappe.get_list(
			"Customer",
			filters={"commera_b2b_status": "Pending", "disabled": 0},
			pluck="name",
			limit_page_length=0,
		)
	)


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
	languages = frappe.get_all("Language", filters={"enabled": 1}, pluck="name")
	languages.sort(key=lambda code: get_name_in(code, frappe.local.lang))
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
		"languages": [{"code": code, "name": get_name_in(code, frappe.local.lang)} for code in languages],
		"public_price_label": _("Public price"),
		# Where a new customer of an open shop goes when that shop names no group of its own.
		"new_customer_group": get_default_customer_group(),
	}


# Writing.


def clean_domain(domain: str, shop: str | None = None) -> str:
	domain = cstr(domain).strip().lower().rstrip(".")
	if "://" in domain or "/" in domain:
		frappe.throw(_("Write the domain without http:// or a path."))
	domain = domain.removeprefix("www.")
	if not domain:
		frappe.throw(_("Write the shop's domain."))
	# A name with an ending, at least: one half typed would take the shop off the address its visitors know.
	labels = domain.split(".")
	if len(labels) < 2 or not all(labels) or len(domain.split()) != 1:
		frappe.throw(_("{0} is not a domain. Write it like shop.example.com.").format(domain))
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
	if len(title) > TITLE_MAX:
		frappe.throw(_("The name is too long: {0} characters at most.").format(TITLE_MAX))
	taken = frappe.db.exists(PROFILE, title)
	if taken and taken != shop:
		frappe.throw(_("A shop already has this name."))
	return title


def set_price_list(doc, price_list: str | None) -> None:
	name = cstr(price_list).strip() or None
	if name == (doc.get("price_list") or None):
		return
	if name and cint(doc.get("is_default")):
		frappe.throw(
			_("The main shop sells at the store's public price: its price lists are in the settings.")
		)
	validate_sold_list(name)
	doc.price_list = name


def set_groups(doc, groups) -> None:
	groups, admitted = read_json(groups, list), groups_of(doc)
	for group in groups:
		# A group of groups admitted from the desk stays: the screen sends back what it read.
		if group not in admitted and not frappe.db.exists("Customer Group", {"name": group, "is_group": 0}):
			frappe.throw(_("This customer group does not exist: {0}").format(cstr(group)))
	doc.set("allowed_customer_groups", [{"customer_group": group} for group in dict.fromkeys(groups)])


def set_catalogue(doc, catalogue: str) -> None:
	if catalogue not in ("all", "chosen"):
		frappe.throw(_("A shop sells the whole catalogue or the products chosen for it."))
	doc.set(shops.ONLY_LISTED_FIELD, int(catalogue == "chosen"))


def set_audience(doc, audience: str) -> None:
	if audience not in ("everyone", "business"):
		frappe.throw(_("A shop is open to everyone or reserved for businesses."))
	business = int(audience == "business")
	if doc.is_new() or business != cint(doc.get("b2b_only")):
		doc.site_kind = "B2B" if business else "B2C"
	doc.b2b_only = business


def set_buying_mode(doc, mode: str) -> None:
	words = {value: option for option, value in shops.BUYING_OPTIONS.items()}
	if mode not in words:
		frappe.throw(_("A shop sells online, takes quote requests or shows its catalogue only."))
	if mode != get_buying_mode(doc) and guest_gates.is_purchase_switched_off():
		frappe.throw(_("Online purchase is switched off for every shop, in the Website space."))
	doc.set(shops.BUYING_FIELD, words[mode])


def set_hidden_prices(doc, hidden) -> None:
	if not cint(hidden) and guest_gates.shows_no_price():
		frappe.throw(_("The prices are shown to nobody, in any shop: this is set for the whole store."))
	doc.hide_price_for_guest = cint(hidden)


def leave_the_rules_of_the_store(values: dict) -> None:
	"""A rule the old shop had for everything it sold holds for every shop at once. The day one of them leaves it, each of
	the others is given that rule and goes on as it was. A shop stricter than the rule leaves nothing."""
	given, freed = {}, {}
	if not cint(values.get("login_required", 1)) and cint(guest_gates.get_rule(guest_gates.LOGIN_REQUIRED)):
		given[shops.LOGIN_FIELD], freed[guest_gates.LOGIN_REQUIRED] = 1, 0
	if values.get("buying") == shops.ONLINE and cint(guest_gates.get_rule(guest_gates.QUOTE_MODE)):
		given[shops.BUYING_FIELD], freed[guest_gates.QUOTE_MODE] = "Quote requests", 0
	if (
		not cint(values.get("hide_prices", 1))
		and guest_gates.get_prices_shown() == guest_gates.PRICES_SIGNED_IN
	):
		given["hide_price_for_guest"], freed[guest_gates.PRICES_SHOWN] = 1, guest_gates.PRICES_EVERYONE
	if not given:
		return
	if not frappe.db.exists(PROFILE, {"is_default": 1, "enabled": 1}):
		# An address that is no shop of the list has only the rule of the whole store: it would open to everyone.
		frappe.throw(
			_(
				"This rule covers the whole store, and no shop is the main one: the store's own address would lose it. "
				"Choose the main site first, in the Website space."
			)
		)
	for row in frappe.get_all(PROFILE, fields=["name", shops.BUYING_FIELD]):
		own = dict(given)
		if shops.BUYING_OPTIONS.get(row.get(shops.BUYING_FIELD), shops.ONLINE) != shops.ONLINE:
			own.pop(shops.BUYING_FIELD, None)
		if own:
			frappe.db.set_value(PROFILE, row.name, own)
	for fieldname, value in freed.items():
		frappe.db.set_single_value(guest_gates.SETTINGS, fieldname, value)
	frappe.clear_document_cache(guest_gates.SETTINGS, guest_gates.SETTINGS)


def get_open_door(doc, other) -> str | None:
	"""The group by which whoever signs up in one of these two shops, open to everyone, enters the other, for businesses."""
	trade, open_shop = (doc, other) if cint(doc.get("b2b_only")) else (other, doc)
	if not cint(trade.get("b2b_only")) or cint(open_shop.get("b2b_only")):
		return None
	group = open_shop.get(shops.NEW_ACCOUNT_FIELD) or get_default_customer_group()
	return group if get_group_lineage(group) & set(groups_of(trade)) else None


def refuse_an_open_door(doc) -> None:
	"""A shop for businesses lets in the customers of its groups: an open shop must not put whoever signs up in one, be it
	by the group of the store where it names none. A door the desk had left open is not what this save opens."""
	before = None if doc.is_new() else frappe.get_doc(PROFILE, doc.name)
	names = frappe.get_all(PROFILE, filters={"name": ["!=", doc.name or ""]}, pluck="name")
	others = [frappe.get_doc(PROFILE, name) for name in names]
	for other in others:
		group = get_open_door(doc, other)
		if not group or (before and get_open_door(before, other)):
			continue
		trade, open_shop = (doc, other) if cint(doc.get("b2b_only")) else (other, doc)
		frappe.throw(
			_(
				"Whoever signs up in {0} joins the group {1}, which the shop {2} admits: choose another."
			).format(open_shop.get("title") or open_shop.name, group, trade.get("title") or trade.name)
		)


def set_languages(doc, codes) -> None:
	codes = read_json(codes, list)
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
		doc.set(new_account_field(doc), group)
	if "price_list" in values:
		set_price_list(doc, values["price_list"])
	if "hide_prices" in values:
		set_hidden_prices(doc, values["hide_prices"])
	if "login_required" in values:
		doc.set(shops.LOGIN_FIELD, cint(values["login_required"]))
	if "buying" in values:
		set_buying_mode(doc, values["buying"])
	if "catalogue" in values:
		set_catalogue(doc, values["catalogue"])
	if "home_page" in values:
		home = cstr(values["home_page"]).strip() or None
		if home and not frappe.db.exists("Builder Page", home):
			frappe.throw(_("This page does not exist."))
		doc.home_page = home
	if "languages" in values:
		set_languages(doc, values["languages"])
	if {"audience", "groups", "new_account_group"} & set(values):
		refuse_an_open_door(doc)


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
	set_catalogue(doc, catalogue)
	set_price_list(doc, price_list)
	set_groups(doc, groups)
	require_groups(doc)
	refuse_an_open_door(doc)
	doc.flags.ignore_permissions = True
	doc.insert()
	if catalogue == "all":
		shop_catalogue.take_whole_catalogue(doc.name)
	return {**detail(frappe.get_doc(PROFILE, doc.name)), "created": True}


@frappe.whitelist(methods=["POST"])
def save_shop(shop: str, values: dict | str) -> dict:
	"""Only the fields sent change. A new title renames the shop: the answer's `name` is the one to use next."""
	check_write()
	values = read_json(values, dict)
	if unknown := sorted(set(values) - set(FIELDS)):
		frappe.throw(_("These fields cannot be changed here: {0}").format(", ".join(unknown)))
	leave_the_rules_of_the_store(values)
	doc = get_profile_doc(shop, for_update=True)
	title = clean_title(values["title"], doc.name) if "title" in values else doc.name
	was_whole = not cint(doc.get(shops.ONLY_LISTED_FIELD))
	apply(doc, values)
	is_whole = not cint(doc.get(shops.ONLY_LISTED_FIELD))
	if was_whole and not is_whole:
		shop_catalogue.refuse_an_empty_catalogue(doc.name)
	save_profile(doc)
	if is_whole and not was_whole:
		shop_catalogue.take_whole_catalogue(doc.name)
	if title != doc.name:
		rename_shop(doc.name, title)
	return detail(frappe.get_doc(PROFILE, title))


@frappe.whitelist(methods=["POST"])
def set_shop_state(
	shop: str, state: str | None = None, message: str | None = None, ends: str | None = None
) -> dict:
	"""Going online runs the theme's own guard. `ends`: the hour a closed shop opens again at by itself, in the site's time; ""
	takes it back. No `state`: the words and the hour of a closed shop; one that opened again meanwhile stays open."""
	check_write()
	if state is not None and state not in STATES:
		frappe.throw(_("A shop is online, offline or in maintenance."))
	doc = get_profile_doc(shop, for_update=True)
	if state is None:
		if not shops.is_closed_for_now(doc):
			return detail(doc)
		state = "maintenance"
	doc.website_online = int(state != "offline")
	doc.maintenance_mode = int(state == "maintenance")
	if state != "offline":
		doc.enabled = 1
	if state == "maintenance" and message is not None:
		doc.maintenance_message = strip_html(cstr(message)).strip()[:MESSAGE_MAX]
	if state != "maintenance":
		doc.maintenance_ends = None
	elif ends is not None:
		doc.maintenance_ends = read_moment(ends)
	elif shops.is_maintenance_over(doc):
		# Closed again: the hour was that of the time before.
		doc.maintenance_ends = None
	doc.flags.ignore_permissions = True
	doc.save()
	return detail(frappe.get_doc(PROFILE, doc.name))


def forget_the_check(doc, method=None) -> None:
	"""validate of a Website Profile: what was found of its old domain says nothing of the new one, set here or on the
	desk."""
	if doc.is_new() or not doc.has_value_changed("primary_domain"):
		return
	if not doc.has_value_changed("ssl_status"):
		doc.ssl_status = "Pending"
	if not doc.has_value_changed("dns_checked_on"):
		doc.dns_checked_on = None


class NoAnswer(Exception):
	"""Nothing could be learnt, neither that a domain leads here nor that it does not: what was known stays."""


def addresses_of(host: str) -> tuple[set, bool]:
	"""(the public addresses the internet gives for `host`, whether every question was answered). The server's hosts
	file is left out: it often names the server itself 127.0.1.1."""
	# Brought by the Neoffice theme, which every site with shops has.
	import dns.exception
	import dns.resolver

	resolver = dns.resolver.Resolver(
		filename=UPSTREAM_SERVERS if os.path.exists(UPSTREAM_SERVERS) else "/etc/resolv.conf"
	)
	resolver.lifetime = DNS_SECONDS
	found, complete = set(), True
	for kind in ("A", "AAAA"):
		try:
			found.update(entry.address for entry in resolver.resolve(host, kind))
		except (dns.exception.Timeout, dns.resolver.NoNameservers, OSError):
			complete = False
		except (dns.exception.DNSException, UnicodeError):
			continue
	return {address for address in found if ip_address(address).is_global}, complete


def is_carried_here(address: str) -> bool:
	"""Whether this machine holds the address: only its own can be bound."""
	family = socket.AF_INET6 if ":" in address else socket.AF_INET
	try:
		with socket.socket(family, socket.SOCK_DGRAM) as probe:
			probe.bind((address, 0))
	except OSError:
		return False
	return True


def holds_a_public_address() -> bool:
	"""Whether the machine speaks from a public address of its own. The route is asked: nothing is sent."""
	try:
		with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as probe:
			probe.connect(("9.9.9.9", 53))
			return ip_address(probe.getsockname()[0]).is_global
	except OSError:
		return False


def leads_here(domain: str) -> bool:
	"""Every address of the domain leads here: a visitor may be sent to any of them."""
	addresses, complete = addresses_of(domain)
	elsewhere = {address for address in addresses if not is_carried_here(address)}
	if elsewhere and not holds_a_public_address():
		# Behind a floating address the machine holds none: its own name says which one it is, never the domain itself.
		known = addresses_of(own_host())[0] if own_host() != domain else set()
		if not known:
			raise NoAnswer
		elsewhere -= known
	if addresses and not elsewhere:
		return True
	if not complete:
		raise NoAnswer
	return False


def has_certificate(domain: str) -> bool:
	"""Whether this server answers `domain` with a valid certificate; no other machine is ever connected to."""
	try:
		raw = socket.create_connection(("127.0.0.1", 443), timeout=5)
	except OSError as error:
		# No HTTPS on this machine: something in front of it holds the certificates.
		raise NoAnswer from error
	with raw:
		try:
			with ssl.create_default_context().wrap_socket(raw, server_hostname=domain):
				return True
		except (OSError, ValueError):
			return False


def check_domain(name: str) -> tuple[str, str]:
	"""Look where the shop's domain leads and remember it; the answer is the status and what is left to do."""
	domain = frappe.db.get_value(PROFILE, name, "primary_domain") or ""
	try:
		here = bool(domain) and leads_here(domain)
		certified = here and has_certificate(domain)
	except NoAnswer:
		# What the last check found stays, with its date.
		status = frappe.db.get_value(PROFILE, name, "ssl_status") or ""
		return status, _("The domain could not be looked up just now. Try again later.")
	if not here:
		status = "Pending"
		message = _("Point the domain {0} to {1} at your registrar.").format(domain, own_host())
	elif not certified:
		status = "Error"
		message = _("The domain leads here; its certificate is not ready yet. Try again later.")
	else:
		status, message = "Active", ""
	# The network is slow: the row is taken only now, and left alone when its domain changed meanwhile.
	if frappe.db.get_value(PROFILE, name, "primary_domain", for_update=True) == domain:
		frappe.db.set_value(PROFILE, name, {"ssl_status": status, "dns_checked_on": now_datetime()})
	return status, message


@frappe.whitelist(methods=["POST"])
def check_shop_domain(shop: str) -> dict:
	"""Whether the shop's domain leads to this server with a valid certificate; the profile remembers the answer."""
	check_write()
	name = get_profile_doc(shop).name
	status, message = check_domain(name)
	doc = frappe.get_doc(PROFILE, name)
	return {
		"domain_state": domain_state_of(doc),
		"domain_checked_on": cstr(doc.get("dns_checked_on") or "") or None,
		"https": status == "Active",
		"message": message,
	}


def check_shop_domains() -> None:
	"""Nightly: every shop's domain is looked at again, so that the list tells what is true today."""
	if not shops.has_profiles():
		return
	for name in frappe.get_all(PROFILE, filters={"primary_domain": ["is", "set"]}, pluck="name"):
		try:
			check_domain(name)
		except Exception:
			frappe.db.rollback()
			frappe.log_error("The domain of a shop could not be checked", frappe.get_traceback())
		frappe.db.commit()
