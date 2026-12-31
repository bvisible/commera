import traceback

import frappe
from frappe import _  # //// Neoffice
from frappe.model.sync import sync_for
from frappe.website.utils import delete_page_cache

from commera import frappe15  # //// Neoffice — see frappe15.py
from commera.automation.reference_flows import ensure_abandoned_checkout_flow
from commera.commera_b2b.offline import GIFT_CARD, LOYALTY, OFFLINE_METHODS  # //// Neoffice
from commera.commera_ecommerce.doctype.commera_menu.legacy_menus import (
	add_default_menus,
	seed_footer_when_empty,
)
from commera.commera_ecommerce.doctype.commera_menu.site_menus import point_places_at_menus  # //// Neoffice
from commera.commera_ecommerce.doctype.commera_settings.navbar.navbar_manager import (
	seed_menu_when_empty,
)
from commera.commera_loyalty.orders import adopt_old_shop_cards  # //// Neoffice
from commera.commera_payment_gateways.connectors import get_available_payment_modes, validate_connectors
from commera.commera_swiss_payments.accounting import wire_clearing_account  # //// Neoffice
from commera.commera_swiss_payments.gateway import has_payments  # //// Neoffice
from commera.core import COD_PAYMENT_MODE
from commera.customizations import create_customizations
from commera.dormant import is_active
from commera.indexes import ensure_performance_indexes
from commera.localization import StorefrontLanguages
from commera.neo_seo import LISTING_FILTERS  # //// Neoffice — see get_listing_filter_rules
from commera.notifications import seed_customer_emails  # //// Neoffice — see after_install
from commera.option_kinds import designate_default_attributes  # //// Neoffice
from commera.plugin_events import add_plugin_user, validate_plugins
from commera.plugins.registry import get_registry
from commera.print_views import set_default_invoice_print_format
from commera.roles import add_commera_roles
from commera.search.build import ensure_index_built
from commera.search.record_builder import DEFAULT_CONTENT_FIELDS
from commera.search.result_card import DEFAULT_RESULT_FIELDS, RESULT_CARD_CATALOG
from commera.shipping.providers import get_offline_profile, validate_providers
from commera.shop_themes.doctype.shop_theme.shop_theme import resolve_active_theme  # //// Neoffice
from commera.shop_themes.doctype.shop_theme_settings.shop_theme_settings import seed_default_routes
from commera.storefront_plugins import sync_storefront_apps
from commera.webshop_catalog import shop_listing  # //// Neoffice — see after_migrate
from commera.webshop_catalog.desk_space import keep_the_space_of_the_shop  # //// Neoffice — see after_migrate
from commera.webshop_catalog.fields import install_active_fields  # //// Neoffice — see after_migrate
from commera.webshop_migration import release_payment_gateways_module

# Sentinel marking the robots.txt value as ours; absent from a non-blank value, an admin owns it.
ROBOTS_MARKER = "# managed by commera"

# Crawlers that collect text to train AI models.
AI_TRAINING_CRAWLERS = (
	"GPTBot",
	"ClaudeBot",
	"Google-Extended",
	"Applebot-Extended",
	"CCBot",
	"meta-externalagent",
	"Bytespider",
)
# Crawlers and fetchers that AI assistants use to answer a question and cite the page.
AI_SEARCH_CRAWLERS = (
	"OAI-SearchBot",
	"ChatGPT-User",
	"Claude-SearchBot",
	"Claude-User",
	"PerplexityBot",
	"Perplexity-User",
)
AI_CRAWLER_RULES = {
	"Allow all": (),
	"Block AI training": AI_TRAINING_CRAWLERS,
	"Block all AI crawlers": AI_TRAINING_CRAWLERS + AI_SEARCH_CRAWLERS,
}

DEFAULT_THEME = "Commera Standard"


