# //// Neoffice — added file (no upstream equivalent)
"""M1 to M6 of the webshop migration: each step reruns and rolls back.
Run: `bench --site <site> execute commera.webshop_catalog.migration.run_and_print`."""

import json
import re
import unicodedata
from urllib.parse import quote, urlencode

import erpnext
import frappe
from frappe import _
from frappe.utils import cint, cstr, flt, now
from frappe.website.utils import cleanup_page_name

from commera import guest_gates, indexnow, merchant_feed_rules, old_addresses  # //// Neoffice
from commera.api.admin.imports import publish_drafts
from commera.closure import OF_ALL, get_shops_sold_offline  # //// Neoffice
from commera.commera_b2b import terms  # //// Neoffice
from commera.commera_ecommerce.doctype.bulk_publish_variants.bulk_publish_variants import publish_variants
from commera.commera_ecommerce.doctype.commera_menu.commera_menu import (
	create_entry,
	create_menu,
)
from commera.commera_ecommerce.doctype.commera_settings.commera_settings import create_configurator_log
from commera.commera_ecommerce.doctype.product_review.product_review import write_variant_rating
from commera.commera_loyalty import card_price  # //// Neoffice — see undo_settings
from commera.core import (
	COD_PAYMENT_MODE,  # //// Neoffice — upstream's commera.api.payments no longer re-exports it
)
from commera.doctype_owner import is_doctype_loadable
from commera.erpnext_import import JOB_ID, check_import_settings, import_items, plan_products, status_key
from commera.localization.languages import (
	StorefrontLanguages,  # //// Neoffice — the feeds of the other languages
)
from commera.order_access import NOT_A_PLACEHOLDER
from commera.orders.return_requests import add_first_reasons  # //// Neoffice
from commera.orders.status import get_fulfilment_status  # //// Neoffice — moved out of commera.utils upstream
from commera.product_collections import add_category_collection, add_collection_products
from commera.product_options import VARIANT_OPTION_VALUE  # //// Neoffice — see prune_sizes
from commera.refunds import is_closed_by_credit_note  # //// Neoffice — as status.py counts
from commera.sdk import STORE_ORDER_TYPE

# //// Neoffice — the "shipping" step.
from commera.shipping import collected, free_delivery
from commera.shipping.pricing import clear_enabled_services
from commera.shipping.rule_services import create_missing_rule_services, fill_empty_texts
from commera.storefront_cache import bump_catalog, bump_theme
from commera.utils import DEFAULT_PAGE_SIZE, PAGE_SIZE_OPTIONS, get_store_company

# //// Neoffice — website_items: what a Website Item says on its own (fill_from_variants).
from commera.webshop_catalog import (
	carriers,  # //// Neoffice — see run_categories
	category_groups,
	coupons,
	cross_offers,
	custom_facets,  # //// Neoffice — see get_old_filters_text
	filter_layout,  # //// Neoffice — see get_shop_rules
	former_notices,  # //// Neoffice — the e-mails the site wrote for the orders of its former shop
	former_orders,  # //// Neoffice — see run_orders
	former_shop,  # //// Neoffice — see run_settings
	left_behind,  # //// Neoffice — see run
	listing,
	lots,  # //// Neoffice — see remove_documents
	missing_products,  # //// Neoffice — see run_steps
	option_rows,  # //// Neoffice — see note_option_rows
	payment_methods,
	preflight,
	ranking,
	shop_listing,  # //// Neoffice — see run_steps
	shop_sheet,
	slug,
	stock_display,
	takeover,  # //// Neoffice — see run_steps
	trust,
	website_items,
)
from commera.webshop_catalog.category_repair import repair_item_groups  # //// Neoffice

# //// Neoffice — "shipping": the shop's Shipping Rules become its delivery options; "payments": its ways to pay.
STEPS = (
	"settings",
	"shipping",
	"payments",
	"products",
	"categories",
	"pages",
	"publication",
	"redirects",
	"orders",
	"reviews",
	"codes",
)
THEME_SETTINGS = "Commera Standard Settings"
CARD_SETTINGS = "Commera Gift Card Settings"
POINTS_SETTINGS = "Commera Loyalty Settings"
SHOP_COLLECTION = "Item Collection"
CATEGORIES_URL = f"/{listing.CATEGORIES_PATH}"
# The journal has a record of its own, one a site: kept in Commera Settings, it changed their date at each product saved.
JOURNAL, RECORD = "Commera Takeover Journal", "Former shop"
# //// Neoffice — the Website Items the publication ticked: see get_offline_sheets.
SHEETS_PUT_ONLINE = "sheets_put_online"
# Those a takeover that stopped gave back to the former shop: its next try puts them online again.
SHEETS_GIVEN_BACK = "sheets_given_back"
FOLLOW_FLAG = "commera_follow"  # set while a page is rebuilt from its Website Item: the page then mirrors it
MENU_TITLE = "Webshop categories"
MAX_MENU_DEPTH = 3
PAGE = "Style Attribute Variant"
COLLECTION = "Commera Collection"
CONFIGURATOR = "Style Attribute Configurator"
IMAGE = "Website Slideshow Item"
TRUST = "Commera Trust Item"
# //// Neoffice — the words of the old shop's `default_product_sort` in Commera Settings' `custom_default_sort`; the two
# //// others of the old shop (relevance, rating) have no place in Commera's lists and are said in the report.
SORT_OPTIONS = {
	"new_arrivals": "New arrivals",
	"price_low_to_high": "Price, low to high",
	"price_high_to_low": "Price, high to low",
}
OWN_FILTERS = ("item_group", "brand")  # //// Neoffice — see get_settings_not_carried
ANALYTICS_SETTINGS = "Analytics Settings"
TRACKING_SCRIPT = "Custom Tracking Script"
WEBSHOP_TRUST = "Webshop Trust Item"
PRODUCT_TRACKED = (CONFIGURATOR, PAGE, "Commera Collection", "Collection Product")
CATEGORY_TRACKED = ("Commera Collection", "Collection Product", "Commera Menu")
WEBSHOP_FIELDS = (
	"web_item_name",
	"seo_title",
	"seo_description",
	"description",
	"website_image",
	"slideshow",
	"short_description",
	"web_long_description",
	"website_content",
	"on_backorder",
	"neoffice_video_url",
	"ranking",
	"website_image_alt",
	"image_focus",
	"neo_collection",
	"route",
)
# Where the journal keeps the old values of each doctype it changes.
OLD_VALUES = {
	PAGE: "fields",
	"Item": "items",  # //// Neoffice — older journals only: nothing of the shop is written on an Item any more
	IMAGE: "image_alts",
	"Website Item": "website_items",
	"Site Menu": "menu_entries",  # //// Neoffice — a product entry of a menu changes its value, undone with the rest
	"Website Menu Item": "menu_links",  # //// Neoffice — the shop entry of a header, see convert_listing_links
}
# //// Neoffice — of these, what the former shop reads too: the way back gives them back first (way_back.switch).
SHARED_WITH_THE_FORMER_SHOP = ("Item", "Website Item", "Site Menu", "Website Menu Item")
CHILD_TABLES = {
	"videos": "Website Item Video",
	"tabs": "Website Item Tabbed Section",
	"offers": "Website Offer",
	"recommended_items": "Recommended Items",
	"website_item_groups": "Website Item Group",
	"website_specifications": "Item Website Specification",
}


def get_active_journal() -> dict | None:
	"""The journal of the run in progress, so the importer's hook writes to the same one."""
	return getattr(frappe.local, "webshop_migration_journal", None)


def get_journal(for_update: bool = False) -> dict:
	raw = frappe.db.get_value(JOURNAL, RECORD, "journal", for_update=for_update) if has_journal() else None
	return frappe.parse_json(raw) if raw else {}


def save_journal(journal: dict):
	if not has_journal():
		return
	if not frappe.db.exists(JOURNAL, RECORD):
		record = frappe.get_doc({"doctype": JOURNAL, "name": RECORD})
		record.insert(ignore_permissions=True, ignore_if_duplicate=True)
	written = frappe.as_json(journal)
	frappe.db.set_value(JOURNAL, RECORD, "journal", written)
	if lots.is_on() and journal is get_active_journal():
		frappe.db.after_commit.add(lambda: note_the_last_save(written))


def note_the_last_save(written: str) -> None:
	"""What a takeover comes back to (play). Its own words, not the base's: a Website Item saved meanwhile writes there a copy
	older than the last lots (follow.py)."""
	frappe.local.webshop_migration_saved = written


def come_back_to_the_last_save(journal: dict) -> str:
	frappe.db.rollback()
	written = frappe.local.webshop_migration_saved
	journal.clear()
	journal.update(frappe.parse_json(written))
	return written


def has_journal() -> bool:
	"""Not between the update of the code and the migrate that makes its type."""
	return bool(frappe.db.exists("DocType", JOURNAL))


class Tracker:
	"""Notes in the journal the documents a step creates, to remove them again."""

	def __init__(self, journal: dict, step: str, doctypes):
		self.created = journal.setdefault(step, {}).setdefault("created", {})
		self.doctypes = doctypes

	def __enter__(self):
		self.before = {doctype: self.get_names(doctype) for doctype in self.doctypes}
		self.around = getattr(frappe.local, "webshop_migration_tracker", None)
		frappe.local.webshop_migration_tracker = self
		return self

	def __exit__(self, *_exc):
		frappe.local.webshop_migration_tracker = self.around
		self.note()

	def note(self):
		for doctype in self.doctypes:
			new = self.get_names(doctype) - self.before[doctype]
			self.created[doctype] = sorted(set(self.created.get(doctype, [])) | new)

	@staticmethod
	def get_names(doctype: str) -> set:
		return set(frappe.get_all(doctype, pluck="name", limit_page_length=0))


def check_ready():
	if not preflight.is_webshop_installed():
		frappe.throw(_("This site has no webshop to migrate."))
	if shops := get_shops_sold_offline():
		frappe.throw(
			_(
				"{0}: this website is offline and its former shop still sells. Put the website online, or close its shop, then bring your shop over."
			).format(", ".join(row["title"] for row in shops))
		)


def run(steps=None) -> dict:
	"""Run the steps (all, in order) and answer what each did; each step is saved before the next."""
	from commera.webshop_catalog import follow, way_back

	check_ready()
	with way_back.one_at_a_time(way_back.TAKEOVER_PATIENCE):
		frappe.db.commit()  # nosemgrep: frappe-manual-commit  # to read what the one it waited for has saved
		if steps and takeover.get_progress() in (takeover.STOPPED, takeover.RUNNING):
			# It stopped, or was killed. The former shop has back what some steps changed: alone, the others would open without it.
			raise ValueError("A takeover that stopped is played again whole, not by its steps.")
		way_back.make_way_for_a_takeover()
		try:
			with lots.by_lots():  # //// Neoffice — saved, and told to the search, by lots
				report = run_steps(steps)
		except Exception:
			frappe.db.rollback()
			way_back.leave_it_selling()
			frappe.db.commit()  # nosemgrep: frappe-manual-commit  # what the former shop reads is its own again
			raise
	follow.follow_what_was_left()  # //// Neoffice — the products saved in the former shop meanwhile
	return report


def run_steps(steps=None, codes=None) -> dict:
	"""The steps for every published product, or only the named ones: what a Website Item that changes runs. None when the shop
	was moved while a product was followed: nothing of it is kept."""
	from commera.webshop_catalog import follow, way_back

	opens = codes is None and (not steps or "publication" in steps)  # //// Neoffice
	# //// Neoffice — held: a product being followed saves the journal before this, or finds that the shop has moved.
	report, state = {}, takeover.get_progress(for_update=opens)
	journal = frappe.local.webshop_migration_journal = get_journal(for_update=opens)
	note_the_last_save(frappe.as_json(journal))
	if opens:
		takeover.mark_start(journal)  # //// Neoffice — the shop stays closed until its products are there
		frappe.db.commit()  # nosemgrep: frappe-manual-commit  # a first step played again would undo it (play)
		if not steps:
			follow.forget_what_was_left()  # //// Neoffice — saved before this: read below, with all the others
	try:
		if codes is None:
			repair_item_groups()  # //// Neoffice — a damaged tree hides the merchant's categories
		included, left_out = get_included_products(codes)
		for step in STEPS:
			if steps and step not in steps:
				continue
			has_moved = False
			try:
				report[step] = play(step, journal, included, left_out)
			finally:
				# //// Neoffice — a takeover or a way back began since this product was read: the journal is theirs.
				if has_moved := codes is not None and takeover.has_moved_since(state):
					frappe.db.rollback()
				else:
					save_journal(journal)
					lots.save()  # a step is a checkpoint
			if has_moved:
				return None
		if opens:  # //// Neoffice
			if missing := find_what_is_missing(steps, included, report):
				missing_products.note(missing)  # Home says why
			elif takeover.mark_end():
				report["notices"] = former_notices.stop(journal)
				payment_methods.draw_wallee_in_the_page(journal)
				save_journal(journal)
				takeover.change_shop()
			way_back.leave_it_selling()  # unless this one opens
		if codes is None:
			# //// Neoffice — Home says it to the merchant until it is settled. Saved with the opening: what follows may fail.
			left_behind.keep(report)
			frappe.db.commit()  # nosemgrep: frappe-manual-commit  # one shop or the other, on what the steps saved
	finally:
		frappe.local.webshop_migration_journal = None
	# //// Neoffice — several shops: the pages take the shops of their Website Items.
	if codes:
		shop_listing.sync_products(codes)
	else:
		shop_listing.backfill()
	clear_sitemaps()
	return report


