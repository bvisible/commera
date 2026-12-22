import frappe
from frappe import _
from frappe.utils.data import cstr

from commera import shop  # //// Neoffice — several shops on one site
from commera.sdk.account import get_shopper

__all__ = ["notify_when_in_stock"]

SUBSCRIPTION_DOCTYPE = "OOS Notify Subscription"


def notify_when_in_stock(item_code: str) -> None:
	shopper = get_shopper()
	item_code = get_published_size(item_code)
	shop.refuse_unsold([item_code])  # //// Neoffice — each shop answers for the products it sells
	subscription = frappe.db.exists(SUBSCRIPTION_DOCTYPE, {"user": shopper, "item": item_code})
	if subscription:
		# //// Neoffice — the e-mail leads to the shop where the shopper asked last.
		frappe.db.set_value(SUBSCRIPTION_DOCTYPE, subscription, {"notified": 0, "shop": shop.get_shop()})
		return
	# //// Neoffice — `shop`: the one the shopper asked in.
	frappe.get_doc(
		{
			"doctype": SUBSCRIPTION_DOCTYPE,
			"user": shopper,
			"item": item_code,
			"shop": shop.get_shop(),
		}
	).insert(ignore_permissions=True)


def get_published_size(item_code: str) -> str:
	item_code = cstr(item_code)
	if not frappe.get_all(
		"Style Attribute Variant",
		filters=[["is_published", "=", 1], ["Color Size Item", "item_code", "=", item_code]],
		limit=1,
	):
		frappe.throw(_("Product {0} not found").format(item_code), frappe.DoesNotExistError)
	return item_code