def after_install():
	# install_app syncs before commera is in installed_apps, so our importable_doctypes hook is skipped.
	sync_for("commera")
	release_payment_gateways_module()
	create_customizations()
	point_places_at_menus()  # //// Neoffice — the shop's menu places, where the Builder has no site menus
	# //// Neoffice — an install marks the patches done: an ERP already set up says its colour and size here.
	designate_default_attributes()
	# //// Neoffice — a site installed and never migrated (the CI site) needs the catalogue fields: lists read them.
	install_active_fields()
	ensure_performance_indexes()
	create_payment_modes()
	add_commera_roles()
	# //// Neoffice — upstream puts its own series (INV-, ORD-, CART-…) first here, for every document of the site.
	# Ours are set in one place, Document Naming Settings: the shop takes the site's, it never adds one.
	seed_customer_emails()
	ensure_abandoned_checkout_flow()
	set_default_invoice_print_format()
	populate_search_settings()
	ensure_storefront_search_index()
	seed_default_storefront_language()
	setup_robots_txt()
	# //// Neoffice — upstream registers here the sign-in of its phone app, open to every site: ours is another app, and a
	# //// shop lets no other one sign in with its accounts (commera/mobile.py is kept, never called).
	seed_default_routes()
	# //// Neoffice — Frappe 15 does not read the importable_doctypes hook: import the Shop Theme records ourselves.
	frappe15.import_shop_themes()
	set_live_theme(DEFAULT_THEME)
	seed_menu_when_empty()
	# //// Neoffice — the starter links are in the site's copy of the footer
	add_default_menus(seed_footer=True)
	seed_footer_when_empty()
	add_plugin_user()
	set_default_app()
	enable_commera_flow_skill()
	get_offline_profile()


def set_default_app():
	"""On a fresh site only, land the owner on /commera. On a site in use, a site-wide default would
	send every ERPNext user to a dashboard they cannot open; onboarding sets the owner's own instead."""
	if frappe.is_setup_complete() or frappe.db.get_single_value("System Settings", "default_app"):
		return
	frappe.db.set_single_value("System Settings", "default_app", "commera")


def set_live_theme(theme: str):
	settings = frappe.get_doc("Shop Theme Settings")
	settings.active_theme = theme
	settings.dynamic_pages_enabled = 1
	settings.save(ignore_permissions=True)


def after_migrate():
	keep_the_space_of_the_shop()  # //// Neoffice — the desk space the theme's accesses name, a sleeping site's too
	if not is_active():  # //// Neoffice — a sleeping site reads this hook for the line above alone
		return
	# //// Neoffice — same as after_install: Frappe 15 skips the importable_doctypes hook.
	frappe15.import_shop_themes()
	create_customizations()
	point_places_at_menus()  # //// Neoffice — the shop's menu places, where the Builder has no site menus
	# //// Neoffice — the custom fields the webshop migration needs.
	install_active_fields()
	shop_listing.backfill()  # //// Neoffice — several shops: the pages take their Website Items' shops
	adopt_old_shop_cards()  # //// Neoffice — see the function
	ensure_performance_indexes()
	sync_storefront_apps()
	create_payment_modes()
	add_commera_roles()
	seed_customer_emails()
	ensure_abandoned_checkout_flow()
	add_plugin_user()
	populate_search_settings()
	ensure_storefront_search_index()
	setup_robots_txt()
	# //// Neoffice — no sign-in for upstream's phone app here either, see after_install
	seed_default_routes()
	give_the_shop_a_theme()  # //// Neoffice — see the function
	validate_plugins()
	print_plugin_problems()
	validate_providers()
	validate_connectors()


# //// Neoffice — a shop switched on by hand (`set-config commera_active 1`, as every other business
# //// application is) never ran after_install: with no theme its pages wore none of the shop's styles.
# //// The migrate that follows gives it the default one; a theme already chosen is left alone.
# //// `commera.dormant.activate` does the whole first install.
def give_the_shop_a_theme():
	if not resolve_active_theme() and frappe.db.exists("Shop Theme", DEFAULT_THEME):
		set_live_theme(DEFAULT_THEME)


def print_plugin_problems():
	for problem in get_registry()["problems"]:
		print(f"{problem['app']} plugin skipped: {problem['message']}")


