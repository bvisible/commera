# //// Neoffice — added file (no upstream equivalent)
"""Swiss Post for the merchant: the label of a parcel being packed (orders/labels.py) and the card of the delivery settings
(shipping/swiss_post_card.py)."""

import frappe
from frappe.utils.data import cstr, flt

from commera.orders import labels
from commera.platform.db import retry_on_deadlock
from commera.platform.request_keys import run_once_per_request_key
from commera.platform.roles import SHOP_OWNER_ROLES, has_app_permission
from commera.shipping import swiss_post_card


def require_label_right(delivery_note: str) -> None:
	"""A label is paid for: who only writes delivery notes orders none, neither here nor in the ERP, where it takes a Shipment."""
	frappe.has_permission("Delivery Note", doc=delivery_note, ptype="write", throw=True)
	if not has_app_permission():
		frappe.has_permission("Shipment", ptype="create", throw=True)


def may_order_labels(delivery_note: str) -> bool:
	may_write = frappe.has_permission("Delivery Note", doc=delivery_note, ptype="write")
	return bool(may_write and (has_app_permission() or frappe.has_permission("Shipment", ptype="create")))


@frappe.whitelist()
def get_label_choices(sales_order: str, delivery_note: str) -> dict:
	require_label_right(delivery_note)
	return labels.read_label_choices(sales_order, delivery_note)


@frappe.whitelist()
def get_stamp_choices(sales_order: str, delivery_note: str, weight: float) -> dict:
	require_label_right(delivery_note)
	return labels.read_stamp_choices(sales_order, delivery_note, flt(weight))


@frappe.whitelist()
def preview_stamp(sales_order: str, delivery_note: str, service: str) -> dict:
	require_label_right(delivery_note)
	return labels.preview_package_stamp(sales_order, delivery_note, service)


# Asked again after a deadlock, a stamp whose trace is already kept is refused, never ordered twice.
@frappe.whitelist(methods=["POST"])
@retry_on_deadlock
def make_label(
	sales_order: str,
	delivery_note: str,
	service: str,
	weight: float,
	price: float,
	size: str | None = None,
	options: str | list | None = None,
	instructions: str | list | None = None,
	request_key: str | None = None,
) -> dict:
	require_label_right(delivery_note)
	options, instructions = read_codes(options), read_codes(instructions)
	asked = [sales_order, delivery_note, service, flt(weight), flt(price), cstr(size), options, instructions]
	return run_once_per_request_key(
		"swiss_post_label",
		request_key,
		asked,
		lambda: labels.make_package_label(
			sales_order, delivery_note, service, weight, price, size, options, instructions
		),
	)


def read_codes(codes: str | list | None) -> list[str]:
	return [cstr(code) for code in frappe.parse_json(codes) or []] if codes else []


@frappe.whitelist(methods=["POST"])
def cancel_label(sales_order: str, delivery_note: str, shown: str, unanswered: bool = False) -> dict:
	require_label_right(delivery_note)
	return labels.cancel_package_label(sales_order, delivery_note, shown, unanswered)


@frappe.whitelist()
def print_label(sales_order: str, delivery_note: str) -> None:
	"""The label itself, shown by the browser, ready to print."""
	frappe.has_permission("Delivery Note", doc=delivery_note, ptype="read", throw=True)
	name, content = labels.read_label_file(sales_order, delivery_note)
	frappe.local.response.filename = name
	frappe.local.response.filecontent = content
	frappe.local.response.type = "download"
	frappe.local.response.display_content_as = "inline"


# -- the delivery settings ------------------------------------------------------------------------------------------------


@frappe.whitelist()
def get_card() -> dict | None:
	frappe.only_for(SHOP_OWNER_ROLES)
	return swiss_post_card.read_card()


@frappe.whitelist(methods=["POST"])
def save_account(kind: str, values: str | dict) -> dict:
	frappe.only_for(SHOP_OWNER_ROLES)
	return swiss_post_card.save_account(kind, frappe.parse_json(values) or {})


@frappe.whitelist(methods=["POST"])
def save_return_licence(licence: str) -> dict:
	"""The licence of the return labels the buyers pay at the counter (orders/return_papers.py)."""
	frappe.only_for(SHOP_OWNER_ROLES)
	return swiss_post_card.save_return_licence(licence)


@frappe.whitelist(methods=["POST"])
def check_account(kind: str) -> dict:
	frappe.only_for(SHOP_OWNER_ROLES)
	return swiss_post_card.check_account(kind)


@frappe.whitelist(methods=["POST"])
def save_prices(prices: str | dict) -> dict:
	frappe.only_for(SHOP_OWNER_ROLES)
	return swiss_post_card.save_prices(frappe.parse_json(prices) or {})


@frappe.whitelist(methods=["POST"])
def save_label_size(size: str) -> dict:
	frappe.only_for(SHOP_OWNER_ROLES)
	return swiss_post_card.save_label_size(size)
