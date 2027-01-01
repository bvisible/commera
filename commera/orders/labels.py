# //// Neoffice — added file (no upstream equivalent)
"""The Swiss Post label of a parcel being packed (commera/shipping/swiss_post.py makes it).

A label is made before the parcel leaves, and making it ships nothing: the parcel stays « Packing » and its label waits on a
`Shipment`, the document the ERP already keeps for a carrier. Shipping the parcel then sends its number to the buyer
(orders/fulfilment_actions.py).

A stamp is charged when it is ordered. Its Shipment is therefore kept before Swiss Post is asked, and a package never has two:
an answer that did not come stays on the package until the merchant has looked at WebStamp (cancel_package_label)."""

import frappe
from frappe import _
from frappe.utils.data import cint, cstr, flt

from commera.checkout.cod import COD_PAYMENT_MODE
from commera.orders.packages import log_fulfilment_event, read_package_shipments
from commera.orders.picking import (
	get_linked_shipment_doc,
	get_package_number,
	lock_sales_order,
	validate_package_dn,
)
from commera.platform.session import system_user_session
from commera.refunds import SHIPPING_WAIT, order_money_lock
from commera.shipping import swiss_post
from commera.shipping.fulfilment import get_delivery_weight, new_shipment
from commera.shipping.item_specs import get_shipping_specs, get_weight_in_kg
from commera.shipping.shipment import book, cancel_booking
from commera.shipping.utils import get_address_payload
from commera.shipping.waiting_labels import is_unanswered_stamp

HEAVIEST_PARCEL_KG = 30
LEAST_DECLARED_VALUE = 0.01


def is_offered(order) -> bool:
	"""Whether this order's parcels can leave with a Swiss Post label. An address abroad needs customs papers, which these
	labels do not carry; cash is never collected with them."""
	if not swiss_post.is_installed() or order.get("custom_ecommerce_payment_mode") == COD_PAYMENT_MODE:
		return False
	address = order.get("shipping_address_name") or order.get("customer_address")
	if not address or frappe.db.get_value("Address", address, "country") != swiss_post.HOME_COUNTRY:
		return False
	return bool(get_kinds())


def get_kinds() -> list[str]:
	return [kind for kind in (swiss_post.PARCEL, swiss_post.STAMP) if swiss_post.get_account(kind)]


# -- what the window shows ------------------------------------------------------------------------------------------------


def read_label_choices(sales_order: str, delivery_note: str) -> dict:
	order, dn = read_package(sales_order, delivery_note)
	require_offered(order)
	kinds = get_kinds()
	specs = get_shipping_specs({cstr(row.item_code) for row in dn.items})
	return {
		"weight": get_delivery_weight(dn, specs),
		"weight_is_known": all(
			get_weight_in_kg(row.total_weight, row.weight_uom) or specs[cstr(row.item_code)]["weight"]
			for row in dn.items
		),
		"heaviest": HEAVIEST_PARCEL_KG,
		"kinds": kinds,
		"currency": swiss_post.CURRENCY,
		"size": swiss_post.get_settings().label_size or swiss_post.DEFAULT_LABEL_SIZE,
		"services": read_services(order) if swiss_post.PARCEL in kinds else [],
		"sender": describe_address(get_origin(dn)),
		"recipient": describe_address(get_destination(dn), dn.customer_name),
	}


def read_services(order) -> list[dict]:
	supplements = swiss_post.get_swiss_post().get_supplements()
	services = []
	for code in swiss_post.SERVICES:
		rules = swiss_post.get_swiss_post().get_rules(code)
		services.append(
			{
				**swiss_post.describe_service(code),
				"chosen_by_buyer": is_chosen_by_buyer(order, code),
				"tiers": swiss_post.get_price_tiers(code),
				"sizes": rules["sizes"],
				"options": [
					{
						"code": option,
						"label": swiss_post.describe_option(option),
						"price": supplements[option],
					}
					for option in rules["options"]
				],
				"instructions": [
					{"code": option, "label": _(text)} for option, text in rules["instructions"].items()
				],
			}
		)
	return services