def populate_search_settings():
	"""Seed the search content/result field tables when they have never been configured (idempotent)."""
	if not frappe.db.exists("DocType", "Commera Settings"):
		return

	settings = frappe.get_single("Commera Settings")
	if settings.search_content_fields and settings.search_result_fields:
		return

	if not settings.search_content_fields:
		for search_doctype, field in DEFAULT_CONTENT_FIELDS:
			settings.append("search_content_fields", {"search_doctype": search_doctype, "field": field})

	if not settings.search_result_fields:
		for field in RESULT_CARD_CATALOG:
			settings.append(
				"search_result_fields",
				{"field": field, "show": 1 if field in DEFAULT_RESULT_FIELDS else 0},
			)

	# Fresh site: company/price lists are unset, so ignore_mandatory stops save() raising MandatoryError.
	settings.flags.ignore_mandatory = True
	settings.save(ignore_permissions=True)


def ensure_storefront_search_index():
	"""Backstop the storefront search index on install/migrate; never fail migrate over it."""
	try:
		ensure_index_built()
	except Exception:
		frappe.log_error(traceback.format_exc(), "Storefront Search Index - ensure_index_built")


def create_payment_modes():
	"""Every gateway needs a Mode of Payment of the same name for its Payment Entries to post."""
	payment_modes = dict.fromkeys(get_available_payment_modes(), "Bank")
	payment_modes[COD_PAYMENT_MODE] = "Cash"
	# //// Neoffice — an order its gift card pays in full (commera_loyalty)
	payment_modes[GIFT_CARD] = "General"
	payment_modes[LOYALTY] = "General"  # //// Neoffice — an order points pay in full
	for mode_of_payment, payment_type in payment_modes.items():
		wire_clearing_account(mode_of_payment)  # //// Neoffice — a Swiss provider keeps its clearing account
		add_payment_mode(mode_of_payment, payment_type)


def add_payment_mode(mode_of_payment: str, payment_type: str):
	if not frappe.db.exists("Mode of Payment", mode_of_payment):
		frappe.get_doc(
			{
				"doctype": "Mode of Payment",
				"mode_of_payment": mode_of_payment,
				"enabled": True,
				"type": payment_type,
			}
		).insert(ignore_if_duplicate=True)

	# ERPNext refuses a Payment Entry for a Mode of Payment with no account for the company.
	company = get_shop_company()
	# //// Neoffice — every gateway was wired to the cash drawer. Money paid online waits on an account of its
	# //// own until the payout, a transfer lands on the bank: only cash on delivery is cash.
	account = company and get_payment_mode_account(company, mode_of_payment, payment_type)
	if not account:
		return

	payment_mode = frappe.get_doc("Mode of Payment", mode_of_payment)
	# //// Neoffice — the row of the company, moved off the cash drawer.
	row = next((row for row in payment_mode.accounts if row.company == company), None)
	if not row:
		payment_mode.append("accounts", {"company": company, "default_account": account})
	elif (
		row.default_account == frappe.get_cached_value("Company", company, "default_cash_account") != account
	):
		row.default_account = account
	else:
		# //// Neoffice — saved only when it changed.
		return
	payment_mode.save(ignore_permissions=True)


# //// Neoffice
def get_payment_mode_account(company: str, mode_of_payment: str, payment_type: str) -> str | None:
	if payment_type != "Bank":
		return frappe.get_cached_value("Company", company, "default_cash_account")
	account = None
	if has_payments() and mode_of_payment not in OFFLINE_METHODS:
		from payments.setup.provider_setup import ensure_clearing_account

		account = ensure_clearing_account(company, _("{0} clearing account").format(mode_of_payment))
	bank = None if account else frappe15.get_default_bank_cash_account(company, "Bank", fetch_balance=False)
	return account or (bank or {}).get("account")


def get_shop_company() -> str | None:
	return frappe.db.get_single_value("Commera Settings", "company") or frappe.get_cached_value(
		"Global Defaults", "Global Defaults", "default_company"
	)


