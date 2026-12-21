# //// Neoffice — added file (no upstream equivalent)
"""The shop of a request: one ERP holds several, one per Website Profile, which the Neoffice theme reads from the
domain. Without the theme or without a profile, every answer here is that of the one shop there is."""

import frappe
from frappe import _
from frappe.utils import cint


def get_profile() -> dict | None:
	return getattr(frappe.local, "website_profile_doc", None)


def get_shop() -> str:
	"""The name of this request's shop, or "" for the main site, which keys nothing differently."""
	profile = get_profile()
	if not profile or cint(profile.get("is_default")):
		return ""
	return profile.get("name") or ""


def get_cache_suffix() -> str:
	"""Appended to the key of what the shop caches: a domain never serves the pages or answers of another."""
	shop = get_shop()
	return f"~s:{shop}" if shop else ""


def has_own_home() -> bool:
	profile = get_profile()
	return bool(profile and profile.get("home_route"))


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


def is_in_maintenance() -> bool:
	profile = get_profile()
	return bool(profile and cint(profile.get("maintenance_mode")))


def get_maintenance_message() -> str:
	return (get_profile() or {}).get("maintenance_message") or ""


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
