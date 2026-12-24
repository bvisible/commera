# //// Neoffice — added file (no upstream equivalent)
"""The shop of a request: one ERP holds several, one per Website Profile, which the Neoffice theme reads from the
domain. Without the theme or without a profile, every answer here is that of the one shop there is."""

import frappe
from frappe import _
from frappe.utils import cint, get_datetime, now_datetime
from frappe.utils.data import get_url as get_site_url

PAGE = "Style Attribute Variant"
LISTING = "Commera Shop Listing"
# Our fields on the Website Profile, made by webshop_catalog/fields.py.
ONLY_LISTED_FIELD = "custom_only_listed_products"
LOGIN_FIELD = "custom_login_required"
NEW_ACCOUNT_FIELD = "custom_new_account_group"
BUYING_FIELD = "custom_buying_mode"
# How one buys in a shop, by the words of its Select. A shop that never chose sells online.
ONLINE, QUOTE, CATALOGUE = "online", "quote", "catalogue"
BUYING_OPTIONS = {"Online": ONLINE, "Quote requests": QUOTE, "Catalogue only": CATALOGUE}
# The theme stamps the shop of a web cart and of its order in this field.
STAMP_FIELD = "neo_website_profile"


def get_profile() -> dict | None:
	return getattr(frappe.local, "website_profile_doc", None)


def get_shop() -> str:
	"""The name of this request's shop, or "" for the main site, which keys nothing differently."""
	profile = get_profile()
	if not profile or cint(profile.get("is_default")):
		return ""
	return profile.get("name") or ""


def has_profiles() -> bool:
	return bool(frappe.db.exists("DocType", "Website Profile", cache=True))


def get_default_name() -> str:
	if not has_profiles():
		return ""
	return frappe.db.get_value("Website Profile", {"is_default": 1}, "name", cache=True) or ""


def get_shop_of(stamp: str | None) -> str:
	"""The shop a document was made in, said as get_shop() says it."""
	return "" if not stamp or stamp == get_default_name() else stamp


def get_cache_suffix() -> str:
	"""Appended to the key of what the shop caches: a domain never serves the pages or answers of another."""
	shop = get_shop()
	return f"~s:{shop}" if shop else ""


def has_own_home() -> bool:
	profile = get_profile()
	return bool(profile and profile.get("home_route"))


def get_home_preview() -> str | None:
	"""Builder's screenshot of this shop's own home page: a Builder page of no theme, which builder_themes/pages.py,
	get_home_page_preview does not know."""
	from commera.builder_themes.pages import BUILDER_PLACEHOLDER_PREVIEW

	page = get_profile().get("home_page")
	preview = page and frappe.db.get_value("Builder Page", page, "preview")
	return preview if preview and preview != BUILDER_PLACEHOLDER_PREVIEW else None


def is_business_only() -> bool:
	profile = get_profile()
	return bool(profile and cint(profile.get("b2b_only")))


def refuses_visitor_orders() -> bool:
	"""A shop for businesses shows a visitor its catalogue and takes no order from him."""
	return is_business_only() and frappe.session.user == "Guest"


def refuse_free_signup() -> None:
	"""A shop for businesses opens its accounts on request: a visitor does not sign himself up there."""
	if refuses_visitor_orders():
		frappe.throw(_("This shop is reserved for approved business accounts."), frappe.PermissionError)


def admits(user: str) -> bool:
	"""Whether the sign-in of this request's shop lets the account in: the theme's own rule, the one place that says it."""
	try:
		from neoffice_theme.website_profiles import check_website_profile_login
	except ImportError:
		return True
	try:
		check_website_profile_login(frappe._dict(user=user))
	except frappe.AuthenticationError:
		frappe.clear_last_message()
		return False
	return True


def close_refused_session() -> None:
	"""before_request: an account a shop for businesses would not sign in keeps no session there. The theme asks at the
	sign-in alone: an account whose approval was taken back, or signed in before the shop was reserved, went on reading
	the catalogue and its prices. It becomes a visitor, who finds the wall and the request of an account."""
	user = frappe.session.user
	if user == "Guest" or not is_business_only() or admits(user):
		return
	form = frappe.local.form_dict
	frappe.local.login_manager.logout()
	# A page is read by a GET, which frappe rolls back: the session would be there again at the next one.
	frappe.db.commit()  # nosemgrep: frappe-manual-commit
	frappe.set_user("Guest")
	frappe.local.form_dict = form  # set_user empties it, and the call still needs what it was sent


def get_own_rule(fieldname: str):
	"""A choice of this request's shop kept in a field of ours, which the theme's map of the profiles does not carry."""
	profile = get_profile()
	if not profile:
		return None
	value = profile.get(fieldname)
	if value is None and has_profiles() and frappe.get_meta("Website Profile").has_field(fieldname):
		value = frappe.db.get_value("Website Profile", profile.get("name"), fieldname, cache=True)
	return value


def requires_sign_in() -> bool:
	return bool(cint(get_own_rule(LOGIN_FIELD)))


def get_buying_mode() -> str:
	return BUYING_OPTIONS.get(get_own_rule(BUYING_FIELD), ONLINE)