def play(step: str, journal: dict, included: list[dict], left_out: dict) -> dict:
	"""One step. During a takeover, what the server refuses for a while (a full queue, a row held by another) costs no product:
	what is not saved is undone, and the step played again from there. Saved work in between starts the count anew."""
	# //// Neoffice — added function: a product refused so was missing from a shop that opened all the same.
	times, last = 0, None
	while True:
		try:
			if step == "categories":
				# Two runs at once made the menu twice. The commit first: this step then reads the categories and the menu that
				# the run before it saved.
				frappe.db.commit()  # nosemgrep: frappe-manual-commit  # the step before is saved already
				category_groups.make_one_at_a_time()
			return RUNNERS[step](journal, included, left_out)
		except Exception as error:
			if not lots.is_on() or not lots.passes(error):
				raise
			saved = come_back_to_the_last_save(journal)
			times, last = times + 1 if saved == last else 1, saved
			lots.wait_to_play_again(error, times)


def find_what_is_missing(steps, included: list[dict], report: dict) -> list[dict]:
	"""Only a takeover that would open the shop now is asked, and one played whole: some steps alone record no address."""
	# //// Neoffice — added function, see missing_products.py.
	if steps or takeover.get_progress() != takeover.RUNNING:
		return []
	return missing_products.find(included, report.get("products", {}).get("refused", {}))


def clear_sitemaps():
	"""The webshop caches its sitemaps; they read each Website Item's address, which may just have changed."""
	try:
		from webshop.webshop.seo.sitemaps import clear_caches
	except ImportError:
		return
	clear_caches()


def get_included_products(codes=None) -> tuple[list[dict], dict]:
	"""The products to migrate (only the named ones when `codes` is given), and the blockers of those left out
	(price on request lifts one blocker)."""
	rows = preflight.get_published_website_items()
	if codes is not None:
		family = set(codes) | set(
			frappe.get_all("Item", filters={"variant_of": ["in", list(codes)]}, pluck="name")
		)
		rows = [row for row in rows if row.item_code in family]
	if not rows:
		return [], {}
	groups, _sizes = preflight.get_checked_groups(rows, with_warnings=False)
	included, left_out = [], {}
	for group in groups:
		blockers = set(group["blockers"])
		if not blockers or blockers == {"no_public_price"}:
			included.append(group)
		else:
			left_out[group["product"]] = sorted(blockers)
	return included, left_out


def keep_catalogue_only(webshop):
	"""A shop that shows its products with the purchase off stays one, until its merchant chooses how one buys there."""
	off = webshop.get("enabled") is not None and not cint(webshop.get("enabled"))
	catalogue = off and frappe.db.exists("Website Item", {"published": 1})
	frappe.db.set_default(guest_gates.PURCHASE_OFF, 1 if catalogue else 0)


def run_settings(journal, included, left_out) -> dict:
	webshop = get_webshop_settings()
	# The old shop's choices come over once: a field Commera had at the end of that run is the merchant's since, even
	# empty. A run of before this list left "settings" alone: held to have seen them all, unless it never ended.
	settings_fields = [field.fieldname for field in frappe.get_meta("Commera Settings").fields]
	is_unfinished = takeover.get_progress() in (takeover.RUNNING, takeover.STOPPED)
	if "settings" in journal and "settings_seen" not in journal and not is_unfinished:
		journal["settings_seen"] = settings_fields
	seen = journal.setdefault("settings_seen", [])
	is_first = not seen
	wanted = {
		"company": webshop.get("company") or frappe.defaults.get_global_default("company"),
		"sale_price_list": webshop.get("price_list"),
		"default_price_list": webshop.get("compare_at_price_list") or webshop.get("price_list"),
		"ecommerce_warehouse": get_shop_warehouse(included),
		"search_supplier_references": cint(webshop.get("search_supplier_references")),
	}
	if cint(webshop.get("allow_items_not_in_stock")):
		wanted["custom_allow_items_not_in_stock"] = 1
	wanted["custom_infinite_scroll"] = cint(webshop.get("enable_infinite_scroll"))
	# The old shop ticked "In stock" by itself only where it showed that filter.
	if cint(webshop.get("enable_stock_filter")) and cint(webshop.get("stock_filter_default_checked")):
		wanted["custom_in_stock_by_default"] = 1
	wanted["custom_delivery_delay"] = webshop.get("delivery_delay")
	wanted["custom_return_days"] = webshop.get("return_days")
	wanted["return_period"] = cint(
		webshop.get("return_days")
	)  # //// Neoffice — the period a request is held to
	if is_first:
		keep_catalogue_only(webshop)  # //// Neoffice
	wanted["custom_promise_note"] = webshop.get("promise_note")
	wanted["custom_checkout_terms"] = webshop.get("checkout_cgv")  # //// Neoffice
	wanted[listing.CATEGORIES_SLIDESHOW_FIELD] = webshop.get("slideshow")
	wanted.update(get_shop_rules(webshop))  # //// Neoffice — guest purchase, prices, maintenance, lists
	if frappe.db.exists("Website Item", {"published": 1}) and keeps_the_old_doors(webshop):
		# Commera starts private: open at the switch, for whom the old shop was (//// Neoffice — its rules come with it).
		wanted["storefront_published"] = 1
	saved = journal.setdefault("settings", {})
	done = {}
	for fieldname, value in wanted.items():
		if not value or fieldname in seen or fieldname not in settings_fields:
			continue
		if frappe.db.get_single_value("Commera Settings", fieldname):
			continue
		saved.setdefault(fieldname, None)
		frappe.db.set_single_value("Commera Settings", fieldname, value)
		done[fieldname] = value
	done.update(former_shop.take_back_lists(journal))  # the welcome may have filled them with an empty list
	done.update(former_shop.take_back_terms(journal))  # an earlier takeover could not read them
	shown = theme = {}
	analytics = {"not_carried": get_dead_measurement()}  # //// Neoffice — said again by a run started again
	if is_first:
		if card := copy_gift_card_settings(journal, webshop):
			done["gift_card_item"] = card
		done.update(copy_choices_that_start_on(journal, webshop))  # //// Neoffice
		if size := copy_page_size(journal, webshop):
			done["products_per_page"] = size
		add_return_reasons(journal)  # //// Neoffice — the old shop promised a delay and kept no reason
		if count := copy_trust_items(journal):
			done["custom_trust_items"] = count
		done.update(copy_loyalty_settings(journal, webshop))
		if shown := stock_display.copy_stock_display(journal, webshop):
			clear_theme_cache()
		# //// Neoffice — the Google feed keeps its state, its token and its address
		done.update(copy_google_feed_settings(journal))
		done.update(copy_indexnow_settings(journal))  # //// Neoffice
		theme = set_picture_settings(journal, webshop)
		analytics = copy_analytics(journal)  # //// Neoffice — the audience measure of the site's own settings
	# Both are read from the products: with none taken over yet, they wait for the next run.
	waiting = set() if included else {"ecommerce_warehouse", "storefront_published"} - set(seen)
	journal["settings_seen"] = sorted({*seen, *settings_fields} - waiting)
	frappe.clear_document_cache("Commera Settings", "Commera Settings")
	terms.forget_the_pages()  # //// Neoffice — the menus of the kept pages link the terms, or not
	return {
		"set": done,
		"theme": theme,
		"analytics": analytics,
		"not_carried": get_settings_not_carried(webshop),  # //// Neoffice
		"product_page": shown,  # //// Neoffice — see stock_display.py
	}


def get_shop_rules(webshop: dict) -> dict:
	"""What the old shop kept for a visitor, a price, a closed shop and a list, as Commera Settings says it: only what it
	switched on (what the old shop said no to, and Commera's box starts on, is copy_choices_that_start_on)."""
	# //// Neoffice — added function: the old shop's rules read by closure.py, guest_gates.py, utils.py, listing.py, core.py.
	closed, words, opens_on = OF_ALL
	rules = {
		guest_gates.LOGIN_REQUIRED: cint(webshop.get("login_required_to_view_products")),
		closed: cint(webshop.get("maintenance_webshop")) or cint(webshop.get("maintenance_website")),
		words: webshop.get("maintenance_message"),
		opens_on: webshop.get("maintenance_end_time"),
		"custom_default_customer_group": webshop.get("default_customer_group"),
		"custom_hide_currency_symbol": webshop.get("hide_currency_symbol_in_shop"),
		"custom_default_sort": SORT_OPTIONS.get(webshop.get("default_product_sort")),
	}
	# A shop that hid its price hid it from everyone; a shop that hid it from visitors only shows it once signed in.
	if webshop.get("show_price") is not None and not cint(webshop.get("show_price")):
		rules[guest_gates.PRICES_SHOWN] = guest_gates.PRICES_NOBODY
	elif cint(webshop.get("hide_price_for_guest")):
		rules[guest_gates.PRICES_SHOWN] = guest_gates.PRICES_SIGNED_IN
	# The old shop took requests where its cart was on and its checkout off.
	if (
		cint(webshop.get("enabled"))
		and "enable_checkout" in webshop
		and not cint(webshop.get("enable_checkout"))
	):
		rules[guest_gates.QUOTE_MODE] = 1
	if shown := get_old_filters_text(webshop):
		rules[filter_layout.FILTERS_FIELD] = shown
	if cint(webshop.get("filters_in_drawer")):
		rules[filter_layout.FIELD] = "Filters in a drawer"
	return rules


def keeps_the_old_doors(webshop: dict) -> bool:
	"""Whether what closed the old shop (signed-in customers only, a maintenance) has its field in Commera: a shop is
	opened with its rules, never without them."""
	# //// Neoffice — added function.
	meta = frappe.get_meta("Commera Settings")
	return all(
		meta.has_field(field)
		for old, field in (
			("login_required_to_view_products", guest_gates.LOGIN_REQUIRED),
			("maintenance_webshop", OF_ALL[0]),
			("maintenance_website", OF_ALL[0]),
		)
		if cint(webshop.get(old))
	)


def get_shown_filters(webshop: dict) -> list[str]:
	"""The filters the old shop's switches left on, by Commera's names; nothing when every one was on, which is what
	Commera shows when its merchant chose none. Its switch of the attributes, off from the start, hides nothing."""
	# //// Neoffice — added function: the switches that the old shop's lists had, one filter each.
	off = {
		"price": "enable_price_filter",
		"in_stock": "enable_stock_filter",
		"tags": "enable_tag_filters",
		"brands": "enable_field_filters",
	}
	hidden = {
		name
		for name, switch in off.items()
		if webshop.get(switch) is not None and not cint(webshop.get(switch))
	}
	return [name for name in filter_layout.ALL_FILTERS if name not in hidden] if hidden else []


def copy_choices_that_start_on(journal: dict, webshop: dict) -> dict:
	"""What the old shop said no to, saved on its page, where Commera's own choice starts on: its guests had to sign in.
	Said once, and put back by the rollback."""
	# //// Neoffice — added function.
	meta = frappe.get_meta("Commera Settings")
	done = {}
	if (
		webshop.get("enable_guest_cart") is not None
		and not cint(webshop.get("enable_guest_cart"))
		and meta.has_field("allow_guest_checkout")
		and cint(frappe.db.get_single_value("Commera Settings", "allow_guest_checkout"))
	):
		journal.setdefault("settings", {}).setdefault("allow_guest_checkout", 1)
		frappe.db.set_single_value("Commera Settings", "allow_guest_checkout", 0)
		done["allow_guest_checkout"] = 0
	return done


def get_settings_not_carried(webshop: dict) -> dict:
	"""What the old shop's settings said and Commera has no place for: said in the report, never lost in silence."""
	# //// Neoffice — added function.
	left = {}
	if webshop.get("guest_customer"):
		left["guest_customer"] = webshop["guest_customer"]  # Commera makes one customer for each guest
	if webshop.get("default_product_sort") and webshop["default_product_sort"] not in SORT_OPTIONS:
		left["default_product_sort"] = webshop["default_product_sort"]
	for switch, doctype, field, key in (
		("enable_field_filters", "Website Filter Field", "fieldname", "filter_fields"),
		(None, "Website Attribute", "attribute", "filter_attributes"),
	):
		if (not switch or cint(webshop.get(switch))) and frappe.db.exists("DocType", doctype):
			names = frappe.get_all(
				doctype, filters={"parent": "Webshop Settings"}, pluck=field, order_by="idx"
			)
			# //// Neoffice — the category and the brand have a filter of their own in the new lists
			lost = [name for name in names if name not in OWN_FILTERS and not custom_facets.resolve(name)]
			if names := lost:
				left[key] = names  # the others are among the new shop's filters (get_old_filters_text)
	return left


