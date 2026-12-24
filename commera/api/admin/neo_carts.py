# //// Neoffice — added file (no upstream equivalent)
"""The tab « Carts » of the orders: what somebody put in a cart and has not ordered. One row is one cart, as the report counts them
(analytics/carts.py); the checkout its shopper began says the rest: their address, and whether they were reminded."""

import frappe
from frappe import _
from frappe.utils.data import cint, cstr

from commera import closure, shop
from commera.abandoned_checkout.tracker import ABANDONED_CHECKOUT_DOCTYPE, OPEN_STATUSES
from commera.analytics import carts

TAB = "carts"
PROFILE = "Website Profile"
ALREADY_WRITTEN = ("Sent", "Scheduled")


def list_carts(search=None, start=0, page_length=20, website_profile: str | None = None) -> dict:
	"""The answer of orders.get_orders on this tab, its counts aside."""
	frappe.has_permission(carts.RECORD, ptype="read", throw=True)
	rows = read_rows(carts.get_waiting(website_profile))
	if words := cstr(search).strip().casefold():
		rows = [row for row in rows if words in f"{row.buyer} {row.email}".casefold()]
	first = cint(start)
	return {
		"orders": [],
		"carts": describe(rows[first : first + (cint(page_length) or 20)]),
		"total": len(rows),
		"stage_counts": {},
	}


@frappe.whitelist(methods=["GET"])
@frappe.read_only()
def get_cart(cart: str) -> dict:
	"""One cart: every article in it, and who to write to."""
	frappe.has_permission(carts.RECORD, ptype="read", throw=True)
	rows = read_rows(carts.get_waiting(key=cstr(cart)))
	if not rows:
		frappe.throw(
			_("This cart is not there any more: it was ordered or emptied."), frappe.DoesNotExistError
		)
	lines = carts.get_contents(rows[0])
	titles = carts.get_item_names({line["item_code"] for line in lines})
	return {
		**describe(rows)[0],
		"articles": [
			{"title": titles.get(line["item_code"]) or line["item_code"], "qty": line["qty"]}
			for line in lines
		],
		"customer": get_customer(rows[0]),
	}


def read_rows(rows: list) -> list:
	"""The name and the address of each shopper, where they are known."""
	checkouts = get_checkouts([row.key for row in rows])
	users = carts.get_full_names({row.user for row in rows if row.get("user")})
	for row in rows:
		row.checkout = checkouts.get(row.key)
		known = row.checkout or frappe._dict()
		row.email = known.email or row.get("email") or row.get("user") or ""
		row.buyer = row.get("customer_name") or users.get(row.get("user")) or known.customer_name or ""
	return rows


def get_checkouts(keys: list) -> dict:
	"""{cart, or quotation of the former shop: the checkout its shopper began}."""
	if not keys:
		return {}
	found = frappe.get_all(
		ABANDONED_CHECKOUT_DOCTYPE,
		filters={"status": ("in", OPEN_STATUSES)},
		or_filters={"cart": ("in", keys), "quotation": ("in", keys)},
		fields=[
			"name",
			"cart",
			"quotation",
			"status",
			"email",
			"customer_name",
			"recovery_email_status",
			"recovery_email_sent_at",
		],
		order_by="last_activity_at asc",
	)
	return {key: row for row in found for key in (row.cart, row.quotation) if key}


def describe(rows: list) -> list:
	shops = {name: get_shop(name) for name in {cstr(row.get("shop")) for row in rows}}
	return [
		{
			**said,
			"key": row.key,
			"buyer": row.buyer or None,
			"email": row.email or None,
			"shop": shops[cstr(row.get("shop"))].title,
			"reminder": describe_reminder(row.checkout, shops[cstr(row.get("shop"))].is_closed),
		}
		for row, said in zip(rows, carts.describe_carts(rows), strict=True)
	]


def get_shop(stamp: str) -> dict:
	"""A cart of the main shop names none."""
	name = stamp or shop.get_default_name()
	profile = frappe.get_cached_doc(PROFILE, name) if name and frappe.db.exists(PROFILE, name) else None
	return frappe._dict(
		title=(profile.title or profile.name) if profile else None,
		is_closed=closure.find(profile) is not None,
	)


def describe_reminder(checkout, is_closed: bool) -> dict:
	"""`can_send`: the shopper left the checkout, nobody wrote to them yet (abandoned_checkouts.send_recovery_email_now), and
	the shop the e-mail leads to is open."""
	if not checkout:
		return {"state": None, "sent_on": None, "checkout": None, "shop_closed": is_closed, "can_send": False}
	state = checkout.recovery_email_status
	return {
		"state": state,
		"sent_on": cstr(checkout.recovery_email_sent_at or "") or None,
		"checkout": checkout.name,
		"shop_closed": is_closed,
		"can_send": checkout.status == "Abandoned" and state not in ALREADY_WRITTEN and not is_closed,
	}


def get_customer(row) -> str | None:
	if not row.get("user"):
		return row.get("customer") or None
	return frappe.db.get_value("Portal User", {"user": row.user, "parenttype": "Customer"}, "parent")
