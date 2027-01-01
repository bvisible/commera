# Copyright (c) 2026, company@bwhstudios.com and contributors
# For license information, please see license.txt

import frappe
from frappe import _

import commera
from commera import (  # //// Neoffice — `dormant` for the Nora entry's flag, `closure` for get_boot
	closure,
	dormant,
)
from commera.api.admin.home import PUBLISH_ROLES  # //// Neoffice
from commera.api.admin.language import get_dashboard_language
from commera.api.admin.orders import get_reporting_currency_symbol
from commera.automation import quest_flows  # //// Neoffice — see can_use_automations
from commera.automation.engine import quest_runs_the_shop  # //// Neoffice — see can_use_automations
from commera.b2b.quote_settings import shows_quotes  # //// Neoffice — see get_boot
from commera.b2b.settings import is_b2b_enabled
from commera.catalog.product_taxonomy import get_category_slice_urls, get_taxonomy
from commera.catalog.swatches import (
	DEFAULT_SWATCHES,  # //// Neoffice — the Color attribute's name is no longer sent
)
from commera.localization import StorefrontLanguages, url  # //// Neoffice — `url` for `refuse`
from commera.localization.boot_translations import get_translation_version
from commera.localization.formatter import Formatter
from commera.localization.language_names import as_admin_dict  # //// Neoffice
from commera.localization.languages import Language, is_rtl_language
from commera.neo_storefront_access import get_closed_page_context, get_login_url  # //// Neoffice
from commera.option_kinds import COLOUR, SIZE, get_attributes_of_kind  # //// Neoffice
from commera.platform import telemetry
from commera.platform.roles import (  # //// Neoffice — the second for `has_desk`
	has_app_permission,
	is_commera_admin,
	is_commera_user_only,
)
from commera.platform.store_config import get_selling_currencies, get_store_currency
from commera.plugins.custom import can_build_custom_plugins, get_visible_custom_plugins
from commera.plugins.registry import get_visible_plugins
from commera.search import spellings  # //// Neoffice — see get_boot
from commera.setup.onboarding import is_onboarding_pending
from commera.storefront.access import (  # //// Neoffice — the last two for `refuse`
	is_storefront_hidden,
	is_storefront_published,
)

no_cache = 1


def get_context(context):
	if frappe.session.user == "Guest":
		# //// Neoffice — upstream forgets which page was asked for: the link of a notice opened the dashboard's home.
		frappe.local.flags.redirect_location = get_login_url("/commera")
		raise frappe.Redirect

	# //// Neoffice — see `refuse`.
	if not has_app_permission():
		return refuse(context)

	context.boot = get_boot()
	context.no_cache = 1
	telemetry.capture("active_site", interval="1d", on_commit=False)


# //// Neoffice — Frappe's own refusal names this product in its breadcrumb and offers "Login" to somebody signed in: the
# //// shop's page instead, with a way back to the shop, or to their account while the shop is closed to them.
def refuse(context):
	context.http_status_code = 403
	context.template = "templates/storefront_private.html"
	context.update(get_closed_page_context("staff"))
	context.way_back = (
		{"label": _("My Account"), "route": "/me"}
		if is_storefront_hidden()
		else {"label": _("View storefront"), "route": url("/products")}
	)


@frappe.whitelist(methods=["GET"])
def get_context_for_dev():
	if not frappe.conf.developer_mode:
		frappe.throw(_("This method is only meant for developer mode"))
	return get_boot()


