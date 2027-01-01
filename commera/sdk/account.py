from urllib.parse import urlencode

import frappe
from frappe import _
from frappe.query_builder import DocType
from frappe.query_builder.functions import Count
from frappe.utils.data import cint, cstr
from pypika import Order

from commera import account_papers, neo_core, pickup_places  # //// Neoffice
from commera.checkout.addresses import add_customer_address, delete_shopper_address
from commera.checkout.guest import is_guest
from commera.commera_b2b.offline import get_payment_help  # //// Neoffice
from commera.commera_loyalty.account import (  # //// Neoffice
	get_left_on_card,
	get_order_cards,
	is_waiting_for_cards,
)
from commera.commera_loyalty.buyer import get_order_points  # //// Neoffice
from commera.commera_loyalty.card_page import add_order_card_looks  # //// Neoffice
from commera.customers.addresses import get_address_docs, get_recipient_name, is_shoppers_address
from commera.customers.party import get_party
from commera.customers.sign_in import validate_user_names
from commera.localization import street  # //// Neoffice — the Swiss address key (street.py)
from commera.neo_order_access import is_read_by_buyer  # //// Neoffice
from commera.orders import exchanges, return_requests  # //// Neoffice
from commera.orders.access import (
	CUSTOMER_ACCESS,  # //// Neoffice
	FULL_ACCESS,
	LIMITED_ACCESS,
	OWNER_ACCESS,
	email_order_link,
	get_order_access,
	get_shopper_order_condition,
	validate_document_access,
)
from commera.orders.invoicing import read_order_invoices
from commera.orders.pickup import get_pickup_store
from commera.orders.refunds import cancel_shopper_order
from commera.orders.return_window import get_next_return_by

# //// Neoffice — upstream's return_items left out: a return is asked for (return_requests.py).
from commera.orders.returns import get_returned_items_map, read_return_windows
from commera.platform.db import retry_on_deadlock
from commera.plugins.fields import get_plugin_fieldnames, validate_plugin_fieldnames
from commera.sdk.orders import read_order_results
from commera.sdk.types import (
	CustomerAddress,
	CustomerProfile,
	OrderTracking,
	ReturnOptions,
	ShopperOrder,
	ShopperOrderDetail,
	ShopperOrderPage,
)
from commera.shipping.tracking import read_order_tracking

__all__ = [
	"cancel_order",
	"cancel_return_request",  # //// Neoffice
	"delete_address",
	"get_invoice_url",
	"get_order",
	"get_order_tracking",
	"get_profile",
	"get_return_options",
	"list_addresses",
	"list_orders",
	"request_return",
	"save_address",
	"send_order_link",
	"update_profile",
]

ADDRESS_FIELDS = (
	"address_title",
	"address_type",
	"address_line1",
	"address_line2",
	"city",
	"state",
	"pincode",
	"country",
	"phone",
	"email_id",
	"is_primary_address",
	"is_shipping_address",
)
MAX_ORDER_PAGE_SIZE = 50
LIMITED_LINK_HIDDEN_FIELDS = ("shipping_address", "email", "phone", "payment_mode", "payment_receipt")
LIMITED_LINK_HIDDEN_ATTRIBUTES = ("recipient_name", "recipient_email", "recipient_message")


def get_shopper() -> str:
	if is_guest():
		raise frappe.PermissionError(_("Please sign in."))
	return frappe.session.user


def get_profile() -> CustomerProfile:
	user = frappe.db.get_value(
		"User", get_shopper(), ["email", "first_name", "last_name", "full_name", "mobile_no"], as_dict=True
	)
	return {
		"email": user.email,
		"first_name": user.first_name,
		"last_name": user.last_name,
		"full_name": user.full_name,
		"phone": user.mobile_no,
	}


def update_profile(
	first_name: str, last_name: str | None = None, phone: str | None = None
) -> CustomerProfile:
	"""None leaves a field as it is. The User doc validates the phone number."""
	user = frappe.get_doc("User", get_shopper())
	values = {"first_name": first_name, "last_name": last_name, "mobile_no": phone}
	user.update({fieldname: cstr(value).strip() for fieldname, value in values.items() if value is not None})
	validate_user_names(user.first_name, user.last_name)
	user.save()
	return get_profile()