def setup_robots_txt(languages=None):
	"""`languages` is a StorefrontLanguages; Commera Settings passes its own before the cache clears."""
	# Core's frappe/www/robots.py serves this value, so we only write it.
	# //// Neoffice — installing Commera saves Commera Settings, which lands here: a sleeping site keeps its robots.txt.
	if not is_active() or not is_robots_txt_managed():
		return

	site_url = frappe.utils.get_url().rstrip("/")
	robots_txt = (
		f"{ROBOTS_MARKER}\n"
		"User-agent: *\n"
		"Allow: /\n"
		"Disallow: /app\n"
		"Disallow: /api\n"
		"Disallow: /private\n"
		# Faceted/sorted/paged listings are duplicate surfaces: they burn crawl budget and dilute signals.
		"Disallow: /*?search=\n"
		"Disallow: /*?sort=\n"
		"Disallow: /*?page=\n"
		"Disallow: /*?filter=\n"
		f"{get_listing_filter_rules()}"  # //// Neoffice
		f"{get_private_path_rules(languages)}\n"
		f"{get_ai_crawler_rules()}"
		f"Sitemap: {site_url}/sitemap.xml\n"
		f"# llms.txt: {site_url}/llms.txt\n"
	)
	frappe.db.set_single_value("Website Settings", "robots_txt", robots_txt)
	clear_robots_page_cache()


def is_robots_txt_managed() -> bool:
	"""Commera writes robots.txt unless an admin wrote their own in Website Settings."""
	current = frappe.db.get_single_value("Website Settings", "robots_txt") or ""
	return not current.strip() or ROBOTS_MARKER in current


def clear_robots_page_cache():
	"""Frappe keeps the rendered page for 30 minutes; a reader before the commit can store the old one."""
	delete_page_cache("robots.txt")
	frappe.db.after_commit.add(lambda: delete_page_cache("robots.txt"))


# //// Neoffice — the listing's own filters, wherever they stand in the address; brands stay crawled.
def get_listing_filter_rules() -> str:
	return "".join(f"Disallow: /*?*{name}=\n" for name in ("search", *LISTING_FILTERS))


def get_private_path_rules(languages=None) -> str:
	"""Cart and account rules under every locale root that alternates() lists, the root included."""
	from commera.localization.markets import StorefrontMarkets, get_market_rows
	from commera.localization.urls import get_locale_roots

	languages = languages or StorefrontLanguages.load()
	roots = get_locale_roots(StorefrontMarkets(languages, get_market_rows()))
	# Disallow is a prefix match: the explicit checkout line is redundant but kept deliberately.
	return "".join(
		f"Disallow: {root.prefix}/cart\nDisallow: {root.prefix}/cart/checkout\nDisallow: {root.prefix}/account\n"
		for root in roots
	)


def get_ai_crawler_rules() -> str:
	"""One group that blocks the AI crawlers the store opted out of. The rest follow the `*` group."""
	policy = frappe.db.get_single_value("Commera Settings", "ai_crawlers") or "Allow all"
	blocked = AI_CRAWLER_RULES.get(policy, ())
	if not blocked:
		return ""
	return "".join(f"User-agent: {crawler}\n" for crawler in blocked) + "Disallow: /\n\n"


def seed_default_storefront_language():
	from commera.localization.languages import FALLBACK_LANGUAGE, seed_storefront_languages

	default = frappe.get_system_settings("language") or FALLBACK_LANGUAGE
	seed_storefront_languages(default, (default,))


COMMERA_FLOW_SKILLS = ("commera/commera", "commera/commera-themes")


def enable_commera_flow_skill():
	"""Mark Commera's shipped Flow Skill as user-invocable so it appears in Flow's skill picker."""
	if not frappe.db.exists("DocType", "Flow Skill"):
		return
	try:
		from frappe.flow.doctype.flow_skill.flow_skill import sync_skills
	except ImportError:
		return

	filters = {"name": ("in", COMMERA_FLOW_SKILLS)}
	if frappe.db.count("Flow Skill", filters) < len(COMMERA_FLOW_SKILLS):
		sync_skills()
	frappe.db.set_value("Flow Skill", {**filters, "user_invocable": 0}, "user_invocable", 1)
