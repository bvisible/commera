# Copyright (c) 2026, company@bwhstudios.com and contributors
# For license information, please see license.txt

import frappe
from frappe.utils.data import cint

from commera import site_home  # //// Neoffice — site_home
from commera.api.admin.closure import get_closure  # //// Neoffice — see get_home
from commera.api.admin.integrations import is_profile_enabled
from commera.api.admin.neo_theme_pictures import forget_lost_pictures  # //// Neoffice
from commera.api.admin.payments import PROFILE_DOCTYPE as PAYMENT_PROFILE_DOCTYPE
from commera.api.admin.shipping_rates import get_rule_rows
from commera.builder_themes.pages import get_home_page_preview
from commera.commera_payment_gateways.connectors import get_connector_class, get_connector_doctypes
from commera.neo_core import offers_cash_on_delivery  # //// Neoffice
from commera.platform import telemetry
from commera.platform.roles import SHOP_OWNER_ROLES  # //// Neoffice
from commera.platform.store_config import get_store_company
from commera.setup.onboarding import is_gst_setup_failed
from commera.shipping.collected import only_collects  # //// Neoffice
from commera.shipping.providers import get_enabled_profiles, is_offline_provider
from commera.shipping.rule_services import get_services_priced_by_a_rule  # //// Neoffice
from commera.shop_themes.doctype.shop_theme.shop_theme import (
	BUILDER_THEME_TYPE,
	get_theme_context,
	resolve_active_theme,
)
from commera.shop_themes.site_brand import get_site_config  # //// Neoffice
from commera.storefront.access import SETTINGS_DOCTYPE, get_store_name
from commera.storefront.branding import get_configured_brand_assets  # //// Neoffice
from commera.taxes.regional import india
from commera.webshop_catalog import left_behind, takeover  # //// Neoffice — see get_home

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
	priced |= get_services_priced_by_a_rule()  # //// Neoffice — the price of an ERPNext rule
	providers = get_enabled_profiles()
	for service in frappe.get_all("Shipping Service", filters={"enabled": 1}, fields=["name", "provider"]):
		if service.name in priced or (
			service.provider in providers and not is_offline_provider(service.provider)
		):
			return True
	return only_collects()  # //// Neoffice — left_behind says when no place takes its buyers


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


def has_brand(theme: str | None) -> bool:
	if frappe.get_cached_doc("Website Settings").banner_image:
		return True
	if not theme:
		return False
	settings_doctype = get_theme_context(theme).get("settings_doctype")
	if not settings_doctype or not frappe.db.exists("DocType", settings_doctype):
		return False
	meta = frappe.get_meta(settings_doctype)
	if not meta.issingle or not meta.has_field("logo"):
		return False
	return bool(frappe.get_cached_doc(settings_doctype).get("logo"))


def get_store_preview(theme: str | None) -> dict:
	# //// Neoffice — the website's own home page is what "/" answers.
	if site_home.get_route():
		image = site_home.get_preview()
		return {"image": image, "image_dark": image}
	if not theme:
		return {"image": None, "image_dark": None}

	theme_context = get_theme_context(theme)
	if theme_context["theme_type"] == BUILDER_THEME_TYPE and (image := get_home_page_preview(theme)):
		return {"image": image, "image_dark": image}

	captured = frappe.get_cached_value("Shop Theme", theme, ["thumbnail", "thumbnail_dark"], as_dict=True)
	forget_lost_pictures(captured)  # //// Neoffice
	if captured and captured.thumbnail:
		image, image_dark = captured.thumbnail, captured.thumbnail_dark
	else:
		# //// Neoffice — upstream shows the picture a theme ships, of another brand: the screen takes one of this shop.
		nothing = {"image": None, "image_dark": None}
		return {**nothing, "capture": theme} if theme_context["theme_type"] == "Sections" else nothing
	return {"image": image, "image_dark": image_dark or image}


@frappe.whitelist(methods=["GET"])
@frappe.read_only()
def get_home():
	frappe.only_for(SHOP_OWNER_ROLES)  # //// Neoffice

	settings = frappe.get_cached_doc(SETTINGS_DOCTYPE)
	theme = resolve_active_theme()
	awaited = takeover.get_state()  # //// Neoffice — the webshop's products are not here yet
	return {
		"published": bool(settings.storefront_published) and not awaited,  # //// Neoffice — `awaited`
		"takeover": awaited,  # //// Neoffice
		"left_behind": left_behind.get_lines(),  # //// Neoffice — what the takeover left to do, or did not bring over
		"closure": get_closure(),  # //// Neoffice — whether the shop is open, and who may close it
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
			# //// Neoffice — the brand is the site's first (Builder, Appearance)
			"brand": bool(get_configured_brand_assets()["logo"] or get_site_config()) or has_brand(theme),
		},
	}


@frappe.whitelist(methods=["POST"])
def set_storefront_published(published: int | str):
	frappe.only_for(PUBLISH_ROLES)  # //// Neoffice

	was_published = cint(frappe.db.get_single_value(SETTINGS_DOCTYPE, "storefront_published"))
	frappe.db.set_single_value(SETTINGS_DOCTYPE, "storefront_published", cint(published))
	from commera.storefront.cache import bump_shop

	bump_shop()
	if cint(published) and not was_published:
		telemetry.capture("storefront_published")
	return {"published": bool(cint(published))}