def copy_analytics(journal: dict) -> dict:
	"""The audience measure the old site had in its own settings, copied where Commera's pages read it: a Google
	measurement id (the GA4 kind, `G-…`) and the code the site put in its head, each only while Commera has none."""
	# //// Neoffice — added function: Commera's layout reads Analytics Settings alone, so the old pages lost their tracking.
	if not frappe.db.exists("DocType", ANALYTICS_SETTINGS) or not frappe.db.exists(
		"DocType", "Website Settings"
	):
		return {}
	website = frappe.get_cached_doc("Website Settings")
	settings = frappe.get_doc(ANALYTICS_SETTINGS)
	done = {}
	measurement = cstr(website.get("google_analytics_id")).strip()
	if re.fullmatch(r"G-[A-Za-z0-9]+", measurement) and not settings.ga4_measurement_id:
		journal["analytics_settings"] = {
			fieldname: settings.get(fieldname) for fieldname in ("enable_ga4", "ga4_measurement_id")
		}
		settings.update({"enable_ga4": 1, "ga4_measurement_id": measurement})
		settings.save(ignore_permissions=True)
		done["ga4_measurement_id"] = measurement
	elif dead := get_dead_measurement():
		done["not_carried"] = dead
	head = cstr(website.get("head_html")).strip()
	if head and not any(row.script == head for row in settings.get("custom_tracking_scripts") or []):
		insert_child(
			journal,
			"tracking",
			TRACKING_SCRIPT,
			ANALYTICS_SETTINGS,
			ANALYTICS_SETTINGS,
			"custom_tracking_scripts",
			len(settings.get("custom_tracking_scripts") or []) + 1,
			{"title": "Code of the site's head", "enabled": 1, "script": head},
			step="settings_rows",
		)
		done["head_code"] = 1
	frappe.clear_document_cache(ANALYTICS_SETTINGS, ANALYTICS_SETTINGS)
	return done


def get_dead_measurement() -> str | None:
	"""An id in the site's settings that Google Analytics does not take (the old kind stopped in 2023), until it has one."""
	# //// Neoffice — added function.
	measurement = cstr(frappe.get_cached_doc("Website Settings").get("google_analytics_id")).strip()
	if re.fullmatch(r"(G-[A-Za-z0-9]+)?", measurement):
		return None
	return None if frappe.db.get_single_value(ANALYTICS_SETTINGS, "ga4_measurement_id") else measurement


def copy_google_feed_settings(journal: dict) -> dict:
	"""The feed's switch, token and second-hand choice go to Commera, so Google keeps reading the same address. What Commera
	already holds is never changed; the token never enters the journal or the report."""
	rules = merchant_feed_rules
	if not frappe.db.exists("DocType", "Webshop Settings") or not rules.has_field(rules.SETTINGS, rules.ON):
		return {}
	meta = frappe.get_meta("Webshop Settings")
	if not meta.has_field("enable_google_feed"):
		return {}
	held = frappe.db.get_singles_dict(rules.SETTINGS)
	old = {
		name: frappe.db.get_single_value("Webshop Settings", name)
		for name in OLD_FEED_FIELDS
		if meta.has_field(name)
	}
	saved, done = journal.get("google_feed") or {}, {}
	if cint(old.get("enable_google_feed")) and not cint(held.get(rules.ON)):
		saved.setdefault(rules.ON, None)
		frappe.db.set_single_value(rules.SETTINGS, rules.ON, 1)
		done[rules.ON] = 1
	if cstr(old.get("google_feed_token")).strip() and not held.get(rules.TOKEN):
		saved["token"] = True
		rules.store_token(old["google_feed_token"])
		done[rules.TOKEN] = "copied"
	# The old shop sent second-hand units unless told not to; Commera does the same until it is told.
	second_hand = old.get("google_feed_include_second_hand")
	# Once: the merchant may have ticked it again in Commera since.
	if second_hand is not None and not cint(second_hand) and rules.SECOND_HAND not in saved:
		saved[rules.SECOND_HAND] = held.get(rules.SECOND_HAND)
		frappe.db.set_single_value(rules.SETTINGS, rules.SECOND_HAND, 0)
		done[rules.SECOND_HAND] = 0
	if saved:
		journal["google_feed"] = saved
	return done


def copy_indexnow_settings(journal: dict) -> dict:
	"""//// Neoffice — added: a merchant whose old shop told the search engines of its changes still does, with the same
	key. One who never turned it on keeps it off."""
	if not frappe.db.exists("DocType", "Webshop Settings"):
		return {}
	meta = frappe.get_meta("Webshop Settings")
	if not meta.has_field("enable_indexnow") or not merchant_feed_rules.has_field(
		indexnow.SETTINGS, indexnow.ON
	):
		return {}
	key = cstr(frappe.db.get_single_value("Webshop Settings", "indexnow_key")).strip()
	is_on = cint(frappe.db.get_single_value("Webshop Settings", "enable_indexnow"))
	if not is_on or not key or "indexnow" in journal or indexnow.get_settings()["key"]:
		return {}
	journal["indexnow"] = {indexnow.ON: 0, indexnow.KEY: ""}
	done = {indexnow.ON: 1, indexnow.KEY: key}
	frappe.db.set_single_value(indexnow.SETTINGS, done)
	return done


def copy_gift_card_settings(journal: dict, webshop: dict) -> str | None:
	"""The old shop's gift card (item, amounts, validity, e-mail), where Commera has no card item yet; its price is left as it
	is, 0.00 for the tills to ask the amount. Returns the item."""
	settings = frappe.get_doc(CARD_SETTINGS)
	# In the journal: taken over already, what the merchant did with it since is his.
	if "gift_card_settings" in journal or settings.gift_card_item:
		return None
	item = former_shop.get_card_to_sell()
	if not item:
		return None
	amounts = []
	if frappe.db.exists("DocType", "Gift Card Amount"):
		amounts = sorted(flt(amount) for amount in frappe.get_all("Gift Card Amount", pluck="amount"))
	wanted = {
		"gift_card_item": item,
		"amounts": ",".join(f"{amount:g}" for amount in amounts),
		"allow_custom_amount": cint(webshop.get("enable_custom_amount")),
		"valid_months": cint(webshop.get("number_of_valid_months")),
		"notification": webshop.get("gift_card_notification"),
	}
	journal["gift_card_settings"] = {fieldname: settings.get(fieldname) for fieldname in wanted}
	settings.update(wanted)
	try:
		settings.save(ignore_permissions=True)
		return item
	except Exception:
		if frappe.db.get_single_value(CARD_SETTINGS, "gift_card_item") != item:
			del journal["gift_card_settings"]  # refused before it was written: nothing to take back
		raise


def copy_page_size(journal: dict, webshop: dict) -> str | None:
	"""The old shop's products a page, as the nearest of Commera's sizes; a size the merchant chose stays."""
	old = cint(webshop.get("products_per_page"))
	current = cint(frappe.db.get_single_value("Commera Settings", "products_per_page")) or DEFAULT_PAGE_SIZE
	if old <= 0 or current != DEFAULT_PAGE_SIZE:
		return None
	size = min(PAGE_SIZE_OPTIONS, key=lambda option: abs(option - old))
	if size == current:
		return None
	journal["settings"].setdefault("products_per_page", str(current))
	frappe.db.set_single_value("Commera Settings", "products_per_page", str(size))
	return str(size)


def set_picture_settings(journal: dict, webshop: dict) -> dict:
	"""The old shop's way of showing a picture, onto the default theme: the whole picture in a square when the
	shop showed it whole, the shape it cropped to when it cropped. A choice made in the theme is never changed."""
	if "product_image_fit" not in webshop or not frappe.db.exists("DocType", THEME_SETTINGS):
		return {}
	wanted = {"card_image_fit": "Fit", "card_image_ratio": "Square"}
	if webshop["product_image_fit"] == "Cover":
		wanted = {"card_image_fit": "Crop", "card_image_ratio": get_card_ratio(webshop)}
	meta = frappe.get_meta(THEME_SETTINGS)
	saved = journal.setdefault("theme_settings", {})
	done = {}
	for fieldname, value in wanted.items():
		current = frappe.db.get_single_value(THEME_SETTINGS, fieldname)
		if current == value or (current and current != meta.get_field(fieldname).default):
			continue
		saved.setdefault(fieldname, current)
		frappe.db.set_single_value(THEME_SETTINGS, fieldname, value)
		done[fieldname] = value
	clear_theme_cache()
	return done


def get_card_ratio(webshop: dict) -> str:
	"""The theme's shape nearest the old "width/height" ratio; a square when it says nothing readable."""
	width, _slash, height = cstr(webshop.get("product_image_aspect_ratio")).partition("/")
	if not (flt(width) and flt(height)) or flt(width) == flt(height):
		return "Square"
	return "Landscape" if flt(width) > flt(height) else "Portrait"


def clear_theme_cache():
	"""A direct write fires no hook: forget the cached Single and the cached storefront pages."""
	frappe.clear_document_cache(THEME_SETTINGS, THEME_SETTINGS)
	bump_theme()


# //// Neoffice — added function
def add_return_reasons(journal: dict):
	"""What a buyer picks from to send an item back, when the delay comes from the old shop."""
	settings = frappe.get_doc("Commera Settings")
	if not add_first_reasons(settings):
		return
	for row in settings.reason_for_return:
		insert_child(
			journal,
			"return_reasons",
			row.doctype,
			"Commera Settings",
			"Commera Settings",
			"reason_for_return",
			row.idx,
			{"display_name": row.display_name},
			step="settings_rows",
		)


def copy_trust_items(journal: dict) -> int:
	"""The webshop's trust items go to Commera's settings once, and only while Commera has none."""
	if not frappe.db.exists("DocType", WEBSHOP_TRUST) or not frappe.get_meta("Commera Settings").has_field(
		"custom_trust_items"
	):
		return 0
	if frappe.db.count(TRUST, {"parent": "Commera Settings", "parenttype": "Commera Settings"}):
		return 0
	rows = frappe.get_all(
		WEBSHOP_TRUST,
		filters={"parent": "Webshop Settings", "parenttype": "Webshop Settings"},
		fields=["label", "icon"],
		order_by="idx",
	)
	count = 0
	for row in (row for row in rows if row.label):
		icon = row.icon if row.icon in trust.ICON_OPTIONS else "Check"
		values = {"label": row.label, "icon": icon}
		count += insert_child(
			journal,
			"trust",
			TRUST,
			"Commera Settings",
			"Commera Settings",
			"custom_trust_items",
			count + 1,
			values,
			step="settings_rows",
		)
	return count


def copy_loyalty_settings(journal: dict, webshop: dict) -> dict:
	"""The old shop's loyalty points, only where it offered them and ERPNext can book them."""
	settings = frappe.get_doc(POINTS_SETTINGS)
	if settings.enabled or not cint(webshop.get("enable_loyalty_points")):
		return {}
	program = webshop.get("loyalty_program")
	values = program and frappe.db.get_value(
		"Loyalty Program", program, ["expense_account", "conversion_factor"]
	)
	if not (values and values[0] and flt(values[1])):
		return {}
	wanted = {
		"enabled": 1,
		"loyalty_program": program,
		"show_to_guests": cint(webshop.get("show_loyalty_points_for_guests")),
	}
	journal["loyalty_settings"] = {fieldname: settings.get(fieldname) for fieldname in wanted}
	settings.update(wanted)
	settings.save(ignore_permissions=True)
	return {"loyalty_points": program}


def get_old_filter_words() -> list[str]:
	"""The fields of the products and the attributes the old shop filtered on, as it listed them."""
	if not is_doctype_loadable("Webshop Settings"):
		return []
	settings = frappe.get_single("Webshop Settings")
	words = []
	if cint(settings.get("enable_field_filters")):
		words += [row.fieldname for row in settings.get("filter_fields") or [] if row.fieldname]
	# Attributes chosen there are kept as listed, whatever their switch said.
	words += [row.attribute for row in get_old_attributes() if row.attribute]
	return words


ATTRIBUTE_FILTERS = {"sizes", "colors"}


def show_attribute_filters() -> bool:
	"""A shop taken over while the old switch still hid them gets its attribute filters, unless its merchant chose since."""
	field = filter_layout.FILTERS_FIELD
	webshop = get_webshop_settings()
	# Hidden by that run only where the switch was saved off.
	was_off = webshop.get("enable_attribute_filters") is not None and not cint(
		webshop["enable_attribute_filters"]
	)
	if not was_off or field not in get_journal().get("settings", {}):
		return False
	wanted = get_old_filters_text(webshop)
	attributes = {row.attribute for row in get_old_attributes()}
	names = wanted.split("\n") if wanted else filter_layout.ALL_FILTERS
	written = [name for name in names if name not in ATTRIBUTE_FILTERS | attributes]
	if cstr(frappe.db.get_single_value("Commera Settings", field)).split("\n") != written:
		return False
	frappe.db.set_single_value("Commera Settings", field, wanted)
	frappe.clear_document_cache("Commera Settings", "Commera Settings")
	return True


def get_old_attributes() -> list:
	if not is_doctype_loadable("Webshop Settings"):
		return []
	return frappe.get_single("Webshop Settings").get("filter_attributes") or []


def get_old_filters_text(webshop: dict) -> str:
	"""The filters the new shop starts with, one per line: the standard ones the old shop's switches left on, then the
	fields and attributes it filtered on; nothing when that is what Commera shows on its own."""
	shown = get_shown_filters(webshop)
	named = [word for word in get_old_filter_words() if custom_facets.resolve(word)]
	if not shown and not named:
		return ""
	standard = shown or filter_layout.ALL_FILTERS
	if {row.attribute for row in get_old_attributes()}.intersection(named):
		# The attributes it chose are the ones shown: these two would bring the others.
		standard = [name for name in standard if name not in ATTRIBUTE_FILTERS]
	return "\n".join([*standard, *dict.fromkeys(named)])