def is_chosen_by_buyer(order, service: str) -> bool:
	"""The delivery option of the order carries the name Swiss Post gives this service."""
	return service.casefold() in cstr(order.get("custom_delivery_option")).casefold()


def read_stamp_choices(sales_order: str, delivery_note: str, weight: float) -> dict:
	order, dn = read_package(sales_order, delivery_note)
	require_offered(order)
	account = swiss_post.require_account(swiss_post.STAMP)
	with system_user_session():
		stamps = swiss_post.get_stamps(account.name)
	return {
		"stamps": stamps,
		"suggested": swiss_post.suggest_stamps(stamps, weight),
		"for_real": account.environment == "Production",
	}


def preview_package_stamp(sales_order: str, delivery_note: str, service: str) -> dict:
	"""What Swiss Post will print, address included. It charges nothing for a preview."""
	order, dn = read_package(sales_order, delivery_note)
	require_offered(order)
	account = swiss_post.require_account(swiss_post.STAMP)
	recipient = swiss_post.get_recipient(get_address_payload(get_destination(dn), dn.customer_name))
	with system_user_session():
		stamp = swiss_post.get_stamp(account.name, service)
		answer = swiss_post.get_swiss_post().preview_stamp(account.name, stamp, recipient)
	if not answer.get("success"):
		swiss_post.refuse(answer)
	return {"image": answer["image_data"], "price": flt(answer.get("price")) or stamp["price"]}


def read_package(sales_order: str, delivery_note: str) -> tuple:
	frappe.has_permission("Sales Order", doc=sales_order, ptype="read", throw=True)
	frappe.has_permission("Delivery Note", doc=delivery_note, ptype="read", throw=True)
	dn = frappe.get_doc("Delivery Note", delivery_note)
	require_same_order(dn, sales_order)
	return frappe.get_doc("Sales Order", sales_order), dn


def require_same_order(dn, sales_order: str) -> None:
	if cint(dn.is_return) or any(cstr(row.against_sales_order) != cstr(sales_order) for row in dn.items):
		frappe.throw(_("Package {0} does not belong to order {1}.").format(dn.name, sales_order))


def require_offered(order) -> None:
	if not is_offered(order):
		frappe.throw(
			_("Swiss Post labels are for parcels delivered in Switzerland, once your account is linked.")
		)


def get_destination(dn) -> str:
	return dn.shipping_address_name or dn.customer_address


def get_origin(dn) -> str | None:
	from frappe.contacts.doctype.address.address import get_company_address

	return dn.company_address or get_company_address(dn.company).company_address


def describe_address(address: str | None, person: str | None = None) -> list[str]:
	"""The lines of a parcel label, in its order: who, the street with its number, the postal code and the place."""
	if not address:
		return []
	payload = get_address_payload(address, person)
	place = f"{cstr(payload['pincode'])} {cstr(payload['city'])}"
	lines = (swiss_post.get_parcel_recipient(payload), payload["line1"], place)
	return [line for line in (cstr(part).strip() for part in lines) if line]


# -- making, printing and cancelling a label ------------------------------------------------------------------------------


def make_package_label(
	sales_order: str,
	delivery_note: str,
	service: str,
	weight: float,
	price: float,
	size: str | None = None,
	options: list | None = None,
	instructions: list | None = None,
) -> dict:
	"""One label for one parcel being packed. The price is the one the merchant read: a label is never made at another.
	The order is held to the end: a stamp is committed midway, and nobody touches its package while Swiss Post answers."""
	frappe.has_permission("Delivery Note", doc=delivery_note, ptype="write", throw=True)
	with order_money_lock(sales_order, wait=SHIPPING_WAIT):
		return make_held_label(
			sales_order, delivery_note, service, weight, price, size, options or [], instructions or []
		)


