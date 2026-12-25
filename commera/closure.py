# //// Neoffice — added file (no upstream equivalent)
"""Whether a shop is closed for now, read here by its pages, its API and its screens: its website is offline or in
maintenance, or its merchant closed it, alone (on its Website Profile) or with all the others (in the settings)."""

import frappe
from babel.dates import format_date, format_time
from frappe import _
from frappe.utils import cint, cstr, get_datetime, now_datetime

from commera import shop
from commera.webshop_catalog import takeover

CLOSED = "closed"  # the reason said to whoever meets a closed page (neo_storefront_access.get_closure)
PROFILE = "Website Profile"
# Off, the website shows nothing to a visitor. A reading without the field says nothing of it.
ONLINE_FIELDS = ("enabled", "website_online")
MAINTENANCE_FIELDS = ("maintenance_mode", "maintenance_message", "maintenance_ends")
# What closes a shop, the website first: a shop nobody reaches is not open, whatever its own switch says.
SITE_OFFLINE, SITE_MAINTENANCE, THIS_SHOP, EVERY_SHOP = (
	"site_offline",
	"site_maintenance",
	"shop",
	"every_shop",
)
OF_ITS_SITE = (SITE_OFFLINE, SITE_MAINTENANCE)
# The switch, the words a visitor reads, the hour the shop opens at by itself: of one shop, and of all of them at once.
OF_ONE = ("custom_shop_closed", "custom_shop_closed_message", "custom_shop_opens_on")
OF_ALL = ("custom_maintenance", "custom_maintenance_message", "custom_maintenance_ends")
OF_THE_OLD_SHOP = ("maintenance_webshop", "maintenance_message", "maintenance_end_time")
VEIL_OF_THE_OLD_SHOP = "maintenance_website"

# The pages that sell or tell what is sold, by their first word. The website, the account, an order, a quote and a payment
# stay open.
CLOSED_SEGMENTS = frozenset(
	{
		"cart",
		"checkout",  # the old shop's, with checkout-b2b, product-search and wishlist
		"checkout-b2b",
		"feeds",
		"index.md",
		"llms.txt",
		"llms-full.txt",
		"og-image",
		"og_image_render",
		"product-search",
		"products",
		"products.md",
		"quick-order",
		"storefront-cart",
		"wishlist",
	}
)
CLOSED_ACCOUNT_PAGES = ("account/wishlist", "account/catalogue")
# What sells beside the calls of a visitor (guest_gates.API_CLASSES): those of a signed-in customer.
CUSTOMER_METHODS = (
	"commera.api.payments.generate_quotation_for_cart",
	"commera.api.storefront.cart.adopt_cart",
	"commera.api.storefront.cart.adopt_checkout_cart",
	"commera.api.storefront.neo_loyalty_points.set_cart_points",
	"commera.api.storefront.products.notify_when_in_stock",
	"commera.api.storefront.reseller_catalogues.make_catalogue",
	"commera.api.storefront.reseller_catalogues.make_catalogue_again",
	"commera.api.storefront.reseller_catalogues.make_catalogue_feed",
	"commera.api.storefront.reseller_catalogues.preview_catalogue",
	"commera.api.storefront.reseller_catalogues.price_catalogue_examples",
	"commera.api.storefront.reseller_catalogues.read_catalogue_choice",
	"commera.api.storefront.reseller_catalogues.search_catalogue_products",
	"commera.api.storefront.wholesale.request_quote",
	"commera.api.storefront.wholesale.set_checkout_po_number",
	"commera.api.storefront.wishlist.add_to_wishlist",
	"commera.api.storefront.wishlist.get_wishlist",
	"commera.api.utils.get_stock_for_items",
	"commera.api.utils.notify_user_product",
	"commera.www.cart.checkout.refresh_checkout_cart",
)
# Those by which the old shop's pages order, whoever serves: what reads its prices is in guest_gates.OLD_SHOP_BUYING.
OLD_SHOP_METHODS = (
	"webshop.controllers.payment_handler.create_payment_request",
	"webshop.controllers.payment_handler.handle_direct_order",
	"webshop.templates.pages.checkout.start_cart_intent",
	"webshop.templates.payments.paypal.create_paypal_payment_request",
	"webshop.webshop.api.get_all_product_info",
	"webshop.webshop.doctype.wishlist.wishlist.add_to_wishlist",
	"webshop.webshop.shopping_cart.cart.apply_coupon_code",
	"webshop.webshop.shopping_cart.cart.apply_shipping_rule",
	"webshop.webshop.shopping_cart.cart.place_order",
	"webshop.webshop.shopping_cart.cart.request_for_quotation",
	"webshop.webshop.shopping_cart.offline_payment.place_offline_order",
	"webshop.webshop.utils.cart_helpers.get_order_summary_items",
	"webshop.webshop.utils.cart_helpers.update_cart",
	"webshop.webshop.utils.cross_sell.accept_offer",
	"webshop.webshop.utils.cross_sell.get_offers",
)