OLD_FEED_FIELDS = ("enable_google_feed", "google_feed_token", "google_feed_include_second_hand")
# //// Neoffice — the old shop's switches that say « no » by default: carried only where the merchant saved them.
SAVED_ONLY = (
	"show_price",
	"enable_guest_cart",
	"enable_field_filters",
	"enable_attribute_filters",
	"enable_tag_filters",
	"enable_price_filter",
	"enable_stock_filter",
	"allow_system_users_during_maintenance",
)


# What the takeover reads of the old shop's settings: a name missing here is always empty.
FORMER_SETTINGS = (
	"company",
	"checkout_cgv",
	"price_list",
	"slideshow",
	"product_image_fit",
	"product_image_aspect_ratio",
	"compare_at_price_list",
	"allow_items_not_in_stock",
	"show_stock_availability",
	"show_quantity_in_website",
	"search_supplier_references",
	"delivery_delay",
	"return_days",
	"promise_note",
	"enable_infinite_scroll",
	"enable_stock_filter",
	"stock_filter_default_checked",
	"products_per_page",
	"enable_custom_amount",
	"number_of_valid_months",
	"gift_card_notification",
	"enable_loyalty_points",
	"loyalty_program",
	"show_loyalty_points_for_guests",
	"login_required_to_view_products",
	"maintenance_webshop",
	# //// Neoffice — the rest of what a visitor, a price, a closed shop and a list are told (get_shop_rules)
	"enabled",
	"enable_checkout",
	"enable_guest_cart",
	"guest_customer",
	"default_customer_group",
	"free_shipping_from",
	"hide_currency_symbol_in_shop",
	"default_product_sort",
	"show_price",
	"hide_price_for_guest",
	"redirect_to_login",
	"maintenance_website",
	"maintenance_message",
	"maintenance_end_time",
	"allow_system_users_during_maintenance",
	"enable_field_filters",
	"enable_attribute_filters",
	"enable_tag_filters",
	"enable_price_filter",
	"filters_in_drawer",
)


def get_webshop_settings() -> dict:
	if not frappe.db.exists("DocType", "Webshop Settings"):
		return {}
	meta = frappe.get_meta("Webshop Settings")
	fields = [name for name in FORMER_SETTINGS if meta.has_field(name)]
	values = {name: frappe.db.get_single_value("Webshop Settings", name) for name in fields}
	# //// Neoffice — a switch never saved reads 0 once the page holds other rows (Frappe fixes the types): told apart by
	# //// its row, so that a shop that never chose is not carried as one that chose « no ».
	saved = frappe.db.get_singles_dict("Webshop Settings")
	for name in SAVED_ONLY:
		if name in values and saved.get(name) is None:
			values[name] = None
	return values


def get_shop_warehouse(included: list[dict]) -> str | None:
	"""The warehouse most of the published items sell from; a group counts too, the shop sums its children."""
	codes = [row.item_code for group in included for row in group["website_rows"]]
	if not codes or not frappe.get_meta("Website Item").has_field("website_warehouse"):
		return None
	counts = {}
	for warehouse in frappe.get_all(
		"Website Item", filters={"item_code": ["in", codes]}, pluck="website_warehouse"
	):
		if warehouse:
			counts[warehouse] = counts.get(warehouse, 0) + 1
	return min(counts, key=lambda name: (-counts[name], name), default=None)


def run_products(journal, included, left_out) -> dict:
	codes = [group["product"] for group in included]
	check_import_settings()
	earlier, refused = get_earlier_pages(journal), {}
	begun = journal["products"].get("created", {}).get(CONFIGURATOR, []) if lots.is_on() else []
	with Tracker(journal, "products", PRODUCT_TRACKED):
		if codes:
			import_items(codes, create_configurator_log().name)
			if lots.is_on():
				refused = import_what_is_left(codes)
		if frappe.flags.get(FOLLOW_FLAG):
			add_missing_sizes(journal, included)
		elif earlier or begun:
			# A whole run too: a size back on sale returns to the page an earlier run made, and one corrected since a
			# takeover stopped to its product, which that one may have left without any page.
			known = set(frappe.get_all(PAGE, filters={"name": ["in", list(earlier)]}, pluck="item_style"))
			known.update(frappe.get_all(CONFIGURATOR, {"name": ["in", begun]}, pluck="item_template"))
			add_missing_sizes(journal, [group for group in included if group["product"] in known])
	pruned = prune_sizes(journal, included, earlier)
	if lots.is_on():  # not by a product followed between two tries
		journal["products"].pop("earlier", None)
	flagged = flag_price_on_request(journal, included)
	return {
		"imported": count_new(journal, "products", CONFIGURATOR),
		"pages": count_new(journal, "products", PAGE),
		"pruned_sizes": pruned,
		"price_on_request": flagged,
		"page_data": journal.pop("page_data", {}),
		"left_out": left_out,
		"refused": refused,
	}


def get_earlier_pages(journal: dict) -> set[str]:
	"""The pages an earlier run ended (prune_sizes). A takeover notes them until its own are pruned: those it saved by lots
	before a stop are no earlier run's."""
	# //// Neoffice — added function.
	products = journal.setdefault("products", {})
	earlier = products.get("created", {}).get(PAGE, [])
	return set(products.setdefault("earlier", list(earlier)) if lots.is_on() else earlier)


def import_what_is_left(codes: list[str]) -> dict[str, str]:
	"""A second pass on the products the first one could not make; why, for each it still could not."""
	# //// Neoffice — added function.
	made = set(frappe.get_all(CONFIGURATOR, pluck="item_template"))
	if left := [code for code in codes if code not in made]:
		import_items(left, create_configurator_log().name)
	progress = frappe.cache.get_value(status_key(JOB_ID)) or {}
	return {row["item_code"]: row["error"] for row in progress.get("failed", [])}


def save_the_batch(journal: dict) -> None:
	"""The importer saves its batch right after: what it made is noted in the same commit, so that a stop leaves no page the
	way back does not know."""
	# //// Neoffice — added function.
	if lots.is_on():
		frappe.local.webshop_migration_tracker.note()
		save_journal(journal)
		lots.end_a_lot()


def count_new(journal: dict, step: str, doctype: str) -> int:
	"""How many documents the latest run of the step made; the journal keeps a running total."""
	step_journal = journal[step]
	total = len(step_journal["created"].get(doctype, []))
	count = total - step_journal.get("counted", {}).get(doctype, 0)
	step_journal.setdefault("counted", {})[doctype] = total
	return count


def add_missing_sizes(journal: dict, included: list[dict]) -> int:
	"""A variant made, or published again, after its product was made is sold on the page of its option:
	the importer only creates."""
	added = 0
	for group in included:
		configurator = frappe.db.get_value(CONFIGURATOR, {"item_template": group["product"]})
		if group["kind"] != "template" or not configurator:
			continue
		have = set(
			frappe.get_all(
				"Color Size Item",
				filters={"parenttype": PAGE, "item_code": ["in", group["item_codes"]]},
				pluck="item_code",
			)
		)
		if not (missing := set(group["item_codes"]) - have):
			continue
		(plan,) = plan_products([group["product"]])
		for option, entry in plan["options"].items():
			if sizes := [(label, code) for label, code in entry["sizes"] if code in missing]:
				added += add_option_sizes(journal, plan, configurator, option, sizes)
	return added


def add_option_sizes(journal: dict, plan: dict, configurator: str, option: str, sizes: list) -> int:
	page = frappe.db.get_value(PAGE, {"configurator": configurator, "attribute_value": option})
	if not page:
		doc = frappe.new_doc(PAGE)
		doc.update(
			{
				"configurator": configurator,
				"item_style": plan["item_code"],
				"attribute_value": option,
				"attribute_name": option,
				"display_name": plan["item_name"],
				"is_published": 0,
				"route": get_colour_address([code for _label, code in sizes]),
			}
		)
		for label, code in sizes:
			doc.append("sizes", {"size": label, "item_code": code})
		doc.insert()
		note_option_rows(journal, doc.name)
		return len(sizes)
	idx = frappe.db.count("Color Size Item", {"parent": page, "parenttype": PAGE})
	for offset, (label, code) in enumerate(sizes, 1):
		insert_child(
			journal,
			"sizes",
			"Color Size Item",
			page,
			PAGE,
			"sizes",
			idx + offset,
			{"size": label, "item_code": code},
		)
	note_option_rows(journal, page)
	return len(sizes)


def get_colour_address(item_codes: list) -> str | None:
	"""A colour put on sale later keeps the address of its own Website Item, as the importer does for the first ones."""
	rows = frappe.get_all(
		"Website Item",
		filters={"item_code": ["in", item_codes], "published": 1, "route": ["is", "set"]},
		fields=["route"],
		order_by="name asc",
	)
	return next((route for row in rows if slug.is_free(route := slug.get_address(row))), None)


def note_option_rows(journal: dict, page: str):
	"""The options of the sizes just added, which the filters read, noted to be removed with them."""
	if names := option_rows.add_missing_option_rows([page]):
		journal.setdefault("pages", {}).setdefault("option_values", []).extend(names)


def prune_sizes(journal: dict, included: list[dict], earlier: set[str]) -> int:
	"""A template's pages hold every enabled variant; only the published ones are sold. Left without a size, a page of
	an `earlier` run goes offline with its words and photos, until a size comes back; one made just now is not kept."""
	created = set(journal["products"]["created"].get(PAGE, []))
	removed, emptied, unsold = 0, [], []
	for group in included:
		if group["kind"] != "template":
			continue
		pages = frappe.get_all(PAGE, filters={"item_style": group["product"]}, pluck="name")
		for page in created.intersection(pages):
			before = frappe.db.count("Color Size Item", {"parent": page})
			frappe.db.delete(
				"Color Size Item", {"parent": page, "item_code": ["not in", group["item_codes"]]}
			)
			removed += before - frappe.db.count("Color Size Item", {"parent": page})
			# A size no longer sold leaves the filters with its page's row.
			frappe.db.delete(
				VARIANT_OPTION_VALUE, {"parent": page, "item_code": ["not in", group["item_codes"]]}
			)
			if frappe.db.count("Color Size Item", {"parent": page}):
				continue
			if page in earlier:
				emptied.append(page)
			else:
				unsold.append(page)
	if emptied:
		journal["publication"] = [page for page in journal.get("publication", []) if page not in emptied]
		if live := frappe.get_all(PAGE, filters={"name": ["in", emptied], "is_published": 1}, pluck="name"):
			publish_variants(0, names=live)
	lots.remove(PAGE, unsold)
	return removed


def drop_size(product: str, item_code: str) -> None:
	"""One size leaves the pages of its product, whoever made them. One made in the store and offline keeps its sizes:
	the job publishes only those of an earlier run, which are emptied as prune_sizes does."""
	created = get_journal().get("products", {}).get("created", {}).get(PAGE, [])
	online = frappe.get_all(PAGE, filters={"item_style": product, "is_published": 1}, pluck="name")
	made = set(created).intersection(frappe.get_all(PAGE, filters={"item_style": product}, pluck="name"))
	if pages := list(made.union(online)):
		for doctype in ("Color Size Item", VARIANT_OPTION_VALUE):
			frappe.db.delete(doctype, {"parent": ["in", pages], "parenttype": PAGE, "item_code": item_code})


def flag_price_on_request(journal: dict, included: list[dict]) -> int:
	field = shop_sheet.PRICE_ON_REQUEST
	if not shop_sheet.has_field(field):
		return 0
	count = 0
	# A gift card has no listed price either: the buyer chooses the amount, so it is never "on request".
	gift_cards = set()
	if frappe.get_meta("Website Item").has_field("is_gift_card"):
		gift_cards = set(frappe.get_all("Website Item", filters={"is_gift_card": 1}, pluck="item_code"))
	for group in included:
		for item_code in (group["blockers"].get("no_public_price") or {}).get("item_codes", []):
			if item_code not in gift_cards:
				# A size is in its group by its own published sheet: none is made here, that a rollback would leave behind.
				count += set_value(journal, "Website Item", shop_sheet.get_sheet(item_code), field, 1)
	return count


def run_categories(journal, included, left_out) -> dict:
	carriers.mark(journal)  # before any category is read: a visitor keeps those he saw
	groups = get_shop_item_groups()
	extras = get_extra_groups(included)
	with Tracker(journal, "categories", CATEGORY_TRACKED):
		collections = {group.name: add_category_collection(group.name) for group in groups}
		filed = {}
		for product, item_groups in extras.items():
			if configurator := frappe.db.get_value(CONFIGURATOR, {"item_template": product}):
				for item_group in item_groups:
					collections.setdefault(item_group, add_category_collection(item_group))
					filed.setdefault(collections[item_group], []).append(configurator)
		add_collection_products(filed)
		shop_collections = add_shop_collections(journal, included, {group.name for group in groups})
		entries = build_menu(groups, collections)
		mark_categories(journal, groups, collections)
	# //// Neoffice — the menus of the site that open a product name its page here, not a Website Item
	return {
		"collections": len(collections) + shop_collections,
		"menu_entries": entries,
		"menu_products": convert_menu_products(journal),
		"menu_listings": convert_listing_links(journal),
	}