def make_held_label(
	sales_order: str,
	delivery_note: str,
	service: str,
	weight: float,
	price: float,
	size: str | None,
	options: list,
	instructions: list,
) -> dict:
	order = lock_sales_order(sales_order)
	dn = validate_package_dn(order.name, delivery_note)
	validate_can_be_labelled(order, dn)
	if flt(weight) <= 0:
		frappe.throw(_("Enter the weight of the parcel."))
	pkg_no = get_package_number(order.name, dn.name)

	try:
		with system_user_session():
			details = get_details(service, weight, size, options, instructions)
			require_same_price(price, details["price"])
			booking = book(new_labelled_shipment(order, dn, details).name)
	except swiss_post.StampUncertainError:
		log_fulfilment_event(
			order.name,
			_("Swiss Post did not answer for the stamp of Package {0} · look at WebStamp first").format(
				pkg_no
			),
			"lucide-circle-pause",
			detail=details["title"],
		)
		frappe.db.commit()  # nosemgrep: frappe-manual-commit -- the refusal below undoes the request, not this trace
		raise

	log_fulfilment_event(
		order.name,
		_("Swiss Post label made for Package {0} · {1}").format(
			pkg_no, f"{swiss_post.CURRENCY} {details['price']:.2f}"
		),
		"lucide-printer",
		detail=booking["awb"],
	)
	return {"package_no": pkg_no, "tracking_number": booking["awb"]}


def validate_can_be_labelled(order, dn) -> None:
	require_offered(order)
	if dn.docstatus != 0:
		frappe.throw(_("A label is made while the package is being packed."))
	if cint(dn.custom_fulfilment_on_hold):
		frappe.throw(_("Release the hold on this package before making its label."))
	# A locking read: a second request that waited for its turn would read the package as it was before the first one.
	if shipment := read_package_shipments([dn.name], for_update=True).get(dn.name):
		if is_unanswered_stamp(shipment):
			frappe.throw(
				_(
					"A stamp was already asked for this package, and Swiss Post has not answered. Look at your WebStamp"
					" account first."
				)
			)
		if not shipment.get("custom_label_details"):
			frappe.throw(
				_("This package already has the shipment {0}. Cancel it before you make a label.").format(
					shipment.name
				)
			)
		frappe.throw(_("This package already has its label."))
	destination = frappe.db.get_value(
		"Address", get_destination(dn), ["country", "address_line1", "pincode", "city"], as_dict=True
	)
	if not destination or destination.country != swiss_post.HOME_COUNTRY:
		frappe.throw(_("Swiss Post labels are for parcels delivered in Switzerland."))
	# The ERP's app looks at it too, but only once the stamp is charged.
	if not all(cstr(destination[field]).strip() for field in ("address_line1", "pincode", "city")):
		frappe.throw(
			_("Complete the delivery address first: a label needs its street, its postal code and its city.")
		)


def get_details(service: str, weight: float, size: str | None, options: list, instructions: list) -> dict:
	"""What the label is, kept on its Shipment (custom_label_details)."""
	if swiss_post.is_stamp(service):
		return get_stamp_details(service, weight)
	return get_parcel_details(service, weight, size, options, instructions)


def require_same_price(seen: float, current: float) -> None:
	if round(current * 100) != round(flt(seen) * 100):
		frappe.throw(
			_("The price changed: it is now {0}. Check it and try again.").format(
				f"{swiss_post.CURRENCY} {current:.2f}"
			)
		)


def get_parcel_details(
	service: str, weight: float, size: str | None, options: list, instructions: list
) -> dict:
	if service not in swiss_post.SERVICES:
		frappe.throw(_("Choose how the parcel leaves."))
	if flt(weight) > HEAVIEST_PARCEL_KG:
		frappe.throw(_("Swiss Post carries parcels up to {0} kg.").format(HEAVIEST_PARCEL_KG))
	rules = swiss_post.get_swiss_post().get_rules(service)
	size = size or swiss_post.get_settings().label_size or swiss_post.DEFAULT_LABEL_SIZE
	title = swiss_post.describe_service(service)["title"]
	refused = [option for option in options if option not in rules["options"]]
	refused += [option for option in instructions if option not in rules["instructions"]]
	if size not in rules["sizes"] or refused:
		frappe.throw(_("{0} does not take this size or this option.").format(title))
	return {
		"kind": swiss_post.PARCEL,
		"service": service,
		"title": title,
		"size": size,
		"options": sorted(set(options)),
		"instructions": sorted(set(instructions)),
		"weight": flt(weight, 3),
		"price": swiss_post.get_parcel_price(service, weight, sorted(set(options))),
	}