def get_boot():
	if not has_app_permission():
		frappe.throw(_("You do not have access to the store dashboard."), frappe.PermissionError)

	currency = get_store_currency()
	store_category = frappe.get_cached_doc("Commera Settings").store_category or ""
	# A website request takes its language from the browser; the dashboard follows the admin instead.
	frappe.local.lang = get_dashboard_language()

	# get_csrf_token issues the token into the session, so it must be committed to outlive this request.
	boot = frappe._dict(
		{
			"csrf_token": frappe.sessions.get_csrf_token(),
			"socketio_port": frappe.conf.socketio_port,
			# //// Neoffice — the dashboard asks for neoffice_theme's cockpit and accent only where that app is.
			"neoffice_theme": "neoffice_theme" in frappe.get_installed_apps(),
			"spellings_script": spellings.page_script(),  # //// Neoffice — dashboard/src/data/spelling.js
			"site_name": frappe.local.site,
			# The SPA has no /api/method/frappe.boot call of its own, so the site's date and time
			# formats ride along on the shell instead of costing every screen an extra round trip.
			"date_format": frappe.db.get_default("date_format") or "yyyy-mm-dd",
			"time_format": frappe.db.get_default("time_format") or "HH:mm:ss",
			# The language decides which way the whole shell reads, so the direction is
			# resolved by the framework here rather than guessed from a hardcoded default client-side.
			"lang": frappe.local.lang,
			"is_rtl": is_rtl_language(frappe.local.lang),
			# The shell fetches every app's strings from Frappe's browser-cached endpoint, keyed by this.
			"translations_version": get_translation_version(),
			# The reporting currency is a site setting, not a per-request one, so it rides the shell
			# instead of every money surface having to carry the symbol down from its own endpoint.
			"currency": currency,
			"currency_symbol": get_reporting_currency_symbol(currency),
			# The dashboard formats money with the storefront's formatter, never the browser's locale.
			**Formatter(Language.from_code(frappe.local.lang)).as_config(),
			"currency_symbols": get_text_currency_symbols(),
			"plugins": get_dashboard_plugins(frappe.session.user),
			"is_admin": is_commera_admin(),
			# //// Neoffice — the way back to Neoffice on a phone: not for whom the desk sends back here (roles.py).
			"has_desk": not is_commera_user_only(),
			"is_system_manager": "System Manager" in frappe.get_roles(),
			# //// Neoffice — Nora is the only assistant the dashboard offers (21.12.2026): never Flow, on any Frappe.
			"can_use_flow": False,
			# //// Neoffice — the dashboard's Nora entry, which takes Flow's place (Frappe 15 has no Flow).
			"can_use_nora": can_use_nora(),
			# //// Neoffice — the Automations screen reads Quest's workflows; Frappe 16's own engine where Quest is not installed.
			"can_use_automations": not quest_runs_the_shop() or quest_flows.available(),
			# //// Neoffice — then an automation opens in the Quest editor (dashboard/src/router.js).
			"quest_automations": quest_runs_the_shop() and quest_flows.available(),
			"can_build_custom_plugins": can_build_custom_plugins(),
			# //// Neoffice — upstream also says here whether Insights is installed: its reports stay this dashboard's own screens.
			"onboarding_pending": is_onboarding_pending(),
			"cloud_settings": get_cloud_settings(),
			# //// Neoffice — no settings to connect an AI agent (21.12.2026): Nora is the only one, so upstream's
			# //// MCP tab, its panel and its search entry are never shown, on any Frappe.
			"mcp_settings_available": False,
			"storefront_published": is_storefront_published(),
			# //// Neoffice — Home says whether the shop is open from its first paint.
			"shop_closed": closure.describe(),
			"b2b_enabled": is_b2b_enabled(),
			# //// Neoffice — any buyer may ask for a quote: the row no longer waits for the wholesale sales.
			"b2b_quotes_enabled": shows_quotes(),
			"system_time_zone": frappe.utils.get_system_timezone(),
			"user": frappe.session.user,
			"user_full_name": frappe.utils.get_fullname(frappe.session.user),
			"app_version": commera.__version__,
			"store_category": store_category,
			"category_slices": get_category_slice_urls(store_category),
			"american_words": get_taxonomy().american_words,
			"default_swatches": {"colors": DEFAULT_SWATCHES},
			# //// Neoffice — the attributes designated as colours and sizes (option_kinds.py).
			"option_kinds": {"colour": get_attributes_of_kind(COLOUR), "size": get_attributes_of_kind(SIZE)},
			# The sidebar header draws it on first paint; fetched after mount, it pushed the title up 8px.
			"store_name": frappe.get_cached_doc("Commera Settings").store_name or "",
			# Home draws its publish button before its own read lands, so who may publish rides along.
			"can_publish": bool(set(PUBLISH_ROLES) & set(frappe.get_roles())),  # //// Neoffice
			# The theme editors preview every configured language, unpublished ones included.
			"storefront_languages": [
				# //// Neoffice — named in the merchant's language (as_admin_dict)
				as_admin_dict(language)
				for language in StorefrontLanguages.load().configured
			],
		}
	)
	frappe.db.commit()  # nosemgrep
	return boot


def get_dashboard_plugins(user: str) -> dict:
	"""App plugins and custom plugins as one list, so the sidebar and search treat both alike."""
	app_plugins, custom_plugins = get_visible_plugins(user), get_visible_custom_plugins(user)
	return {
		"apps": app_plugins["apps"] | custom_plugins["apps"],
		"entries": app_plugins["entries"] + custom_plugins["entries"],
	}


def get_text_currency_symbols() -> dict[str, str]:
	"""Plain-text symbols: the dashboard draws no storefront icon fonts."""
	symbols = {currency: get_reporting_currency_symbol(currency) for currency in get_selling_currencies()}
	# //// Neoffice — a symbol written in letters stands off its amount (« CHF 30.25 »); « $ » and « € » stay glued.
	return {
		currency: f"{symbol}\u00a0" if symbol[-1].isalpha() or symbol.endswith(".") else symbol
		for currency, symbol in symbols.items()
		if symbol
	}


def can_use_flow() -> bool:
	return bool(frappe.db.exists("DocType", "Flow Session")) and frappe.has_permission("Flow Session", "read")


# //// Neoffice — Nora's entry shows for a store admin on a site that runs Commera and has the nora app.
def can_use_nora() -> bool:
	return dormant.is_active() and is_commera_admin() and "nora" in frappe.get_installed_apps()


def get_cloud_settings() -> dict:
	try:
		from frappe.integrations.frappe_providers.cloud_settings import get_boot_context
	except ImportError:  # Cloud Settings shipped with frappe v16
		return {"enabled": False}
	return get_boot_context()