def convert_menu_products(journal: dict) -> int:
	"""A product entry of a site menu named a Website Item; here it names the product's page. Done twice, it changes nothing."""
	if not (frappe.db.exists("DocType", "Site Menu") and frappe.db.exists("DocType", "Website Item")):
		return 0
	entries = frappe.get_all(
		"Site Menu",
		filters={"link_type": "product", "link_value": ["is", "set"]},
		fields=["name", "link_value"],
	)
	known = set(
		frappe.get_all(
			CONFIGURATOR, filters={"name": ["in", [entry.link_value for entry in entries]]}, pluck="name"
		)
	)
	converted = 0
	for entry in entries:
		if entry.link_value not in known and (configurator := get_menu_configurator(entry.link_value)):
			converted += set_value(journal, "Site Menu", entry.name, "link_value", configurator)
	if converted:
		from commera.commera_ecommerce.doctype.commera_menu.menu_links import clear_menu_tree_cache

		clear_menu_tree_cache()
	return converted


def convert_listing_links(journal: dict) -> int:
	"""The shop entry of a menu held the old listing's address, which now costs its visitor a redirect."""
	converted = 0
	for doctype, fieldname in (("Site Menu", "link_url"), ("Website Menu Item", "url")):
		if not (frappe.db.exists("DocType", doctype) and frappe.db.has_column(doctype, fieldname)):
			continue
		for name in frappe.get_all(
			doctype,
			filters={fieldname: ["in", [f"/{old_addresses.OLD_LISTING}", old_addresses.OLD_LISTING]]},
			pluck="name",
		):
			converted += set_value(journal, doctype, name, fieldname, f"/{old_addresses.LISTING}")
	if converted:
		from commera.commera_ecommerce.doctype.commera_menu.menu_links import clear_menu_tree_cache

		clear_menu_tree_cache()
		# The header is read from cached documents that hold these rows.
		frappe.clear_document_cache("Website Header Footer Config", "Website Header Footer Config")
		frappe.clear_document_cache("Website Header Footer Variant")
	return converted


def get_menu_configurator(website_item: str) -> str | None:
	"""The page of a Website Item's product: its own item's, or the one its variants hang from."""
	item = frappe.db.get_value("Website Item", website_item, "item_code")
	for code in (item, item and frappe.db.get_value("Item", item, "variant_of")):
		if code and (configurator := frappe.db.get_value(CONFIGURATOR, {"item_template": code})):
			return configurator
	return None


def add_shop_collections(journal: dict, included: list[dict], category_titles: set) -> int:
	"""The shop's own collections (a season, a range) as Commera collections of their products."""
	if not frappe.db.exists("DocType", SHOP_COLLECTION):
		return 0
	filed = {}
	for product, row in get_website_rows([group["product"] for group in included]).items():
		names = {found.get("neo_collection") for found in (row, *row["variant_rows"].values())}
		configurator = frappe.db.get_value(CONFIGURATOR, {"item_template": product})
		for name in filter(None, names):
			if configurator:
				filed.setdefault(name, []).append(configurator)
	products_by_collection = {}
	for name, products in sorted(filed.items()):
		title = frappe.db.get_value(SHOP_COLLECTION, name, "collection_name") or name
		# A category of the same name is another thing: the collection says which it is.
		if title in category_titles:
			title = _("{0} (collection)").format(title)
		collection = add_category_collection(title)
		products_by_collection[collection] = products
		set_listing_group(journal, collection, listing.COLLECTION_GROUP)
	add_collection_products(products_by_collection)
	return len(products_by_collection)


def mark_categories(journal: dict, groups: list, collections: dict):
	"""Say which collections the categories page lists, and give each its category's slideshow."""
	has_slideshow = frappe.get_meta("Item Group").has_field("slideshow")
	for group in groups:
		collection = collections[group.name]
		set_listing_group(journal, collection, listing.CATEGORY_GROUP)
		if has_slideshow and (slideshow := frappe.db.get_value("Item Group", group.name, "slideshow")):
			set_collection_value(journal, collection, listing.SLIDESHOW_FIELD, slideshow)


def set_listing_group(journal: dict, collection: str, value: str):
	set_collection_value(journal, collection, listing.GROUP_FIELD, value)


def set_collection_value(journal: dict, collection: str, fieldname: str, value):
	"""Fill an empty field of a collection, noted to be emptied again."""
	if not frappe.get_meta(COLLECTION).has_field(fieldname):
		return
	if frappe.db.get_value(COLLECTION, collection, fieldname):
		return
	journal.setdefault("categories", {}).setdefault("filled", []).append([collection, fieldname])
	frappe.db.set_value(COLLECTION, collection, fieldname, value, update_modified=False)
	bump_catalog()


def get_shop_item_groups() -> list:
	meta = frappe.get_meta("Item Group")
	if not meta.has_field("show_in_website"):
		return []
	fields = ["name", "parent_item_group"] + [
		name for name in ("weightage", "custom_displayname") if meta.has_field(name)
	]
	groups = frappe.get_all(
		"Item Group", filters={"show_in_website": 1, "parent_item_group": ["is", "set"]}, fields=fields
	)
	carried_by = carriers.get_carried_by()
	for group in groups:
		group.parent_item_group = carried_by.get(group.parent_item_group, group.parent_item_group)
	return sorted(groups, key=lambda group: (-cint(group.get("weightage")), group.name))


def get_extra_groups(included: list[dict]) -> dict[str, list[str]]:
	rows = get_website_rows([group["product"] for group in included])
	return {
		product: [child.item_group for child in row["website_item_groups"] if child.item_group]
		for product, row in rows.items()
		if row.get("website_item_groups")
	}


def build_menu(groups: list, collections: dict) -> int:
	"""A header menu in the shop's category order, never put on the storefront: the merchant picks it."""
	if not groups:
		return 0
	root = frappe.db.get_value(
		"Commera Menu", {"title": MENU_TITLE, "parent_commera_menu": ("is", "not set")}
	)
	root = root or create_menu(MENU_TITLE, "Header").name
	lft, rgt = frappe.db.get_value("Commera Menu", root, ["lft", "rgt"])
	known = {
		row.link_collection: row.name
		for row in frappe.get_all(
			"Commera Menu",
			filters={"lft": [">", lft], "rgt": ["<", rgt]},
			fields=["name", "link_collection"],
		)
	}
	by_name = {group.name: group for group in groups}
	entries = add_categories_link(root, lft, rgt)
	for group in sorted(groups, key=lambda group: len(get_chain(group, by_name))):
		collection = collections[group.name]
		if collection in known:
			continue
		# A header menu holds three levels: a deeper group hangs from its second-level ancestor.
		chain = get_chain(group, by_name)[: MAX_MENU_DEPTH - 1]
		parent = known.get(collections[chain[-1]]) if chain else root
		parent = parent or root
		title = group.get("custom_displayname") or group.name
		known[collection] = create_entry(parent, title, "Collection", collection, len(known) + 1).name
		entries += 1
	# //// Neoffice — the shop's menus are the site's (Site Menu): the one made here is edited in the site editor
	from commera.commera_ecommerce.doctype.commera_menu.site_menus import copy_menu

	copy_menu(root)
	return entries


def add_categories_link(root: str, lft: int, rgt: int) -> int:
	"""The categories page at the head of the menu the merchant picks."""
	found = {"lft": [">", lft], "rgt": ["<", rgt], "link_url": CATEGORIES_URL}
	if frappe.db.exists("Commera Menu", found):
		return 0
	create_entry(root, _("All categories"), "URL", CATEGORIES_URL, 0)
	return 1


def get_chain(group, by_name: dict) -> list[str]:
	"""The shop groups above this one, top first."""
	chain, parent = [], group.parent_item_group
	while parent in by_name and parent not in chain:
		chain.insert(0, parent)
		parent = by_name[parent].parent_item_group
	return chain


def run_pages(journal, included, left_out) -> dict:
	codes = [group["product"] for group in included]
	counts = apply_page_data(codes, journal=journal, is_run=True)
	counts["recommended"] = link_recommended(journal, codes)
	return counts


def apply_page_data(product_codes: list, journal: dict | None = None, is_run: bool = False) -> dict:
	"""Page data of the given products from their Website Items; the importer calls it per batch."""
	if not is_run and not preflight.is_webshop_installed():
		return {}
	if journal is None:
		journal = get_active_journal()
	own_journal = journal is None
	if own_journal and takeover.has_the_products(for_update=True):
		return {}  # //// Neoffice — the journal is a takeover's or a way back's, which writes these pages or removes them
	journal = get_journal(for_update=True) if own_journal else journal
	rows = get_website_rows(product_codes)
	counts = dict.fromkeys(
		(
			"names",
			"meta",
			"routes",
			"addresses",
			"images",
			"alts",
			"ranking",
			"dates",
			"focus",
			"descriptions",
		),
		0,
	)
	for product, row in rows.items():
		sizes_by_page = get_page_sizes(product)
		addressed = get_addressed_page(sizes_by_page, product, row)
		if not is_run and addressed:
			free_the_address(sizes_by_page, addressed, row)
		for page, sizes in sizes_by_page.items():
			own = [row["variant_rows"][size] for size in sizes if size in row["variant_rows"]]
			keeps_photos = not own and product not in sizes and is_photographed_off_sale(page)
			write_page(journal, counts, page, product, row, own, page == addressed, keeps_photos)
		counts["descriptions"] += keep_own_description(journal, row)
	if own_journal:
		save_journal(journal)
	elif not is_run:
		total = journal.setdefault("page_data", {})
		for name, count in counts.items():
			total[name] = total.get(name, 0) + count
		save_the_batch(journal)  # //// Neoffice
	return counts


def get_addressed_page(sizes_by_page: dict, product: str, row: dict) -> str | None:
	"""The page that shares the address of the Website Item: the one already there, else the one that sells its item,
	else the first. A colour that is not on sale counts only when none is."""
	pages = sorted(sizes_by_page)
	pages = [page for page in pages if row["variant_rows"].keys() & set(sizes_by_page[page])] or pages
	routes = dict(
		frappe.get_all(PAGE, filters={"name": ["in", pages]}, fields=["name", "route"], as_list=True)
	)
	held = next((page for page in pages if routes.get(page) == slug.get_address(row)), None)
	own = next((page for page in pages if row["item_code"] in sizes_by_page[page]), None)
	return held or own or next(iter(pages), None)


def free_the_address(sizes_by_page: dict, addressed: str, row: dict):
	"""The importer makes a page for every colour and may give the address to one that is not on sale: it goes back
	to its first name, and the page on sale takes the address."""
	for page in sizes_by_page.keys() - {addressed}:
		route, is_published = frappe.db.get_value(PAGE, page, ["route", "is_published"])
		if route and route == slug.get_address(row) and not is_published:
			first_name = cleanup_page_name(page).replace("_", "-")
			frappe.db.set_value(PAGE, page, "route", first_name, update_modified=False)


def get_website_rows(product_codes: list) -> dict[str, dict]:
	"""The published Website Item of each product (its first published variant's when it has none)."""
	# //// Neoffice — what the product's own sheet leaves empty comes from its variants', see fill_from_variants.
	if not product_codes or not frappe.db.exists("DocType", "Website Item"):
		return {}
	meta = frappe.get_meta("Website Item")
	fields = ["name", "item_code", "creation"] + [name for name in WEBSHOP_FIELDS if meta.has_field(name)]
	variants = dict(
		frappe.get_all(
			"Item", filters={"variant_of": ["in", product_codes]}, fields=["name", "variant_of"], as_list=True
		)
	)
	by_code = {
		row.item_code: row
		for row in frappe.get_all(
			"Website Item",
			filters={"item_code": ["in", [*product_codes, *variants]], "published": 1},
			fields=fields,
			order_by="name desc",
		)
	}
	rows = {}
	for product in product_codes:
		variant_rows = {
			code: by_code[code] for code, parent in variants.items() if parent == product and code in by_code
		}
		ordered = sorted(variant_rows.values(), key=lambda found: found.name)  # //// Neoffice
		row = by_code.get(product) or next(iter(ordered), None)
		if not row:
			continue
		row["variant_rows"] = variant_rows
		row["children"] = {
			field: get_child_rows(row.name, field, doctype) for field, doctype in CHILD_TABLES.items()
		}
		if row.item_code == product:
			fill_from_variants(row, ordered)  # //// Neoffice
		row["website_item_groups"] = row["children"]["website_item_groups"]
		rows[product] = row
	return rows


# //// Neoffice — added: webshop makes the template's sheet, empty, when a variant is published first.
def fill_from_variants(row: dict, variant_rows: list):
	"""What the product's own Website Item leaves empty is read from its first published variant that says it."""
	if not variant_rows:
		return
	for field in website_items.OWN_CONTENT_FIELDS:
		source = next((found for found in variant_rows if found.get(field)), None)
		if row.get(field) or not source:
			continue
		row[field] = source[field]
		if field == "website_image":
			row["website_image_alt"], row["image_focus"] = (
				source.get("website_image_alt"),
				source.get("image_focus"),
			)
	# No description here: the sheet's is fetched from its item at every save.
	for table in website_items.OWN_CONTENT_TABLES:
		if row["children"].get(table):
			continue
		filled = (get_child_rows(found.name, table, CHILD_TABLES[table]) for found in variant_rows)
		row["children"][table] = next((rows for rows in filled if rows), [])


def get_child_rows(parent: str, field: str, doctype: str) -> list:
	if not frappe.db.exists("DocType", doctype):
		return []
	return frappe.get_all(
		doctype,
		filters={"parent": parent, "parenttype": "Website Item", "parentfield": field},
		fields=["*"],
		order_by="idx",
	)