def get_new_account_group() -> str | None:
	"""The group a customer who opens an account here joins. A shop for businesses admits by the group: it gives one
	when it approves a request, never to who signs up."""
	profile = get_profile()
	if not profile or is_business_only():
		return None
	# The theme's own `default_customer_group` is offered to a business on approval, in any shop: never to a visitor.
	group = get_own_rule(NEW_ACCOUNT_FIELD)
	return group if group and frappe.db.get_value("Customer Group", group, "is_group") == 0 else None


def is_maintenance_over(profile) -> bool:
	"""Whether the hour a closed shop opens again at has come. The theme writes it on its record a few minutes later."""
	ends = profile.get("maintenance_ends")
	return bool(cint(profile.get("maintenance_mode")) and ends and get_datetime(ends) <= now_datetime())


def is_closed_for_now(profile) -> bool:
	return bool(cint(profile.get("maintenance_mode"))) and not is_maintenance_over(profile)


def is_in_maintenance() -> bool:
	profile = get_profile()
	return bool(profile and is_closed_for_now(profile))


def get_maintenance_message() -> str:
	return (get_profile() or {}).get("maintenance_message") or ""


def get_maintenance_end():
	return (get_profile() or {}).get("maintenance_ends")


def sees_through_maintenance() -> bool:
	"""The staff preview their closed site, as the page resolver of the frappe fork lets them."""
	user = frappe.session.user
	return user != "Guest" and frappe.get_cached_value("User", user, "user_type") == "System User"


def is_page_closed(route_path: str) -> bool:
	"""A page frappe answers with a closed page of its own, so none may come from a cache: maintenance, and the
	home of a site that is offline."""
	profile = get_profile()
	if not profile:
		return False
	if is_in_maintenance():
		return True
	return (
		"website_online" in profile and not cint(profile.get("website_online")) and not route_path.strip("/")
	)


# The catalogue of a shop: the pages listed for it, and those listed for no shop unless it sells only its own.


def get_listing_scope() -> tuple[str, int] | None:
	"""(shop, sells only its own) when this request's shop narrows the catalogue; None when it sells everything."""
	profile = get_profile()
	if not profile or not frappe.db.exists("DocType", LISTING, cache=True):
		return None
	name = profile.get("name")
	only_listed = cint(get_own_rule(ONLY_LISTED_FIELD))
	if not only_listed and not frappe.get_all(LISTING, limit=1, pluck="name"):
		return None
	return name, only_listed


def page_condition(page):
	"""The condition on the product page table `page` for this request's shop, or None when none applies."""
	from frappe.query_builder import DocType
	from pypika.terms import ExistsCriterion, ValueWrapper

	if not (scope := get_listing_scope()):
		return None
	name, only_listed = scope
	listing = DocType(LISTING)
	rows = (
		frappe.qb.from_(listing)
		.select(ValueWrapper(1))
		.where((listing.parent == page.name) & (listing.parenttype == PAGE))
	)
	listed_here = ExistsCriterion(rows.where(listing.shop == name))
	if only_listed:
		return listed_here
	return listed_here | ExistsCriterion(rows).negate()


def sold_pages(names: list) -> list:
	"""Those of `names` this request's shop sells, in their order."""
	from frappe.query_builder import DocType

	names = list(names)
	page = DocType(PAGE)
	if not names or (condition := page_condition(page)) is None:
		return names
	sold = set(
		frappe.qb.from_(page).select(page.name).where(page.name.isin(names) & condition).run(pluck=True)
	)
	return [name for name in names if name in sold]


def sells_page(name: str) -> bool:
	return bool(sold_pages([name]))


def sells_route(route: str) -> bool:
	name = frappe.db.get_value(PAGE, {"route": route}, "name")
	return bool(name) and sells_page(name)


def get_unsold_pages() -> list:
	"""The pages this request's shop does not sell, for a read that takes plain filters."""
	from frappe.query_builder import DocType

	page = DocType(PAGE)
	if (condition := page_condition(page)) is None:
		return []
	return frappe.qb.from_(page).select(page.name).where(condition.negate()).run(pluck=True)


def leave_out_unsold(filters: dict) -> dict:
	"""`filters` of a read of product pages, without those this request's shop does not sell."""
	unsold = get_unsold_pages()
	return {**filters, "name": ["not in", unsold]} if unsold else filters


def get_unsold_items(item_codes) -> set:
	"""The items every page of which is another shop's. An item no page sells cannot be listed, so none refuses it."""
	codes = [code for code in set(item_codes) if code]
	if not codes or not get_listing_scope():
		return set()
	rows = frappe.get_all(
		"Color Size Item",
		filters={"item_code": ["in", codes], "parenttype": PAGE},
		fields=["item_code", "parent"],
	)
	sold = set(sold_pages([row.parent for row in rows]))
	pages = {}
	for row in rows:
		pages.setdefault(row.item_code, set()).add(row.parent)
	return {code for code, named in pages.items() if not named & sold}