# Reading.


def get_place_of_all() -> tuple[str, tuple]:
	"""Where all the shops close at once: in the old shop's settings while it still serves (the takeover brings them,
	migration.get_shop_rules), in ours afterwards. Nothing else tells the two apart."""
	if takeover.is_serving():
		return "Webshop Settings", OF_THE_OLD_SHOP
	return "Commera Settings", OF_ALL


def get_kept_of_all() -> tuple:
	doctype, fields = get_place_of_all()
	settings = frappe.get_cached_doc(doctype)
	return tuple(settings.get(field) for field in fields)


def get_veil_of_the_old_shop() -> tuple:
	"""While it serves, the old shop may veil the whole website: another switch, that no hour ends."""
	if not takeover.is_serving():
		return (None, None, None)
	settings = frappe.get_cached_doc("Webshop Settings")
	return settings.get(VEIL_OF_THE_OLD_SHOP), settings.get(OF_THE_OLD_SHOP[1]), None


def are_all_closed() -> bool:
	return bool(cint(get_kept_of_all()[0]))


def get_kept_of_one(profile) -> tuple:
	"""The theme's map of the profiles does not carry our fields: they are then read on the record."""
	kept = [profile.get(field) for field in OF_ONE]
	if kept[0] is None and profile.get("name") and shop.has_profiles():
		kept = frappe.get_cached_value(PROFILE, profile.get("name"), OF_ONE) or kept
	return tuple(kept)


def find(profile=None, with_its_site: bool = True) -> dict | None:
	"""What closes the shop of `profile`, this request's unless told: `by`, `message`, `ends`. None: it is open. Without its
	site: the shop's own switch alone, which a website offline hides."""
	profile = profile or shop.get_profile() or {}
	# The old shop never asked whether its website was said online: it sells on until its merchant answers for it, before the
	# takeover (get_shops_sold_offline).
	asked = ONLINE_FIELDS[:1] if takeover.is_serving() else ONLINE_FIELDS
	offline = any(profile.get(field) is not None and not cint(profile.get(field)) for field in asked)
	# The server reads its own pages before the site goes online: Nora looks at the site she builds (the theme's flag).
	offline = offline and not frappe.local.flags.server_side_render
	for by, (closed, message, ends) in (
		(SITE_OFFLINE, (offline, None, None)),
		(SITE_MAINTENANCE, tuple(profile.get(field) for field in MAINTENANCE_FIELDS)),
		(SITE_MAINTENANCE, get_veil_of_the_old_shop()),
		(THIS_SHOP, get_kept_of_one(profile)),
		(EVERY_SHOP, get_kept_of_all()),
	):
		if by in OF_ITS_SITE and not with_its_site:
			continue
		# Past its hour a shop is open: its record says so a few minutes later (open_due_shops).
		if cint(closed) and not (ends and get_datetime(ends) <= now_datetime()):
			return frappe._dict(by=by, message=message or "", ends=ends)
	return None


def get_profile_of(stamp: str | None):
	"""The record of the shop a document was made in. One of the main shop names none."""
	name = stamp or shop.get_default_name()
	return frappe.get_cached_doc(PROFILE, name) if name and frappe.db.exists(PROFILE, name) else None


def is_shop_closed(stamp: str | None) -> bool:
	"""Asked of a document rather than of a visitor: a job that writes to a shopper is no request of any shop."""
	return find(get_profile_of(stamp)) is not None


def get_shops_sold_offline() -> list[dict]:
	"""The websites said offline whose former shop still sells: this shop would open closed on them, and nobody decided it.
	Their merchant puts each one online, or closes its shop, before the takeover (migration.check_ready)."""
	if not takeover.is_serving() or not shop.has_profiles():
		return []
	if not frappe.get_meta(PROFILE).has_field(ONLINE_FIELDS[1]):
		return []
	rows = frappe.get_all(
		PROFILE,
		filters={ONLINE_FIELDS[0]: 1, ONLINE_FIELDS[1]: 0},
		fields=["*"],
		order_by="is_default desc, title asc",
	)
	return [
		{"name": row.name, "title": row.title or row.name}
		for row in rows
		# A website that only presents leads nobody to a shop, unless it is the one that answers everywhere.
		if (cint(row.is_default) or row.get("site_kind") != "Showcase") and not find(row)
	]