def get_page_sizes(product: str) -> dict[str, list]:
	pages = frappe.get_all(PAGE, filters={"item_style": product}, pluck="name")
	sizes = {}
	if pages:
		for row in frappe.get_all(
			"Color Size Item",
			filters={"parent": ["in", pages], "parenttype": PAGE},
			fields=["parent", "item_code"],
		):
			sizes.setdefault(row.parent, []).append(row.item_code)
	return sizes


def set_value(journal: dict, doctype: str, name: str, fieldname: str, value) -> int:
	"""A direct write that notes the old value once, so nothing sends mail or fires a webhook."""
	old = frappe.db.get_value(doctype, name, fieldname)
	if cstr(old) == cstr(value):
		return 0
	if doctype in SHARED_WITH_THE_FORMER_SHOP and frappe.flags.get(FOLLOW_FLAG) and takeover.read_awaited():
		return 0  # //// Neoffice — one product saved in the former shop, which sells by it: a takeover changes it
	saved = journal.setdefault("pages", {}).setdefault(OLD_VALUES[doctype], {}).setdefault(name, {})
	saved.setdefault(fieldname, old)
	frappe.db.set_value(doctype, name, fieldname, value, update_modified=False)
	return 1


def write_page(
	journal: dict,
	counts: dict,
	page: str,
	product: str,
	row: dict,
	size_rows: list,
	is_first: bool = True,
	keeps_photos: bool = False,
):
	name = row.get("web_item_name")
	if name:
		counts["names"] += set_value(journal, PAGE, page, "display_name", name)
	for field, source in (("meta_title", "seo_title"), ("meta_description", "seo_description")):
		if row.get(source):
			counts["meta"] += set_value(journal, PAGE, page, field, row[source])
	# //// Neoffice — the page keeps the address Google, the sitemap and the product feed already hold: the Website Item's
	if kept := get_kept_route(page, product, row) if is_first else None:
		counts["routes"] += set_value(journal, PAGE, page, "route", kept)
	else:
		counts["routes"] += set_route(journal, page)
	if is_first:
		counts["addresses"] += set_website_item_route(journal, page, row)
	# "Newest" means what it meant on the old shop: the date of the Website Item, not the day of the migration.
	if created := row.get("creation"):
		counts["dates"] += set_value(journal, PAGE, page, "creation", created)
	# //// Neoffice — the Website Item is the source: a ranking taken away there leaves the page too.
	if "ranking" in row and ranking.is_ready():
		counts["ranking"] += set_value(journal, PAGE, page, ranking.FIELD, cint(row["ranking"]))
	if listing.has_field(PAGE, listing.FOCUS_FIELD):
		if focus := get_focus((*size_rows, row)):
			counts["focus"] += set_value(journal, PAGE, page, listing.FOCUS_FIELD, focus)
	# //// Neoffice — a colour off sale keeps its own photos: the product's Website Item shows another colour's.
	added, alts = (0, 0) if keeps_photos else add_images(journal, page, size_rows or [row])
	counts["images"] += added
	counts["alts"] += alts


# //// Neoffice — added function, see write_page
def is_photographed_off_sale(page: str) -> bool:
	if not frappe.flags.get(FOLLOW_FLAG) or frappe.db.get_value(PAGE, page, "is_published"):
		return False
	return bool(frappe.db.exists(IMAGE, {"parent": page, "parenttype": PAGE}))


def get_focus(rows) -> str | None:
	"""The point chosen on a size or on the product: one away from the centre wins over the default."""
	chosen = [row.get("image_focus") for row in rows if row.get("image_focus")]
	return next((focus for focus in chosen if focus != "Center"), chosen[0] if chosen else None)


def get_kept_route(page: str, product: str, row: dict) -> str | None:
	"""The address the Website Item had under `products/`, when no other page holds it."""
	route = slug.get_address(row)
	if "/" in route or not slug.is_free(route, page):
		return None
	# A colour speaks for the product once another one is off sale: its old address leads to its page already.
	current = f"/{old_addresses.PRODUCT_PREFIX}{frappe.db.get_value(PAGE, page, 'route')}"
	if row["item_code"] != product and old_addresses.get_recorded(row["route"]) == current:
		return None
	return route


def set_website_item_route(journal: dict, page: str, row: dict) -> int:
	"""The Website Item takes the address of the page that shows it. The sitemap, the product feed and IndexNow read
	its address, so they point where Commera answers; the address it had leads to the page (`redirect_products`)."""
	route = frappe.db.get_value(PAGE, page, "route")
	wanted = f"{old_addresses.PRODUCT_PREFIX}{route}"
	if not route or cstr(row.get("route")).strip("/") == wanted:
		return 0
	if frappe.db.exists("Website Item", {"route": wanted, "name": ["!=", row["name"]]}):
		return 0
	return set_value(journal, "Website Item", row["name"], "route", wanted)


def set_route(journal: dict, page: str) -> int:
	"""Only a route nobody touched follows the name: upstream's own is the item code and the option."""
	current, display_name = frappe.db.get_value(PAGE, page, ["route", "display_name"])
	if current != cleanup_page_name(page).replace("_", "-"):
		return 0
	route = slug.get_route(frappe._dict(display_name=display_name, name=page))
	return set_value(journal, PAGE, page, "route", route) if route else 0


def add_images(journal: dict, page: str, rows: list) -> tuple[int, int]:
	"""Add the pictures a page lacks, and the text of each picture that has none; return both counts."""
	have = {
		found.image: found
		for found in frappe.get_all(
			IMAGE, filters={"parent": page, "parenttype": PAGE}, fields=["name", "image", *get_alt_fields()]
		)
	}
	idx = frappe.db.count(IMAGE, {"parent": page, "parenttype": PAGE})
	added = alts = 0
	wanted = set()
	for row in rows:
		for picture in get_pictures(row):
			if not picture["image"]:
				continue
			wanted.add(picture["image"])
			if found := have.get(picture["image"]):
				if found.name and picture.get("image_alt") and not found.get("image_alt"):
					alts += set_value(journal, IMAGE, found.name, "image_alt", picture["image_alt"])
				continue
			have[picture["image"]] = frappe._dict(picture, name=None)
			idx += 1
			added += insert_child(journal, "images", IMAGE, page, PAGE, "images", idx, picture)
			alts += 1 if picture.get("image_alt") else 0
	if wanted and frappe.flags.get(FOLLOW_FLAG):
		keep_only_images(page, wanted)
	return added, alts


def keep_only_images(page: str, wanted: set) -> None:
	"""A page that follows its Website Item shows the pictures that one shows and no others, in an order with no gap.
	A Website Item with no picture leaves the page's own."""
	rows = frappe.get_all(
		IMAGE, filters={"parent": page, "parenttype": PAGE}, fields=["name", "image", "idx"], order_by="idx"
	)
	for row in rows:
		if row.image not in wanted:
			frappe.db.delete(IMAGE, {"name": row.name})
	for idx, row in enumerate((row for row in rows if row.image in wanted), 1):
		if row.idx != idx:
			frappe.db.set_value(IMAGE, row.name, "idx", idx, update_modified=False)


def get_alt_fields() -> list[str]:
	"""The picture text field, when it is installed."""
	if frappe.get_meta(IMAGE).has_field("image_alt"):
		return ["image_alt"]
	return []


def get_pictures(row: dict) -> list[dict]:
	alt_fields = get_alt_fields()
	main = {"image": row.get("website_image")}
	if alt_fields:
		main["image_alt"] = row.get("website_image_alt")
	pictures = [main] if row.get("website_image") else []
	if row.get("slideshow"):
		pictures += frappe.get_all(
			IMAGE,
			filters={"parent": row["slideshow"], "parenttype": "Website Slideshow"},
			fields=["image", "heading", "description", "url", *alt_fields],
			order_by="idx",
		)
	return pictures


def insert_child(journal, bucket, doctype, parent, parenttype, parentfield, idx, values, step="pages") -> int:
	"""A child row written straight to the table, and noted to be removed again."""
	child = frappe.get_doc(
		{
			"doctype": doctype,
			"name": frappe.generate_hash(length=10),
			"parent": parent,
			"parenttype": parenttype,
			"parentfield": parentfield,
			"idx": idx,
			**{key: value for key, value in values.items() if value},
		}
	)
	child.creation = child.modified = now()
	child.owner = child.modified_by = frappe.session.user
	child.db_insert()
	journal.setdefault(step, {}).setdefault(bucket, []).append(child.name)
	return 1


def keep_own_description(journal: dict, row: dict) -> int:
	"""A description of the shop page that is not its item's becomes its long text, which the page shows: the sheet's
	description is fetched from its item at every save."""
	# Not while a page follows its Website Item: a description left behind by its item's would be kept for good.
	if frappe.flags.get(FOLLOW_FLAG):
		return 0
	own, item_code = row.get("description"), row["item_code"]
	if any(
		shop_sheet.has_text(row.get(field)) for field in (shop_sheet.LONG_TEXT, shop_sheet.OTHER_LONG_TEXT)
	):
		return 0
	of_item = frappe.db.get_value("Item", item_code, "description")
	if not shop_sheet.has_text(own) or cstr(own).strip() == cstr(of_item).strip():
		return 0
	return set_value(journal, "Website Item", row["name"], shop_sheet.LONG_TEXT, own)


def link_recommended(journal: dict, product_codes: list) -> int:
	"""A product's recommended items, then the ones the merchant offered beside it (cross_offers.py), each as the first
	page of its product."""
	added, offers = 0, cross_offers.get_offers()
	for product, row in get_website_rows(product_codes).items():
		chosen = [
			frappe.db.get_value("Website Item", recommended.website_item, "item_code")
			for recommended in row["children"]["recommended_items"]
		]
		added += propose_beside(journal, product, [*chosen, *cross_offers.get_offered_items(product, offers)])
	return added


def propose_beside(journal: dict, product: str, item_codes: list) -> int:
	configurator = frappe.db.get_value(CONFIGURATOR, {"item_template": product}) if item_codes else None
	if not configurator:
		return 0
	have = set(frappe.get_all("Recommended Variant", filters={"parent": configurator}, pluck="item_variant"))
	# A product already picked through another of its pages is not added a second time.
	products = (
		set(frappe.get_all(PAGE, filters={"name": ["in", have]}, pluck="item_style")) if have else set()
	)
	added, idx = 0, len(have)
	for item_code in item_codes:
		target = get_first_page(item_code)
		if target and target not in have and not is_page_of(target, products):
			have.add(target)
			idx += 1
			added += insert_child(
				journal,
				"recommended",
				"Recommended Variant",
				configurator,
				CONFIGURATOR,
				"recommended_items",
				idx,
				{"item_variant": target},
			)
	return added


def is_page_of(page: str, products: set) -> bool:
	return frappe.db.get_value(PAGE, page, "item_style") in products


def get_first_page(item_code: str | None) -> str | None:
	if not item_code:
		return None
	product = frappe.db.get_value("Item", item_code, "variant_of") or item_code
	return frappe.db.get_value(
		PAGE, {"item_style": product}, "name", order_by="is_published desc, creation asc, name asc"
	)


def run_publication(journal, included, left_out) -> dict:
	made = set(journal.get("products", {}).get("created", {}).get(PAGE, []))
	if not frappe.flags.get(FOLLOW_FLAG):
		# Put online by an earlier run and offline now: the merchant took it off.
		made -= set(journal.get("publication", []))
	# Only the products asked for: a saved Website Item puts no other product back online.
	products = [group["product"] for group in included]
	if lots.is_on() and (given_back := journal.pop(SHEETS_GIVEN_BACK, None)):  # //// Neoffice
		# Their pages are online already. One of a product its merchant took off since stays off.
		offline = get_offline_sheets([frappe._dict(item_style=product) for product in products])
		sheets = sorted({*given_back} & {*offline})
		frappe.db.set_value("Website Item", {"name": ["in", sheets]}, "published", 1)
		note_sheets_put_online(journal, sheets)
	drafts = frappe.get_all(
		PAGE,
		filters={"name": ["in", list(made)], "item_style": ["in", products], "is_published": 0},
		fields=["name", "item_style", "attribute_value"],
	)
	if drafts and frappe.flags.get(FOLLOW_FLAG):
		# Read again: publishing a page ticks its sizes, and the merchant may have unticked one since the run began.
		included, _left_out = get_included_products(products)
		prune_sizes(journal, included, made)
		still_sold = {group["product"] for group in included}
		drafts = [page for page in drafts if page.item_style in still_sold]
	# The page of a colour taken off sale has no size left (prune_sizes): it stays offline.
	templates = {group["product"] for group in included if group["kind"] == "template"}
	filled = website_items.get_pages_with_sizes([page.name for page in drafts])
	drafts = [page for page in drafts if page.item_style not in templates or page.name in filled]
	result = {"published": 0, "not_published": []}
	# //// Neoffice — by lots (lots.py): an app that listens gets a job for each product put online.
	for lot in lots.split_by_product(drafts):
		offline = get_offline_sheets(lot)
		try:
			done = publish_drafts(lot)
		finally:  # what a run that stops here put online is saved all the same (run_steps): its undo has to know it
			note_sheets_put_online(journal, offline)
			filters = {"name": ["in", [draft.name for draft in lot]], "is_published": 1}
			live = frappe.get_all(PAGE, filters=filters, pluck="name")
			journal["publication"] = sorted(set(journal.get("publication", [])) | set(live))
		result["published"] += done["published"]
		result["not_published"] += done["not_published"]
		if lots.is_on():
			save_journal(journal)
			lots.end_a_lot()
	return result