def refuse_unsold(item_codes, message: str | None = None) -> None:
	"""`message` takes the products the shop does not sell."""
	if not (unsold := get_unsold_items(item_codes)):
		return
	from commera.cart_prices import describe_items

	frappe.throw(
		(message or _("{0} is not sold in this shop.")).format(describe_items(unsold)),
		title=_("Not Available"),
	)


# Its prices and its cart.


def get_price_list() -> str | None:
	"""The price list of this request's shop. The main site keeps the lists of Commera Settings."""
	return (get_profile() or {}).get("price_list") or None if get_shop() else None


def get_price_list_of(stamp: str | None) -> str | None:
	if not (shop := get_shop_of(stamp)) or not has_profiles():
		return None
	return frappe.db.get_value("Website Profile", shop, "price_list", cache=True) or None


def narrows_catalog() -> bool:
	"""The search index holds the whole catalogue at the main site's prices: this shop cannot use it."""
	return get_listing_scope() is not None or bool(get_price_list())


def get_cart_stamps() -> list:
	"""The or-filters that keep a cart lookup to this request's shop: one open cart per shopper and per shop."""
	if not get_profile() or not frappe.get_meta("Quotation").has_field(STAMP_FIELD):
		return []
	if name := get_shop():
		return [[STAMP_FIELD, "=", name]]
	stamps = [[STAMP_FIELD, "is", "not set"]]
	if default := get_default_name():
		stamps.append([STAMP_FIELD, "=", default])
	return stamps


def get_stamp(doctype: str, name: str | None) -> str | None:
	"""The shop a document was made in, as the theme stamped it."""
	if not name or not frappe.get_meta(doctype).has_field(STAMP_FIELD):
		return None
	return frappe.db.get_value(doctype, name, STAMP_FIELD)


def set_shop(doc) -> None:
	"""Writes this request's shop on a document of the shop that is no web cart, as the theme does on a cart: its
	e-mails, its prices and who may order it are then those of the shop it was made in."""
	profile = get_profile()
	if profile and doc.meta.has_field(STAMP_FIELD):
		doc.set(STAMP_FIELD, profile.get("name"))


def get_order_filters(name: str | None) -> list:
	"""The filter that keeps a list of sales orders to the shop `name`; the main shop's orders name it or none."""
	return get_document_filters("Sales Order", name)


def get_document_filters(doctype: str, name: str | None) -> list:
	"""get_order_filters, for any document the theme stamps with its shop."""
	if not name or not frappe.get_meta(doctype).has_field(STAMP_FIELD):
		return []
	from frappe.query_builder import DocType
	from frappe.query_builder.functions import IfNull

	stamp = IfNull(DocType(doctype)[STAMP_FIELD], "")
	return [stamp.isin(["", name]) if name == get_default_name() else stamp == name]


def get_reseller_groups(stamp: str | None) -> set:
	"""The customer groups a shop for businesses admits: the shop of `stamp`, else this request's."""
	profile = get_profile() or {}
	name = stamp or profile.get("name")
	if name and name == profile.get("name"):
		return set(profile.get("allowed_customer_groups") or []) if cint(profile.get("b2b_only")) else set()
	if not name or not has_profiles() or not cint(frappe.db.get_value("Website Profile", name, "b2b_only")):
		return set()
	filters = {"parent": name, "parenttype": "Website Profile"}
	return set(frappe.get_all("Website Profile Customer Group", filters=filters, pluck="customer_group"))


# Its address.


def get_origin(stamp: str | None = None) -> str:
	"""https://<domain> of the shop of `stamp`, else of this request's; "" for the main site, whose links stay."""
	shop = get_shop_of(stamp) if stamp else get_shop()
	if not shop:
		return ""
	profile = get_profile()
	if profile and profile.get("name") == shop:
		domain = profile.get("primary_domain")
	elif not has_profiles():
		return ""
	else:
		domain = frappe.db.get_value("Website Profile", shop, "primary_domain", cache=True)
	domain = (domain or "").strip().rstrip("/")
	if not domain:
		return ""
	return domain if "://" in domain else f"https://{domain}"


def use_shop_address() -> None:
	"""Every link built while a shop's request is answered carries its domain, not the site's host_name: the
	canonical, the sitemap, the feeds and the return from a payment, where the buyer's session is."""
	if origin := get_origin():
		frappe.local.conf = frappe._dict(frappe.local.conf, host_name=origin)


def get_url(path: str, stamp: str | None) -> str:
	"""A link of an e-mail about a document made in the shop of `stamp`, written from no request of that shop."""
	origin = get_origin(stamp) if stamp else ""
	return f"{origin}{path}" if origin and path.startswith("/") else get_site_url(path)


def rewrite_robots(context) -> None:
	"""//// Neoffice — update_website_context: the robots.txt Commera wrote names the main site's sitemap; a shop
	that has no robots.txt of its own names its own."""
	import re

	from commera.migrate import ROBOTS_MARKER

	robots = context.get("robots_txt")
	if robots and ROBOTS_MARKER in robots and (origin := get_origin()):
		context.robots_txt = re.sub(
			r"(?m)^(Sitemap: |# llms\.txt: )https?://[^/\s]+", rf"\g<1>{origin}", robots
		)
