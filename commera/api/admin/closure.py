# //// Neoffice — added file (no upstream equivalent)
"""The merchant closes a shop, or all of them, for a while and opens them again: home, the sheet of a shop, Nora. What it
shuts is decided by closure.py, whoever serves: the shop, or the old one it will replace."""

import frappe
from frappe import _
from frappe.utils import cint, cstr, get_datetime, now_datetime, strip_html

from commera import closure
from commera import shop as shops
from commera.api.admin.shops import (
	PROFILE,
	check_read,
	check_write,
	get_profile_doc,
	require_a_main_shop,
)
from commera.platform.roles import is_commera_admin

MESSAGE_MAX = 500


@frappe.whitelist(methods=["GET", "POST"])
def get_closure(shop: str | None = None) -> dict:
	"""Whether `shop` is open (the one of this address unless told), what closes it, its own switch, who may change it, and the
	shops there are to choose from."""
	check_read()
	name = shop or (shops.get_profile() or {}).get("name") or shops.get_default_name()
	profile = get_profile_doc(name) if name and shops.has_profiles() else None
	if profile and not shop and not cint(profile.enabled):
		profile = None  # the visitors are answered without it
	rows = (
		frappe.get_all(PROFILE, fields=["name", "title"], order_by="is_default desc, title asc")
		if profile
		else []
	)
	return {
		"shop": profile.name if profile else None,
		"title": (profile.get("title") or profile.name) if profile else "",
		"closed": closure.describe(profile),
		# What its merchant chose, still true under a website offline: Nora puts it back when she undoes.
		"switch": closure.describe(profile, with_its_site=False),
		"last_message": closure.get_last_message(profile),
		"can_change": is_commera_admin(),
		"shops": [{"name": row.name, "title": row.title or row.name} for row in rows],
	}


@frappe.whitelist(methods=["POST"])
def close_shop(shop: str | None = None, message: str | None = None, ends: str | None = None) -> dict:
	"""Close one shop, or every shop when none is named; closed already, its words and its hour change. `ends`: the hour it
	opens again at by itself, in the site's time."""
	check_write()
	if shop:
		get_profile_doc(shop)
	words = strip_html(cstr(message)).strip()[:MESSAGE_MAX]
	closure.close(shop or None, words, read_hour(ends))
	return get_closure(shop)


@frappe.whitelist(methods=["POST"])
def open_shop(shop: str | None = None) -> dict:
	"""Open one shop, or every shop when none is named. A website offline or in maintenance keeps its shop closed."""
	check_write()
	if shop:
		get_profile_doc(shop)
		if closure.are_all_closed():
			require_a_main_shop()
	closure.open_again(shop or None)
	return get_closure(shop)


def read_hour(value: str | None):
	if not cstr(value).strip():
		return None
	try:
		hour = get_datetime(value)
	except (ValueError, OverflowError, frappe.ValidationError):
		frappe.throw(_("What was sent cannot be read."))
	if hour <= now_datetime():
		frappe.throw(_("Choose a time still to come."))
	return hour