def list_addresses() -> list[CustomerAddress]:
	"""Addresses of the shopper's Customer. Reading never creates the Customer."""
	party = get_party(get_shopper(), create=False)
	return [get_address_result(address, party) for address in get_address_docs(party)] if party else []


@retry_on_deadlock
def save_address(address: dict) -> CustomerAddress:
	"""Update the shopper's own address when `name` is set, else add one to their Customer."""
	values = {fieldname: address.get(fieldname) for fieldname in ADDRESS_FIELDS if fieldname in address}
	plugin_fields = address.get("plugin_fields") or {}
	if not isinstance(plugin_fields, dict):
		frappe.throw(_("Send plugin_fields as an object."))
	validate_plugin_fieldnames("Address", plugin_fields)
	values |= plugin_fields
	if name := address.get("name"):
		doc = get_own_address(name)
		street.add_form_values(values, address, doc)  # //// Neoffice — what a Swiss form sends
		doc.update(values)
		# Guest checkouts file addresses the shopper does not own; the Customer link is the ownership check.
		doc.save(ignore_permissions=True)
		party = get_party(get_shopper(), create=False)
	else:
		values["address_type"] = values.get("address_type") or "Shipping"
		values["address_title"] = values.get("address_title") or get_profile()["full_name"]
		street.add_form_values(values, address)  # //// Neoffice
		party = get_party(get_shopper())
		doc = add_customer_address(party.name, values)
	return get_address_result(doc, party)


def get_own_address(name: str):
	if not is_shoppers_address(name):
		frappe.throw(_("Address {0} not found").format(name), frappe.DoesNotExistError)
	neo_core.validate_address_is_theirs_alone(name)  # //// Neoffice — see neo_core
	return frappe.get_doc("Address", name)


def delete_address(name: str) -> None:
	delete_shopper_address(name)


def get_address_result(address, party=None) -> CustomerAddress:
	result = {"name": address.name, **{fieldname: address.get(fieldname) for fieldname in ADDRESS_FIELDS}}
	result["recipient_name"] = get_recipient_name(address, party)
	for fieldname in ("is_primary_address", "is_shipping_address"):
		result[fieldname] = bool(cint(result[fieldname]))
	result["plugin_fields"] = {
		fieldname: address.get(fieldname) for fieldname in get_plugin_fieldnames("Address")
	}
	# //// Neoffice — the street and its number, apart and joined.
	return street.add_street_keys(result, address)


def list_orders(page: int = 1, page_size: int = 10) -> ShopperOrderPage:
	"""Newest first: the shopper's orders and guest orders placed with their email."""
	page, page_size = max(cint(page), 1), min(max(cint(page_size), 1), MAX_ORDER_PAGE_SIZE)
	sales_order = DocType("Sales Order")
	condition = get_shopper_order_condition(get_shopper())
	total = frappe.qb.from_(sales_order).select(Count("*")).where(condition).run()[0][0]
	names = (
		frappe.qb.from_(sales_order)
		.select(sales_order.name)
		.where(condition)
		.orderby(sales_order.creation, order=Order.desc)
		.limit(page_size)
		.offset((page - 1) * page_size)
		.run(pluck=True)
	)
	orders = read_order_results(names, (), include_tags=False)
	return {
		"orders": [without_staff_fields(orders[cstr(name)]) for name in names],
		"total": total,
		"page": page,
		"page_size": page_size,
	}


def get_order(name: str, key: str | None = None) -> ShopperOrderDetail:
	access = validate_order_read(name, key)  # //// Neoffice
	order = without_staff_fields(read_order_results([name], (), include_tags=False)[cstr(name)])
	order["pickup_store"] = None
	if order["is_store_pickup"] and access != LIMITED_ACCESS:
		order["pickup_store"] = get_pickup_store(frappe.get_cached_doc("Sales Order", name))
	if access == LIMITED_ACCESS:
		order.update(dict.fromkeys(LIMITED_LINK_HIDDEN_FIELDS))
		order["items"] = [without_gift_recipient(item) for item in order["items"]]
	# //// Neoffice — a transfer or account order says how it is paid; a limited link has no method, so nothing.
	# //// Neoffice — points earned, codes bought, what is left on the card: its buyer's, never shown to the staff.
	reads_codes = is_read_by_buyer(name, get_order_access(name, key))
	loyalty = get_order_points(name) if reads_codes and access in (OWNER_ACCESS, CUSTOMER_ACCESS) else None
	add_order_card_looks(name, order["items"])  # //// Neoffice — a gift card shows itself (commera_loyalty)
	return {
		**order,
		**get_payment_help(name, order.get("payment_mode")),
		"pickup": None if access == LIMITED_ACCESS else get_order_pickup(name),  # //// Neoffice
		"loyalty": loyalty,
		"gift_cards": get_order_cards(name) if reads_codes else [],  # //// Neoffice
		"gift_cards_due": is_waiting_for_cards(order),  # //// Neoffice
		"gift_card_left": get_left_on_card(name) if reads_codes else None,  # //// Neoffice
		"exchange_of": exchanges.read_first_order(name),  # //// Neoffice
		"access": access,
	}