def get_offline_sheets(drafts: list) -> list[str]:
	"""The Website Items kept offline behind these pages. Publishing a page ticks its model's, which the webshop may not
	show while it sells its sizes."""
	products = list({page.item_style for page in drafts})
	if not products:
		return []
	sizes = frappe.get_all("Item", filters={"variant_of": ["in", products]}, pluck="name")
	return frappe.get_all(
		"Website Item", filters={"item_code": ["in", products + sizes], "published": 0}, pluck="name"
	)


def note_sheets_put_online(journal: dict, offline: list[str]):
	ticked = frappe.get_all("Website Item", filters={"name": ["in", offline], "published": 1}, pluck="name")
	journal[SHEETS_PUT_ONLINE] = sorted({*journal.get(SHEETS_PUT_ONLINE, []), *ticked})


def run_orders(journal, included, left_out) -> dict:
	"""Orders already placed: their status, their payment mode and who may open them. Written straight to the
	database: `update_sales_order_ecommerce_status` mails, calls webhooks and invoices cash on delivery."""
	kept = journal.setdefault("orders", {})
	return {
		"statuses": set_past_statuses(kept),
		"delivered_notes": former_orders.tell_the_delivered(kept),
		"payment_modes": blank_invented_payment_modes(kept),
		"guest_orders": mark_guest_carts(kept),
	}


def set_past_statuses(kept: dict) -> int:
	"""The shop's own orders, and those of the office that are submitted: their customer reads them in the account too
	(neo_order_access.get_customer_order_condition)."""
	orders = frappe.get_all(
		"Sales Order",
		filters=[NOT_A_PLACEHOLDER],
		or_filters=[["order_type", "=", STORE_ORDER_TYPE], ["docstatus", "=", 1]],
		fields=["name", "docstatus", "custom_ecommerce_status"],
		limit_page_length=0,
	)
	before, changed = kept.setdefault("statuses", {}), 0
	for order in orders:
		if order.docstatus == 2 or is_closed_by_credit_note(order.name):
			status = "Cancelled"
		else:
			status = get_fulfilment_status(order.name) if order.docstatus else "Waiting for Approval"
		if status != order.custom_ecommerce_status:
			before.setdefault(cstr(order.name), order.custom_ecommerce_status)
			write_order(order.name, "custom_ecommerce_status", status)
			changed += 1
	return changed


def blank_invented_payment_modes(kept: dict) -> int:
	"""The payment mode column came with a "cash on delivery" default: no order older than it chose that, nor one the former
	shop took since."""
	added = frappe.db.get_value("Custom Field", "Sales Order-custom_ecommerce_payment_mode", "creation")
	names = added and frappe.get_all(
		"Sales Order",
		filters={"custom_ecommerce_payment_mode": COD_PAYMENT_MODE, "creation": ("<", added)},
		pluck="name",
		limit_page_length=0,
	)
	names = {cstr(name) for name in [*(names or []), *former_orders.find_with_an_invented_mode()]}
	for name in names:
		write_order(name, "custom_ecommerce_payment_mode", "")
	kept["payment_modes"] = sorted(set(kept.get("payment_modes", [])) | names)
	return len(names)


def mark_guest_carts(kept: dict) -> int:
	"""Commera finds a guest's order by its email only when the cart behind it is marked as a guest's."""
	if not frappe.get_meta("Quotation").has_field("guest_session_id"):
		return 0
	carts = frappe.get_all(
		"Quotation",
		filters={
			"docstatus": 1,
			"guest_session_id": ("is", "set"),
			"custom_guest_cart_key": ("is", "not set"),
		},
		pluck="name",
		limit_page_length=0,
	)
	for cart in carts:
		# A key nobody holds: the old cookie opens nothing here.
		frappe.db.set_value(
			"Quotation", cart, "custom_guest_cart_key", frappe.generate_hash(length=32), update_modified=False
		)
	kept["guest_carts"] = sorted(set(kept.get("guest_carts", [])) | set(carts))
	return len(carts)


def write_order(name, fieldname: str, value):
	frappe.db.set_value("Sales Order", name, fieldname, value, update_modified=False)


def undo_orders(journal: dict) -> dict:
	kept = journal.get("orders", {})
	former_orders.forget_the_delivered(kept)
	for name, status in kept.get("statuses", {}).items():
		write_order(name, "custom_ecommerce_status", status)
	for name in kept.get("payment_modes", []):
		write_order(name, "custom_ecommerce_payment_mode", COD_PAYMENT_MODE)
	for cart in kept.get("guest_carts", []):
		frappe.db.set_value("Quotation", cart, "custom_guest_cart_key", "", update_modified=False)
	return {"restored": len(kept.get("statuses", {}))}


def run_reviews(journal, included, left_out) -> dict:
	"""The old shop keeps reviews and wishes per size; Commera shows them on the page that sells the size."""
	with Tracker(journal, "reviews", ("Product Review", "Commera Wishlist Item")):
		return {**move_reviews(), "wishes": move_wishes()}


def get_size_page(item_code: str | None) -> str | None:
	if not item_code:
		return None
	row = {"item_code": item_code, "parenttype": PAGE}
	return frappe.db.get_value("Color Size Item", row, "parent") or get_first_page(item_code)


def move_reviews() -> dict:
	"""One review a shopper and a page: the latest of the sizes they reviewed."""
	if not frappe.db.exists("DocType", "Item Review"):
		return {"reviews": 0, "left_out": 0}
	moved, left_out, pages = 0, 0, set()
	for old in frappe.get_all(
		"Item Review", fields=["*"], order_by="creation desc, name desc", limit_page_length=0
	):
		item_code = old.item or frappe.db.get_value("Website Item", old.get("website_item"), "item_code")
		page, author = get_size_page(item_code), old.user or old.owner
		# The webshop keeps a rating from 0 to 1; 0 means none was given.
		stars = min(5, round(flt(old.rating) * 5))
		if not (page and stars and frappe.db.exists("User", author)):
			left_out += 1
			continue
		if insert_review(old, page, item_code, author, stars):
			pages.add(page)
			moved += 1
	for page in pages:
		write_variant_rating(page)
	return {"reviews": moved, "left_out": left_out}


def insert_review(old, page: str, item_code: str, author: str, stars: int) -> bool:
	review = frappe.new_doc("Product Review")
	review.update(
		{
			"variant": page,
			"item_style": frappe.db.get_value(PAGE, page, "item_style"),
			"rating": stars,
			"review_title": old.review_title,
			"comment": old.comment,
			"verified_purchase": old.verified_purchase,
			"purchased_item": item_code,
			"is_published": 1,
		}
	)
	review.owner = review.modified_by = author
	review.creation = review.modified = old.creation
	review.autoname()
	if frappe.db.exists("Product Review", review.name):
		return False
	# Written straight in: `insert` would sign it with the name of whoever runs the migration.
	review.db_insert()
	return True


def move_wishes() -> int:
	if not frappe.db.exists("DocType", "Wishlist Item"):
		return 0
	moved = 0
	for wish in frappe.get_all(
		"Wishlist Item",
		filters={"parenttype": "Wishlist"},
		fields=["parent", "item_code", "creation"],
		order_by="creation asc",
		limit_page_length=0,
	):
		user, page = frappe.db.get_value("Wishlist", wish.parent, "user"), get_size_page(wish.item_code)
		if not (user and page) or frappe.db.exists("Commera Wishlist Item", {"user": user, "product": page}):
			continue
		doc = frappe.get_doc({"doctype": "Commera Wishlist Item", "user": user, "product": page})
		doc.insert(ignore_permissions=True)
		moved += 1
	return moved


def undo_reviews(journal: dict) -> dict:
	created = journal.get("reviews", {}).get("created", {})
	names = created.get("Product Review", [])
	pages = frappe.get_all("Product Review", filters={"name": ["in", names]}, pluck="variant")
	removed = remove_documents(created, ("Product Review", "Commera Wishlist Item"))
	for page in set(pages):
		write_variant_rating(page)
	return {"removed": removed}


def run_redirects(journal, included, left_out) -> dict:
	"""Each address the webshop served leads, for good, to what Commera shows there."""
	codes = [group["product"] for group in included]
	with Tracker(journal, "redirects", (old_addresses.DOCTYPE,)):
		if frappe.flags.get(FOLLOW_FLAG):
			return {"products": redirect_products(journal, codes)}
		return {
			"pages": record_page_redirects(),
			"products": redirect_products(journal, codes),
			"categories": redirect_categories(),
			"brands": redirect_brands(),
		}


def record_page_redirects() -> int:
	"""Each page of the old shop leads to what replaced it; how many were recorded."""
	return sum(old_addresses.remember(old, new) for old, new in get_page_redirects().items())


def get_page_redirects() -> dict[str, str]:
	"""The webshop's own pages, and what Commera serves instead."""
	return {
		old_addresses.OLD_LISTING: "/products",
		"all-item-groups": "/products",
		"shop-by-category": CATEGORIES_URL,
		"wishlist": "/account/wishlist",
		"checkout": "/cart/checkout",
		"addresses": "/account/address",
		"my-addresses": "/account/address",
		"my_addresses": "/account/address",
		**get_retired_page_redirects(),
	}


# //// Neoffice — the old shop's other pages: each leads to its equivalent, or to the nearest page the shop has.
# //// `terms-and-conditions` is not here: the shop answers it with a page of its own (the sales terms).
def get_retired_page_redirects() -> dict[str, str]:
	"""Search, order confirmation, B2B checkout, gift cards, points, reviews, the three reseller pages and the feeds."""
	return {
		**get_old_feed_redirects(),
		old_addresses.OLD_SEARCH: "/products",
		old_addresses.OLD_THANK_YOU: "/account/orders",
		"checkout-b2b": "/cart/checkout",
		"gift-cards": "/account/gift-cards",
		"loyalty-points": "/account/loyalty-points",
		old_addresses.OLD_REVIEWS: "/products",
		# both lead whoever may not make catalogues to their account
		"my-brand": "/account/catalogues/brand",
		"my-catalogues": "/account/catalogues",
		# the API access page answers 404 to a buyer without the right: the account home is the nearest every account has
		"my-integration": "/account",
	}


# //// Neoffice — the feed Google Merchant Center was given leads to Commera's, whether the webshop's was on or not: the
# //// merchant registered its address, and the webshop's feed goes with the webshop. The token travels with it.
def get_old_feed_redirects() -> dict[str, str]:
	"""feeds/google.xml, and the feed the old shop wrote for each additional language of the storefront."""
	feeds = {old_addresses.OLD_FEED: old_addresses.NEW_FEED}
	for language in StorefrontLanguages.load().published[1:]:
		feeds[f"{old_addresses.OLD_FEED_PREFIX}{language.code}.xml"] = (
			f"/{language.code.lower()}{old_addresses.NEW_FEED}"
		)
	# The webshop wrote one feed per language of the website profiles, which Commera does not list.
	for code in get_profile_languages():
		feeds.setdefault(f"{old_addresses.OLD_FEED_PREFIX}{code}.xml", f"/{code}{old_addresses.NEW_FEED}")
	return feeds


def get_profile_languages() -> list[str]:
	"""The additional languages of the site's website profiles (the Neoffice theme), none without the theme."""
	# The DocType, not its table: the table of an app that was taken away stays.
	if not frappe.db.exists("DocType", "Site Language"):
		return []
	return frappe.get_all(
		"Site Language",
		filters={"parenttype": "Website Profile", "enabled": 1},
		pluck="language",
		distinct=True,
		order_by="language",
	)


def redirect_products(journal: dict, product_codes=None) -> int:
	"""Each address a Website Item had, or has, leads to the page that shows it (only the named products when given)."""
	filters = {"published": 1, "route": ["is", "set"]}
	if product_codes is not None:
		family = set(product_codes) | set(
			frappe.get_all("Item", filters={"variant_of": ["in", list(product_codes)]}, pluck="name")
		)
		filters["item_code"] = ["in", sorted(family)]
	rows = frappe.get_all(
		"Website Item", filters=filters, fields=["name", "item_code", "route"], limit_page_length=0
	)
	before = journal.get("pages", {}).get("website_items", {})
	count = 0
	for row in rows:
		if not (route := get_published_route(row.item_code)):
			continue
		# //// Neoffice — an address a page kept answers itself: nothing to redirect
		new = f"{old_addresses.PRODUCT_PREFIX}{route}"
		old_addresses.forget(new)
		for old in {row.route, before.get(row.name, {}).get("route")}:
			if old and old.strip("/") != new:
				count += old_addresses.remember(old, f"/{new}")
	return count


def get_published_route(item_code: str) -> str | None:
	"""The page holding this item as a size, else the first page of its model."""
	pages = frappe.get_all(
		"Color Size Item", filters={"parenttype": PAGE, "item_code": item_code}, pluck="parent"
	)
	page = frappe.db.get_value(PAGE, {"name": ["in", pages], "is_published": 1}, "route") if pages else None
	if page:
		return page
	product = frappe.db.get_value("Item", item_code, "variant_of") or item_code
	return frappe.db.get_value(
		PAGE, {"item_style": product, "is_published": 1}, "route", order_by="creation asc, name asc"
	)