def describe(profile=None, with_its_site: bool = True) -> dict | None:
	"""What closes a shop, for its merchant's screens. None: it is open."""
	found = find(profile, with_its_site)
	return (
		{"by": found.by, "message": found.message, "ends": cstr(found.ends or "") or None} if found else None
	)


def get_last_message(profile=None) -> str:
	"""The words of the last closing, offered again for the next one."""
	return cstr(get_kept_of_one(profile or {})[1] or get_kept_of_all()[1])


def is_closed() -> bool:
	"""Whether the shop is closed to whoever asks: the team goes on seeing the one it prepares."""
	return find() is not None and not is_team()


def is_team() -> bool:
	user = frappe.session.user
	return user != "Guest" and frappe.get_cached_value("User", user, "user_type") == "System User"


def get_words() -> dict:
	"""What the closed page says: the merchant's words and, when an hour was given, when the shop is back."""
	found = find() or frappe._dict()
	remaining = None
	if found.ends:
		remaining = max(int((get_datetime(found.ends) - now_datetime()).total_seconds()), 0)
	return {
		"message": found.message or _("Our shop is closed for the moment."),
		"ends": say_when(found.ends) if remaining else None,
		"retry_after": remaining or 3600,
		# Nobody walks to a website that is closed too.
		"site_is_open": found.by in (THIS_SHOP, EVERY_SHOP),
	}


def say_when(moment) -> str:
	"""« 2 janvier 2027, 08:00 », in the words of whoever reads."""
	# Read here: it opens the themes, which read this module.
	from commera.webshop_catalog.quantities import get_reader_locale

	locale, moment = get_reader_locale(), get_datetime(moment)
	return f"{format_date(moment, 'long', locale=locale)}, {format_time(moment, 'short', locale=locale)}"


def closes(page: str) -> bool:
	"""Whether a page of the shop, its address without language nor slashes around it, shuts with it."""
	page = page.lower()
	return page.split("/", 1)[0] in CLOSED_SEGMENTS or page.startswith(CLOSED_ACCOUNT_PAGES)


# Writing.


def close(name: str | None, message: str, ends=None) -> None:
	"""One shop, or every shop at once. Plain fields: nothing of the rest of a record stands between a shop and the person
	who closes it."""
	write(name, (1, message, ends))


def open_again(name: str | None) -> None:
	"""One shop that opens while all of them are closed leaves the others as they are."""
	_closed, message, ends = get_kept_of_all()
	all_closed = are_all_closed()
	if name and all_closed:
		for other in frappe.get_all(PROFILE, {"name": ("!=", name), OF_ONE[0]: 0}, pluck="name"):
			write(other, (1, message, ends))
	if name is None or all_closed:
		write(None, (0, message, None))
	names = [name] if name else []
	if not name and shop.has_profiles():
		names = frappe.get_all(PROFILE, {OF_ONE[0]: 1}, pluck="name")
	for each in names:
		write(each, (0, frappe.db.get_value(PROFILE, each, OF_ONE[1]), None))


def write(name: str | None, values: tuple) -> None:
	if name:
		frappe.db.set_value(PROFILE, name, dict(zip(OF_ONE, values, strict=True)))
	else:
		doctype, fields = get_place_of_all()
		for field, value in zip(fields, values, strict=True):
			frappe.db.set_single_value(doctype, field, value)
		frappe.clear_document_cache(doctype, doctype)
	takeover.change_shop()


def lift_the_veil_of_the_old_shop() -> None:
	if cint(get_veil_of_the_old_shop()[0]):
		frappe.db.set_single_value("Webshop Settings", VEIL_OF_THE_OLD_SHOP, 0)
		frappe.clear_document_cache("Webshop Settings", "Webshop Settings")
		takeover.change_shop()


def open_due_shops() -> None:
	"""Every five minutes: the record of a shop whose hour has come says it is open. Its visitors did not wait for it."""
	now = now_datetime()
	closed, message, ends = get_kept_of_all()
	if cint(closed) and ends and get_datetime(ends) <= now:
		write(None, (0, message, None))
	if not shop.has_profiles() or not frappe.get_meta(PROFILE).has_field(OF_ONE[0]):
		return
	# « is set » too: a shop closed with no hour would read as due (an empty date counts as the year 1).
	is_due = [[OF_ONE[0], "=", 1], [OF_ONE[2], "is", "set"], [OF_ONE[2], "<=", now]]
	for name in frappe.get_all(PROFILE, filters=is_due, pluck="name"):
		# Asked again under the lock of the row: a shop closed anew since the list was read keeps its new hour.
		if frappe.db.get_value(PROFILE, [["name", "=", name], *is_due], "name", for_update=True):
			write(name, (0, frappe.db.get_value(PROFILE, name, OF_ONE[1]), None))