def get_order_pickup(name: str) -> dict | None:
	"""//// Neoffice — the place an order is collected from, as its buyer reads it (pickup_places.py)."""
	is_pickup, store = frappe.db.get_value("Sales Order", name, ["custom_is_store_pickup", "custom_store"])
	return pickup_places.describe_place(store) if is_pickup else None


def validate_order_read(name: str, key: str | None) -> str:
	"""//// Neoffice — the access level of an order this session may read. CUSTOMER_ACCESS skips
	validate_document_access, which also opens returns and cancels: those stay the shopper's."""
	access = get_order_access(name, key)
	if access != CUSTOMER_ACCESS:
		validate_document_access("Sales Order", name, key)
	return access or FULL_ACCESS


def get_own_order(name: str) -> str:
	get_shopper()
	if get_order_access(name) != OWNER_ACCESS:
		frappe.throw(_("Order {0} not found").format(name), frappe.DoesNotExistError)
	return cstr(name)


def cancel_order(name: str) -> ShopperOrderDetail:
	cancel_shopper_order(get_own_order(name))
	return get_order(name)


# //// Neoffice — the reasons and the switch are read by return_requests.py
def get_return_options(name: str) -> ReturnOptions:
	name = get_own_order(name)
	returned = get_returned_items_map(name)
	windows = read_return_windows(name)
	return_by = get_next_return_by(windows)
	return {
		"can_return": bool(return_by) and return_requests.takes_requests(),  # //// Neoffice
		"return_by": return_by,
		"reasons": return_requests.get_reasons(),  # //// Neoffice — in the shopper's language
		"returned_items": returned["returned_items"],
		"eligible": returned["eligible"],
		"windows": windows,
		"pending_items": returned["returned_items_in_draft"],
		**return_requests.describe_options(name, list(returned["eligible"])),  # //// Neoffice
	}


# //// Neoffice — upstream wrote a draft return note: the shopper asks, with a word and photos, and the store answers.
def request_return(
	name: str, items: list[dict], word: str | None = None, photos: list[str] | None = None
) -> ReturnOptions:
	return_requests.create_requests(get_own_order(name), items, word, photos)
	return get_return_options(name)


# //// Neoffice — added
def cancel_return_request(name: str, request: str) -> ReturnOptions:
	name = get_own_order(name)
	return_requests.cancel_request(cstr(request), name)
	return get_return_options(name)


def get_invoice_url(name: str) -> str | None:
	# Credit notes carry the order link too; only the newest Sales Invoice is the order's invoice.
	invoices = read_order_invoices(get_own_order(name))
	if not invoices:
		return None
	print_format = account_papers.get_format_of_invoice(invoices[0])  # //// Neoffice — the ERP's own invoice
	query = urlencode({"doctype": "Sales Invoice", "name": invoices[0], "format": print_format})
	return f"/api/method/frappe.utils.print_format.download_pdf?{query}"


def get_order_tracking(name: str, key: str | None = None) -> OrderTracking:
	validate_order_read(name, key)  # //// Neoffice
	return read_order_tracking(cstr(name))


def send_order_link(order_number: str, email: str) -> str:
	return email_order_link(order_number, email)


def without_gift_recipient(item: dict) -> dict:
	attributes = item.get("attributes") or {}
	return {
		**item,
		"attributes": {
			key: value for key, value in attributes.items() if key not in LIMITED_LINK_HIDDEN_ATTRIBUTES
		},
	}


def without_staff_fields(order) -> ShopperOrder:
	return {key: value for key, value in order.items() if key != "tags"}
