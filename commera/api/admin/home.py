# Copyright (c) 2026, company@bwhstudios.com and contributors
# For license information, please see license.txt

import frappe
from frappe.utils.data import cint

from commera import shop, telemetry  # //// Neoffice — shop
from commera.api.admin.integrations import is_profile_enabled
from commera.api.admin.payments import PROFILE_DOCTYPE as PAYMENT_PROFILE_DOCTYPE
from commera.api.admin.shipping_rates import get_rule_rows
from commera.api.admin.shops import PROFILE, state_of  # //// Neoffice — see get_site
from commera.branding import get_configured_brand_assets  # //// Neoffice
from commera.builder_themes.pages import get_home_page_preview
from commera.commera_payment_gateways.connectors import get_connector_class, get_connector_doctypes
from commera.neo_core import offers_cash_on_delivery  # //// Neoffice
from commera.onboarding import is_gst_setup_failed
from commera.roles import SHOP_OWNER_ROLES  # //// Neoffice
from commera.shipping.providers import get_enabled_profiles, is_offline_provider
from commera.shop_themes.doctype.shop_theme.shop_theme import (
	BUILDER_THEME_TYPE,
	get_theme_context,
	resolve_active_theme,
)
from commera.shop_themes.site_brand import get_site_config  # //// Neoffice
from commera.storefront_access import SETTINGS_DOCTYPE, get_store_name
from commera.taxes.regional import india
from commera.utils import get_store_company
from commera.webshop_catalog import takeover  # //// Neoffice — see get_home

PUBLISH_ROLES = SHOP_OWNER_ROLES  # //// Neoffice — upstream: the System Manager alone


def has_published_product() -> bool:
	return bool(frappe.db.exists("Style Attribute Variant", {"is_published": 1}))


def has_online_payments() -> bool:
	connector_doctypes = get_connector_doctypes()
	if not connector_doctypes or not frappe.db.table_exists(PAYMENT_PROFILE_DOCTYPE):
		return False
	enabled = frappe.get_all(
		PAYMENT_PROFILE_DOCTYPE,
		filters={"enabled": 1},
		fields=["name", "gateway_settings"],
	)
	if not enabled:
		return False
	connector_set = set(connector_doctypes)
	if any(row.gateway_settings in connector_set for row in enabled):
		return True
	enabled_names = {row.name for row in enabled}
	return any((get_connector_class(dt).label or dt) in enabled_names for dt in connector_doctypes)


def has_shipping(settings) -> bool:
	priced = {row.shipping_service for row in get_rule_rows(settings.shipping_rule)}
	providers = get_enabled_profiles()
	for service in frappe.get_all("Shipping Service", filters={"enabled": 1}, fields=["name", "provider"]):
		if service.name in priced or (
			service.provider in providers and not is_offline_provider(service.provider)
		):
			return True
	return False


def has_stock(warehouse):
	if not warehouse:
		return False
	stock = frappe.qb.DocType("Bin")
	size = frappe.qb.DocType("Color Size Item")
	variant = frappe.qb.DocType("Style Attribute Variant")
	return bool(
		frappe.qb.from_(variant)
		.join(size)
		.on(size.parent == variant.name)
		.join(stock)
		.on(stock.item_code == size.item_code)
		.select(variant.name)
		.where(variant.is_published == 1)
		.where(stock.warehouse == warehouse)
		.where(stock.actual_qty > stock.reserved_qty)
		.limit(1)
		.run()
	)


def get_store_preview(theme: str | None) -> dict:
	# //// Neoffice — the shop's own home page, made in Builder and set on its Website Profile, is what "/" answers.
	if shop.has_own_home():
		image = shop.get_home_preview()
		return {"image": image, "image_dark": image}
	if not theme:
		return {"image": None, "image_dark": None}

	theme_context = get_theme_context(theme)
	if theme_context["theme_type"] == BUILDER_THEME_TYPE and (image := get_home_page_preview(theme)):
		return {"image": image, "image_dark": image}

	captured = frappe.get_cached_value("Shop Theme", theme, ["thumbnail", "thumbnail_dark"], as_dict=True)
	if captured and captured.thumbnail:
		image, image_dark = captured.thumbnail, captured.thumbnail_dark
	else:
		# //// Neoffice — upstream shows the picture the theme ships, the shop of another brand. The screen takes a
		# //// picture of this shop's page when its theme can be photographed, and shows its name until then.
		nothing = {"image": None, "image_dark": None}
		return {**nothing, "capture": theme} if theme_context["theme_type"] == "Sections" else nothing
	return {"image": image, "image_dark": image_dark or image}


def get_site() -> dict | None:
	"""//// Neoffice — added: the website that carries this shop and its state, or None without the Neoffice theme.
	While that site is offline its address leads visitors to a sign-in page, however published the store is."""
	name = (shop.get_profile() or {}).get("name") or shop.get_default_name()
	if not name or not frappe.db.exists(PROFILE, name):
		return None
	return {"name": name, "state": state_of(frappe.get_doc(PROFILE, name))}


@frappe.whitelist(methods=["GET"])
def get_home():
	frappe.only_for(SHOP_OWNER_ROLES)  # //// Neoffice

	settings = frappe.get_cached_doc(SETTINGS_DOCTYPE)
	theme = resolve_active_theme()
	awaited = takeover.get_state()  # //// Neoffice — the webshop's products are not here yet
	return {
		"published": bool(settings.storefront_published) and not awaited,  # //// Neoffice — `awaited`
		"takeover": awaited,  # //// Neoffice
		"site": get_site(),  # //// Neoffice
		"can_publish": bool(set(PUBLISH_ROLES) & set(frappe.get_roles())),  # //// Neoffice
		"store_name": get_store_name(),
		# //// Neoffice — what the preview shows with the name when there is no picture of the shop
		"store_logo": get_configured_brand_assets()["logo"] or None,
		"store_category": settings.store_category,
		"country": frappe.get_cached_value("System Settings", "System Settings", "country"),
		"primary_color": settings.primary_color,
		"theme": theme,
		"theme_names": frappe.get_all("Shop Theme", pluck="name", order_by="theme_name asc"),
		"cod_enabled": offers_cash_on_delivery() and bool(settings.cod_enabled),  # //// Neoffice
		"has_stock": has_stock(settings.ecommerce_warehouse),
		"preview": get_store_preview(theme),
		"gst_address_missing": india.is_gst_address_missing(get_store_company()),
		"gst_setup_failed": is_gst_setup_failed(get_store_company()),
		"tasks": {
			"products": has_published_product(),
			"payments": has_online_payments(),
			"shipping": has_shipping(settings),
			# //// Neoffice — the brand is the site's (Builder, Appearance)
			"brand": bool(get_configured_brand_assets()["logo"] or get_site_config()),
		},
	}


@frappe.whitelist(methods=["POST"])
def set_storefront_published(published: int | str):
	frappe.only_for(PUBLISH_ROLES)  # //// Neoffice

	was_published = cint(frappe.db.get_single_value(SETTINGS_DOCTYPE, "storefront_published"))
	frappe.db.set_single_value(SETTINGS_DOCTYPE, "storefront_published", cint(published))
	from commera.storefront_cache import bump_shop

	bump_shop()
	if cint(published) and not was_published:
		telemetry.capture("storefront_published")
	return {"published": bool(cint(published))}
