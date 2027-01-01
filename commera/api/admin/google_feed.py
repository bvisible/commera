# //// Neoffice — added file (no upstream equivalent): what the Google Merchant Center feed sends and leaves out.
from contextlib import nullcontext

import frappe
from frappe import _
from frappe.utils import cint, cstr

from commera import google_taxonomy, guest_gates
from commera import merchant_feed_languages as languages
from commera import merchant_feed_rules as rules
from commera.localization.language_names import get_name_in
from commera.merchant_feed_shop import ShopFeed
from commera.platform.roles import is_commera_admin

# Not a reason of the feed: the products it sends that Google knows badly.
TO_COMPLETE = "to_complete"
SHOWN_PRODUCTS = 100


def check_admin():
	if not is_commera_admin():
		frappe.throw(_("Not permitted"), frappe.PermissionError)


def read_report(language: str | None) -> dict:
	"""The feed's own account of its latest build, in the shop's language or in one of the website profile's."""
	if language and language not in languages.get_languages():
		raise frappe.DoesNotExistError
	with languages.speaking(language) if language else nullcontext():
		feed = ShopFeed()
		feed.get_xml()
		missing = {"missing": languages.get_missing(language, feed.report)} if language else {}
	return {**feed.report, **missing}


@frappe.whitelist()
def get_feed_report(language: str | None = None) -> dict:
	"""The address to give Google, whether it answers, and what the feed sent and left out by reason. `language` is one
	of `languages`, the website profile's: its feed holds only what is translated, and `missing` says what is not yet."""
	check_admin()
	return {
		"address": rules.get_address(language),
		"on": rules.get_settings()["on"],
		"second_hand": rules.sends_second_hand(),
		"languages": languages.get_languages(),
		**read_report(language),
	}


@frappe.whitelist()
def get_google_merchant() -> dict:
	"""The settings of the feed, for its line and its page in the settings: nothing is built here."""
	check_admin()
	settings = rules.get_settings()
	spoken = languages.get_languages()
	return {
		"on": settings["on"],
		"second_hand": settings["second_hand"],
		"weight": settings["weight"],
		"has_key": bool(settings["token"]),
		"last_read": rules.get_last_read(),
		# A shop that hides its prices from visitors has no feed to give (www/feeds/google_merchant.py).
		"prices_hidden": bool(guest_gates.hides_public_prices()),
		"addresses": [
			{
				"language": language or "",
				"label": get_language_name(language),
				"address": rules.get_address(language),
			}
			for language in (None, *spoken)
		],
	}


def get_language_name(language: str | None) -> str:
	return get_name_in(language, frappe.local.lang) if language else ""


@frappe.whitelist(methods=["POST"])
def save_google_merchant(on=None, second_hand=None, weight=None) -> dict:
	"""Keep the switch that was turned; the others stay as they are."""
	check_admin()
	if on is not None:
		rules.switch(bool(cint(on)))
	for fieldname, value in ((rules.SECOND_HAND, second_hand), (rules.WEIGHT, weight)):
		if value is not None:
			frappe.db.set_single_value(rules.SETTINGS, fieldname, int(bool(cint(value))))
	return get_google_merchant()


@frappe.whitelist(methods=["POST"])
def change_feed_key() -> dict:
	check_admin()
	rules.change_token()
	return get_google_merchant()


@frappe.whitelist()
def get_feed_counts(language: str | None = None) -> dict:
	"""How many products Google gets, how many it does not and why; `missing` as in `get_feed_report`."""
	check_admin()
	report = read_report(language or None)
	pages = report["pages"]
	left_out = {reason: len(names) for reason, names in pages["left_out"].items()}
	return {
		"sent": pages["sent"],
		"left_out": sum(left_out.values()),
		"reasons": [
			{"reason": reason, "count": count}
			for reason, count in sorted(left_out.items(), key=lambda row: (-row[1], row[0]))
		],
		TO_COMPLETE: len(pages[TO_COMPLETE]),
		"missing": report.get("missing", {}),
	}


@frappe.whitelist()
def get_feed_products(reason: str, language: str | None = None) -> dict:
	"""The products left out for `reason`, or sent but `to_complete`: their name, and the product to open."""
	check_admin()
	pages = read_report(language or None)["pages"]
	names = pages[TO_COMPLETE] if reason == TO_COMPLETE else pages["left_out"].get(reason, [])
	rows = frappe.get_all(
		"Style Attribute Variant",
		filters={"name": ["in", names[:SHOWN_PRODUCTS]]},
		fields=["name", "display_name", "item_style as product", "attribute_value as option"],
		order_by="display_name asc",
	)
	return {"products": rows, "count": len(names)}


@frappe.whitelist()
def get_google_categories() -> list[dict]:
	"""The item groups of the products on sale, with the Google category each one gives and where it comes from."""
	check_admin()
	groups = frappe.get_all(
		"Style Attribute Variant",
		filters={"is_published": 1, "item_group": ["is", "set"]},
		pluck="item_group",
		distinct=True,
	)
	excluded = rules.get_excluded_groups()
	rows = frappe.get_all(
		"Item Group",
		filters={"name": ["in", groups]},
		fields=["name", rules.CATEGORY, rules.EXCLUDED],
		order_by="lft asc",
	)
	return [
		{
			"group": row.name,
			"label": _(row.name),
			"category": cstr(row.get(rules.CATEGORY)).strip(),
			"category_label": google_taxonomy.get_label(row.get(rules.CATEGORY)),
			# What the feed says for it, its own or the one of a group above.
			"inherited_label": google_taxonomy.get_label(rules.get_category(row.name)),
			"sent": row.name not in excluded,
			"left_out_above": row.name in excluded and not cint(row.get(rules.EXCLUDED)),
		}
		for row in rows
	]


@frappe.whitelist()
def search_google_categories(search_text: str = "") -> list[dict]:
	"""Google's categories that hold every word typed, by their path in the reader's language."""
	check_admin()
	return google_taxonomy.search(search_text)


@frappe.whitelist(methods=["POST"])
def save_google_category(group: str, category: str | None = None, sent=None) -> list[dict]:
	"""The Google category of an item group, or whether its products are sent. Both are read there by the feed."""
	check_admin()
	if not frappe.db.exists("Item Group", group):
		raise frappe.DoesNotExistError
	values = {}
	if category is not None:
		category = cstr(category).strip()
		if category and category not in google_taxonomy.get_categories():
			frappe.throw(_("Google has no category with the number {0}.").format(category))
		values[rules.CATEGORY] = category
	if sent is not None:
		values[rules.EXCLUDED] = int(not cint(sent))
	if values:
		frappe.db.set_value("Item Group", group, values)
	return get_google_categories()
