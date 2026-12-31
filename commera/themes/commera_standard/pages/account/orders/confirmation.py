from urllib.parse import urlencode

import frappe
from frappe import _

from commera import order_access, seo
from commera.localization.resolver import get_request_path
from commera.sdk import account
from commera.sdk.format import url

no_cache = True


def get_context(context):
	context.no_cache = 1
	context.login_url = None
	order = None
	details = None

	if frappe.session.user == "Guest":
		context.login_url = get_login_url()
	else:
		order, details = get_owned_order_summary(frappe.form_dict.get("order_id"))

	context.confirmation_config = {"order": order, "details": details}
	context.seo = seo.build_page_seo({"noindex": 1}, display_name=_("Order confirmed"))
	return context


def get_login_url() -> str:
	"""Sign-in that returns to this page as the browser asked for it, language prefix and query kept."""
	request = getattr(frappe.local, "request", None)
	return_to = get_request_path() if request else ""
	if not return_to:
		return_to = url("/account/orders/confirmation")
	elif query := request.query_string.decode():
		return_to = f"{return_to}?{query}"
	return f"{url('/account/login')}?{urlencode({'redirect-to': return_to})}"


def get_owned_order_summary(order_id):
	if not order_id or order_access.get_order_access(order_id) != order_access.OWNER_ACCESS:
		return None, None
	raw = account.get_order(order_id)
	order = {
		"name": raw["name"],
		"link": f"{url('/account/orders/detail')}?{urlencode({'order_id': raw['name']})}",
		"grand_total": raw["rounded_total"] or raw["grand_total"],
		"currency": raw["currency"],
	}
	details = {
		"items": [
			{
				"line_id": item["line_id"],
				"image": item["image"],
				"title": item["title"],
				"size": item["size"],
				"qty": item["qty"],
				"amount": item["amount"],
				"gift_card": item.get("gift_card"),  # //// Neoffice — it shows itself (commera_loyalty)
			}
			for item in raw["items"]
		],
		"total": raw["total"],
		# //// Neoffice — the one of no code too, and before the VAT where the prices are
		"discounts": raw.get("order_discounts", raw["discounts"]),
		"shipping": raw["shipping"],
		"plugin_fees": raw["plugin_fees"],
		"taxes": raw["taxes"],
		"cod_charge": raw["cod_charge"],
		"rounding_adjustment": raw["rounding_adjustment"],
		"payment_mode": raw["payment_mode"],
		"payment_name": raw.get("payment_name"),  # //// Neoffice — « Credit Card », not « Stripe »
		# //// Neoffice — how a transfer or account order is paid (commera_b2b/offline.py).
		"payment_instructions": raw.get("payment_instructions"),
		"payment_slip_url": raw.get("payment_slip_url"),
		"pickup": raw.get("pickup"),  # //// Neoffice — where it is collected (sdk/account.py)
		"nothing_to_ship": raw.get("nothing_to_ship"),  # //// Neoffice — no line for the delivery (sdk/orders.py)
		"payment_state": raw.get("payment_state"),
		"payment_receipt": raw.get("payment_receipt"),
		"payment_receipt_label": raw.get("payment_receipt_label"),
		"deductions": raw["deductions"],  # //// Neoffice — the points used, the gift card.
		"loyalty": raw.get("loyalty"),  # //// Neoffice — the points it earned (commera_loyalty/buyer.py).
		# //// Neoffice — the gift cards it bought, and what is left on the one that paid (commera_loyalty/account.py).
		"gift_cards": raw["gift_cards"],
		"gift_cards_due": raw["gift_cards_due"],
		"gift_card_left": raw["gift_card_left"],
		"rounded_total": raw["rounded_total"],
		"grand_total": raw["grand_total"],
		"currency": raw["currency"],
	}
	return order, details