def get_stamp_details(service: str, weight: float) -> dict:
	stamp = swiss_post.get_stamp(swiss_post.require_account(swiss_post.STAMP).name, service, fresh=True)
	if flt(weight) > stamp["up_to"]:
		frappe.throw(_("{0} carries up to {1} kg.").format(stamp["name"], flt(stamp["up_to"])))
	return {
		"kind": swiss_post.STAMP,
		"service": service,
		"title": stamp["name"],
		"size": None,
		"weight": flt(weight, 3),
		"price": stamp["price"],
	}


def new_labelled_shipment(order, dn, details: dict):
	shipment = new_shipment(dn, origin=dn.company_address, delivery_address=get_destination(dn))
	shipment.shipment_parcel[0].weight = details["weight"]
	shipment.update(
		{
			# The ERP refuses a parcel worth nothing, as a gift or a replacement is.
			"value_of_goods": max(flt(shipment.value_of_goods), LEAST_DECLARED_VALUE),
			"custom_sales_order": order.name,
			"custom_shipping_provider": swiss_post.get_profile(),
			"custom_service_code": details["service"],
			"custom_label_details": frappe.as_json(details, indent=None),
		}
	)
	shipment.append("shipment_delivery_note", {"delivery_note": dn.name})
	return shipment.insert()


def cancel_package_label(sales_order: str, delivery_note: str, shown: str, unanswered: bool) -> dict:
	"""Throws the label away: the package can be changed, or get another one. Swiss Post is told nothing, and a stamp stays
	charged. A stamp that never came back goes the same way, once the merchant has looked at WebStamp.

	`shown` and `unanswered` are the shipment and the state the merchant read: the answer may have come since, and « I have
	looked » would throw a good stamp away."""
	frappe.has_permission("Delivery Note", doc=delivery_note, ptype="write", throw=True)
	order = lock_sales_order(sales_order)
	dn = validate_package_dn(order.name, delivery_note)
	shipment = get_labelled_shipment(dn.name)
	if dn.docstatus != 0:
		frappe.throw(_("This package has already been shipped."))
	is_unanswered = is_unanswered_stamp(shipment)
	if (shipment.name, is_unanswered) != (shown, unanswered):
		frappe.throw(
			_("The label of this package changed in the meantime. Look at it again before you cancel it.")
		)
	with system_user_session():
		if is_unanswered:
			swiss_post.give_up_stamp(shipment)
		else:
			cancel_booking(shipment.name)
	dn.db_set("custom_label_printed_at", None)
	event = (
		_("WebStamp checked for Package {0}: another label can be made")
		if is_unanswered
		else _("Swiss Post label of Package {0} cancelled")
	)
	log_fulfilment_event(
		order.name,
		event.format(get_package_number(order.name, dn.name)),
		"lucide-ban",
		detail=shipment.awb_number,
	)
	return {"cancelled": True}


def get_labelled_shipment(delivery_note: str):
	shipment = get_linked_shipment_doc(delivery_note)
	if not shipment or not shipment.get("custom_label_details"):
		frappe.throw(_("This package has no Swiss Post label."))
	return shipment


def read_label_file(sales_order: str, delivery_note: str) -> tuple[str, bytes]:
	"""The name and the content of the label to print."""
	read_package(sales_order, delivery_note)
	shipment = get_labelled_shipment(delivery_note)
	if is_unanswered_stamp(shipment):
		frappe.throw(_("Swiss Post has not answered for this stamp: there is nothing to print."))
	# The label hangs on the Shipment, or on the ERP's stamp order: neither is a document a shop's admin may read.
	file = frappe.db.get_value("File", {"file_url": shipment.custom_label_url}, "name")
	if not file:
		frappe.throw(_("The file of this label was deleted. Cancel the label and make another one."))
	document = frappe.get_doc("File", file)
	return document.file_name, document.get_content()