def redirect_categories() -> int:
	if not frappe.get_meta("Item Group").has_field("route"):
		return 0
	count = 0
	for group in get_shop_item_groups():
		route = frappe.db.get_value("Item Group", group.name, "route")
		slug_of_group = frappe.db.get_value(COLLECTION, {"title": group.name, "enabled": 1}, "route_slug")
		if route and slug_of_group:
			count += old_addresses.remember(route, f"/products?category={quote(slug_of_group)}")
	return count


def redirect_brands() -> int:
	"""The webshop's brand pages, `brands/<slug>`, to the listing of the brand."""
	items = frappe.get_all("Website Item", filters={"published": 1}, pluck="item_code", limit_page_length=0)
	brands = set(
		frappe.get_all("Item", filters={"name": ["in", items], "brand": ["is", "set"]}, pluck="brand")
	)
	for brand in sorted(brands):
		old_addresses.remember(f"brands/{get_brand_slug(brand)}", "/products?" + urlencode({"brands": brand}))
	return len(brands)


def get_brand_slug(name: str) -> str:
	"""As the webshop wrote it: "Café & Co" gives "cafe-co"."""
	ascii_name = unicodedata.normalize("NFKD", name or "").encode("ascii", "ignore").decode()
	return re.sub(r"[^a-z0-9]+", "-", ascii_name.lower()).strip("-")


def undo_redirects(journal: dict) -> dict:
	created = journal.get("redirects", {}).get("created", {})
	return {"removed": remove_documents(created, (old_addresses.DOCTYPE,))}


RUNNERS = {
	"orders": run_orders,
	"reviews": run_reviews,
	"codes": lambda journal, included, left_out: coupons.run_codes(journal),
	"redirects": run_redirects,
	"settings": run_settings,
	"products": run_products,
	"categories": run_categories,
	"pages": run_pages,
	"publication": run_publication,
}


def rollback(steps=None) -> dict:
	"""Undo the takeover: the former shop serves at once, the cleaning follows (way_back.py). Named `steps` are undone in
	one go and nothing else moves. Items and stock were never touched."""
	# //// Neoffice — in one go, a whole catalogue held its visitors out for more than half an hour.
	if not steps and get_journal():
		from commera.webshop_catalog import way_back

		return way_back.go_back()
	journal = get_journal()
	report, was_taken_over = {}, takeover.FIRST_STEP in journal
	for step in reversed(STEPS):
		if steps and step not in steps:
			continue
		report[step] = UNDO[step](journal)
		journal.pop(step, None)
	if not {takeover.FIRST_STEP, "products"} & journal.keys():  # as mark_undone reads it
		former_notices.start_again(journal)  # //// Neoffice — the former shop sells again
		payment_methods.send_to_wallees_page(journal)
	save_journal(journal)
	left_behind.forget(steps)  # //// Neoffice
	takeover.mark_undone(journal, was_taken_over)  # //// Neoffice
	takeover.change_shop()  # //// Neoffice — the old shop serves its pages again
	frappe.db.commit()  # nosemgrep: frappe-manual-commit  # the journal and the undo go together
	return report


def undo_settings(journal: dict) -> dict:
	for seen in ("settings_seen", former_shop.LOOKED_AT, former_shop.TERMS_LOOKED_AT):
		journal.pop(seen, None)
	for fieldname, old in journal.get("settings", {}).items():
		frappe.db.set_single_value("Commera Settings", fieldname, old)
	if {former_shop.SALE, former_shop.REGULAR} & journal.get("settings", {}).keys():
		former_shop.forget_the_prices()
	if picture_settings := journal.pop("theme_settings", {}):
		for fieldname, old in picture_settings.items():
			frappe.db.set_single_value(THEME_SETTINGS, fieldname, old)
		clear_theme_cache()
	if stock_display.undo_stock_display(journal):
		clear_theme_cache()
	prices, cards = former_shop.give_back_card_prices(journal)
	rows = journal.pop("settings_rows", {})
	frappe.db.delete(TRUST, {"name": ["in", rows.get("trust", [])]})
	frappe.db.delete(TRACKING_SCRIPT, {"name": ["in", rows.get("tracking", [])]})  # //// Neoffice
	frappe.db.delete("Return Reason", {"name": ["in", rows.get("return_reasons", [])]})  # //// Neoffice
	if analytics := journal.pop(
		"analytics_settings", None
	):  # //// Neoffice — the measurement id copied from the site
		frappe.db.set_single_value(ANALYTICS_SETTINGS, analytics)
		frappe.clear_document_cache(ANALYTICS_SETTINGS, ANALYTICS_SETTINGS)
	# //// Neoffice — the feed's settings copied from the webshop
	if feed := journal.pop("google_feed", None):
		for fieldname, old in feed.items():
			if fieldname == "token":
				merchant_feed_rules.store_token("")
			else:
				frappe.db.set_single_value("Commera Settings", fieldname, old)
	if told := journal.pop("indexnow", None):  # //// Neoffice
		frappe.db.set_single_value("Commera Settings", told)
	if card_settings := journal.pop("gift_card_settings", None):
		cards.add(former_shop.get_gift_card())
		frappe.db.set_single_value(CARD_SETTINGS, card_settings)
		frappe.clear_document_cache(CARD_SETTINGS, CARD_SETTINGS)
	if points_settings := journal.pop("loyalty_settings", None):
		frappe.db.set_single_value(POINTS_SETTINGS, points_settings)
		frappe.clear_document_cache(POINTS_SETTINGS, POINTS_SETTINGS)
	frappe.clear_document_cache("Commera Settings", "Commera Settings")
	if journal.get("products"):  # undone alone, its pages still sell here
		card_price.withdraw_former_cards(cards)
	terms.forget_the_pages()  # //// Neoffice — see run_settings
	return {"restored": sorted(journal.get("settings", {})), "removed_prices": prices}


def undo_products(journal: dict) -> dict:
	created = journal.get("products", {}).get("created", {})
	remove_documents(created, ("Collection Product", "Commera Collection"))
	# Made again, a page takes the same name: it is no page the merchant took off.
	removed = set(created.get(PAGE, []))
	if "publication" in journal:
		journal["publication"] = [page for page in journal["publication"] if page not in removed]
	pages = remove_documents(created, (PAGE,))
	remove_documents(created, (CONFIGURATOR,))
	return {"removed_pages": pages}


def undo_categories(journal: dict) -> dict:
	carriers.unmark()
	created, kept = journal.get("categories", {}).get("created", {}), []
	for collection, fieldname in journal.get("categories", {}).get("filled", []):
		if frappe.db.exists(COLLECTION, collection):
			frappe.db.set_value(COLLECTION, collection, fieldname, None, update_modified=False)
	for root in frappe.get_all(
		"Commera Menu",
		filters={"name": ["in", created.get("Commera Menu", [])], "parent_commera_menu": ("is", "not set")},
		pluck="name",
	):
		# //// Neoffice — the site's copy of the menu goes with it, unless the merchant made it the menu of a header.
		from commera.commera_ecommerce.doctype.commera_menu import site_menus

		frappe.db.savepoint("copy_of_a_menu")
		try:
			site_menus.forget_copies((root,))
		except frappe.LinkExistsError:
			frappe.db.rollback(save_point="copy_of_a_menu")
			frappe.clear_last_message()
			kept.append(frappe.db.get_value("Commera Menu", root, "title"))
		lots.end_a_lot()
		lots.remove("Commera Menu", get_subtree(root), force=False)
	removed = remove_documents(created, ("Collection Product", "Commera Collection"))
	return {"removed_collections": removed, **({"menus_kept": kept} if kept else {})}


def get_subtree(root: str) -> list[str]:
	"""A menu and its entries, the deepest first: each leaves before what holds it."""
	# //// Neoffice — added function.
	lft, rgt = frappe.db.get_value("Commera Menu", root, ["lft", "rgt"])
	bounds = {"lft": (">=", lft), "rgt": ("<=", rgt)}
	return frappe.get_all("Commera Menu", filters=bounds, order_by="lft desc", pluck="name")


def remove_documents(created: dict, doctypes) -> int:
	"""Delete the noted documents that still exist; child rows go by a direct delete."""
	removed = 0
	for doctype in doctypes:
		names = frappe.get_all(doctype, filters={"name": ["in", created.get(doctype, [])]}, pluck="name")
		if frappe.get_meta(doctype).istable:
			frappe.db.delete(doctype, {"name": ["in", names]})
		else:
			# //// Neoffice — by lots for the way back: the journal finds what is left.
			lots.remove(doctype, names)
		removed += len(names)
	return removed


def give_back_values(journal: dict, doctypes) -> int:
	"""What the pages step wrote over, as it was; given back once, the journal forgets it. How many records."""
	# //// Neoffice — added function: the way back gives the former shop its own first.
	given = 0
	for doctype in doctypes:
		values = journal.get("pages", {}).pop(OLD_VALUES[doctype], None)
		if not values:  # a site without our Builder has no table of its menus
			continue
		for name in frappe.get_all(doctype, filters={"name": ["in", list(values)]}, pluck="name"):
			frappe.db.set_value(doctype, name, values[name], update_modified=False)
			given += 1
	return given


def undo_pages(journal: dict) -> dict:
	pages = journal.get("pages", {})
	restored = give_back_values(journal, OLD_VALUES)
	rows = {
		"images": IMAGE,
		"recommended": "Recommended Variant",
		"sizes": "Color Size Item",
		"option_values": VARIANT_OPTION_VALUE,
	}
	added = {"name": ["in", pages.get("sizes", [])]}
	refilled = frappe.get_all("Color Size Item", filters=added, pluck="parent", distinct=True)
	for bucket, doctype in rows.items():
		frappe.db.delete(doctype, {"name": ["in", pages.get(bucket, [])]})
	# A page sold by those sizes alone has nothing left to sell.
	if emptied := set(refilled) - set(website_items.get_pages_with_sizes(refilled)):
		publish_variants(0, names=list(emptied))
	return {
		"restored": restored,
		"removed_rows": sum(len(pages.get(bucket, [])) for bucket in rows),
	}


def undo_publication(journal: dict) -> dict:
	filters = {"name": ["in", journal.get("publication", [])], "is_published": 1}
	pages = frappe.get_all(PAGE, filters=filters, fields=["name", "item_style"])
	for lot in lots.split_by_product(pages):  # //// Neoffice — see run_publication
		publish_variants(0, names=[page.name for page in lot])
		lots.end_a_lot()
	untick_sheets(journal)
	return {"unpublished": len(pages)}


def untick_sheets(journal: dict) -> None:
	"""The webshop shows them again as its merchant left them."""
	# //// Neoffice — added function: see way_back.give_back_what_it_reads.
	journal.pop(SHEETS_GIVEN_BACK, None)
	if sheets := journal.pop(SHEETS_PUT_ONLINE, []):
		frappe.db.set_value("Website Item", {"name": ["in", sheets], "published": 1}, "published", 0)


UNDO = {
	"codes": coupons.undo_codes,  # //// Neoffice
	"orders": undo_orders,
	"reviews": undo_reviews,
	"redirects": undo_redirects,
	"settings": undo_settings,
	"products": undo_products,
	"categories": undo_categories,
	"pages": undo_pages,
	"publication": undo_publication,
}


def run_shipping(journal, included, left_out) -> dict:
	"""The webshop offered every selling Shipping Rule: each becomes a delivery option of Commera."""
	created = create_missing_rule_services()
	journal.setdefault("shipping", {}).setdefault("created", []).extend(created)
	# //// Neoffice — an option made before its rule's text was carried gets the text; it is not undone, it was empty.
	report = {"options": len(created), "texts": len(fill_empty_texts())}
	# //// Neoffice — a free rule whose buyers come to the shop is a pickup place, not a delivery that announces a parcel.
	changed, report["unsaid"] = collected.apply_answers()
	journal["shipping"].setdefault("places", []).extend(changed)
	report["collected"] = len(journal["shipping"]["places"])
	if promised := get_promise_no_rule_keeps(get_webshop_settings()):
		report["not_carried"] = {"free_shipping_from": promised}
	return report


def get_promise_no_rule_keeps(webshop: dict, offered=()) -> float | None:
	"""The sum from which the old shop's pages said a delivery is free, when no delivery rule offered in the shop (nor one
	of `offered`, which a run is about to offer) frees one by then: the merchant gives one of them that sum."""
	# //// Neoffice — added function.
	promised = flt(webshop.get("free_shipping_from"))
	company = get_store_company()
	if promised <= 0 or not company:
		return None
	# Both sums as a shopper reads them: a rule counts before tax, the shop's prices may hold it.
	shown = free_delivery.get_product_threshold(erpnext.get_company_currency(company), offered)
	return None if shown and shown <= promised else promised


def undo_shipping(journal: dict) -> dict:
	created = journal.get("shipping", {}).get("created", [])
	collected.close_places(journal.get("shipping", {}).get("places", []), created)  # //// Neoffice
	removed = remove_documents({"Shipping Service": created}, ("Shipping Service",))
	clear_enabled_services()
	return {"removed": removed}


RUNNERS["shipping"], UNDO["shipping"] = run_shipping, undo_shipping
RUNNERS["payments"] = lambda journal, included, left_out: payment_methods.run_payments(journal)
UNDO["payments"] = payment_methods.undo_payments


def run_and_print():
	print(json.dumps(run(), indent=2, default=str))
