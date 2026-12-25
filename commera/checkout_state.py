"""Checkout state, write locks, cart-to-quotation building, refresh, and versioning."""

from contextlib import contextmanager
from urllib.parse import urlencode

import frappe
from bwh_payments_core.connectors.mpesa.gateway import format_mpesa_phone_for_display
from frappe import _
from frappe.utils import getdate
from frappe.utils.data import cint, flt, sha256_hash  # //// Neoffice — fmt_money is below

from commera import customer_language, telemetry  # //// Neoffice — see get_quotation_for_cart
from commera.analytics.events import set_attribution_fields
from commera.cart_charges import (
	clear_delivery_option,
	drop_undeliverable_shipping_rule,  # //// Neoffice — see get_quotation_for_cart
	get_charge_amount,
	get_checkout_summary,
	set_charges,
)
from commera.cart_prices import apply_market, is_priced_in, price_regular_lines
from commera.cart_stock import validate_items_listed, validate_stock_available
from commera.commera_ecommerce.doctype.commera_cart.commera_cart import (
	get_max_line_quantity,
	get_quantities_by_item_code,
	get_quantities_by_source,  # //// Neoffice — see get_checkout_cart
	get_session_cart,
	get_stock_entries,  # //// Neoffice — see get_checkout_cart
	parse_attributes,
)
from commera.commera_loyalty.product import get_chosen_amounts  # //// Neoffice — see cart_needs_refresh
from commera.commera_payment_gateways.connectors import is_phone_collected
from commera.core import get_cart_quotation, get_user_by_email, is_cod, system_user_session
from commera.guest import is_guest
from commera.item_price_guard import skip_auto_item_price
from commera.localization import url
from commera.localization.formatter import email_money as fmt_money  # //// Neoffice — the shop's currency
from commera.localization.market_prices import MarketPrices
from commera.sdk.format import isolate_left_to_right
from commera.taxes.business import NAME_FIELD as BILLING_NAME_FIELD
from commera.taxes.business import TAX_ID_FIELD as BILLING_TAX_ID_FIELD
from commera.taxes.regional import india
from commera.webshop_catalog import sources  # //// Neoffice — the store and the supplier stock


class CheckoutPriceChangedError(frappe.ValidationError):
	pass


COD_TOTAL_TTL_SECONDS = 24 * 60 * 60
REVIEWED_CHECKOUT_FIELD = "custom_reviewed_checkout"
REVIEWED_TOTAL_FIELD = "custom_reviewed_total"
VERSIONED_ADDRESS_FIELDS = ("address_line1", "address_line2", "city", "state", "pincode", "country", "phone")


def cart_needs_refresh(quotation, *, for_update: bool = True) -> bool:
	server_cart = get_session_cart(for_update=for_update)
	if quotation.is_new() or not server_cart:
		return False
	if not is_priced_in(quotation, MarketPrices.current()):
		return True
	if is_sold_from_other_sources(server_cart, quotation):  # //// Neoffice — see there
		return True
	quotation_lines = [row for row in quotation.items if not row.is_free_item]
	# //// Neoffice — a gift card of another amount is the same item at another price (commera_loyalty).
	if get_chosen_amounts(server_cart.get_selected_lines()) != get_chosen_amounts(quotation_lines):
		return True
	return parse_attributes(server_cart.attributes) != parse_attributes(
		quotation.custom_cart_attributes
	) or checkout_quantities(server_cart.get_selected_lines(), "attributes") != checkout_quantities(
		quotation_lines, "custom_line_attributes"
	)


# //// Neoffice — upstream sells from one warehouse and compares quantities per item: two units moved from the store to
# the supplier leave the total as it was, so the checkout kept the old sources, and payment (validate_cart) refused a
# cart its buyer had already mended.
def is_sold_from_other_sources(server_cart, quotation) -> bool:
	"""A cart line that names no source leaves the choice to the checkout: its item is not compared."""
	lines = server_cart.get_selected_lines()
	unnamed = {row.item_code for row in lines if not row.get("warehouse")}
	named = [row for row in lines if row.item_code not in unnamed]
	ordered = [row for row in quotation.items if not row.is_free_item and row.item_code not in unnamed]
	return get_quantities_by_source(named) != get_quantities_by_source(ordered)


def checkout_quantities(rows, field):
	quantities = {}
	for row in rows:
		key = (row.item_code, tuple(sorted(parse_attributes(row.get(field)).items())))
		quantities[key] = quantities.get(key, 0) + cint(row.qty)
	return quantities


def rebuild_changed_checkout(quotation) -> str:
	if not cart_needs_refresh(quotation, for_update=False):
		return "unchanged"
	try:
		released = validate_cart_is_not_in_checkout(quotation.name)
	except frappe.ValidationError:
		frappe.clear_last_message()
		return "unchanged"
	with cart_write_lock(quotation):
		try:
			recheck_cart_checkout(quotation, released)
		except frappe.ValidationError:
			frappe.clear_last_message()
			return "unchanged"
		if not cart_needs_refresh(quotation):
			return "unchanged"
		if not get_session_cart().get_selected_lines():
			return "empty"
		get_quotation_for_cart(get_checkout_cart({}), quotation)
	return "refreshed"


@contextmanager
def cart_write_lock(quotation):
	if quotation.is_new():
		yield quotation
		return

	quotation.flags.for_update = True
	quotation.reload()
	yield quotation


@contextmanager
def checkout_payment_start_lock(quotation):
	"""Keep pending sessions locked until the new payment is validated."""
	requests = (
		[] if quotation.is_new() else get_pending_cart_payment_requests(quotation.name, for_update=True)
	)
	with cart_write_lock(quotation):
		recheck_cart_checkout(quotation, {request.name for request in requests})
		yield requests


@contextmanager
def checkout_write_lock_by_name(quotation_name: str):
	"""Lock order matching checkout_write_lock without loading the Quotation twice."""
	released = validate_cart_is_not_in_checkout(quotation_name)
	quotation = frappe.get_doc("Quotation", quotation_name, for_update=True)
	recheck_cart_checkout(quotation, released)
	yield quotation


@contextmanager
def checkout_write_lock(quotation):
	"""Lock order for every cart edit: pending payment requests, then Quotation, then Commera Cart.
	The paid hook holds its request while it waits for the Quotation, so payments resolve first."""
	released = set() if quotation.is_new() else validate_cart_is_not_in_checkout(quotation.name)
	with cart_write_lock(quotation):
		recheck_cart_checkout(quotation, released)
		yield quotation


def get_open_gateway_payment_request(quotation_name: str) -> str | None:
	for status in ("Paid", "Pending"):
		open_request = frappe.db.get_value(
			"Gateway Payment Request",
			{"ref_doctype": "Quotation", "ref_docname": quotation_name, "status": status},
			"name",
		)
		if open_request:
			return open_request

	return None


def validate_cart_is_not_in_checkout(quotation_name: str) -> set[str]:
	if not quotation_name:
		return set()

	rows = frappe.get_all(
		"Gateway Payment Request",
		filters={
			"ref_doctype": "Quotation",
			"ref_docname": quotation_name,
			"status": ("in", ["Paid", "Pending"]),
		},
		fields=["name", "status"],
		order_by="name",
	)
	if any(row.status == "Paid" for row in rows):
		refuse_paid_cart()
	pending = [frappe.get_doc("Gateway Payment Request", row.name) for row in rows if row.status == "Pending"]
	return release_cart_payment_requests(pending)


def get_pending_cart_payment_requests(quotation_name: str, *, for_update: bool = False):
	names = frappe.get_all(
		"Gateway Payment Request",
		filters={"ref_doctype": "Quotation", "ref_docname": quotation_name, "status": "Pending"},
		pluck="name",
		order_by="name",
	)
	return [frappe.get_doc("Gateway Payment Request", name, for_update=for_update) for name in names]


def release_cart_payment_requests(requests, *, keep_synced_payment: bool = False) -> set[str]:
	released = set()
	for payment_request in requests:
		if payment_request.status == "Paid":
			refuse_paid_cart()
		if payment_request.status != "Pending":
			continue
		if payment_request.release_if_unpaid():
			released.add(payment_request.name)
			continue
		if payment_request.status == "Paid":
			if keep_synced_payment:
				# Keep the order placed by the paid hook when this checkout refuses to start.
				frappe.db.commit()  # nosemgrep: frappe-manual-commit
			refuse_paid_cart()
		frappe.throw(get_payment_in_progress_message(payment_request), title=_("Checkout In Progress"))

	return released


def recheck_cart_checkout(quotation, allowed_pending: set[str], *, allow_submitted: bool = False):
	"""`allow_submitted`: a sent wholesale quote is submitted before it is paid."""
	if quotation.is_new():
		return
	if quotation.docstatus != 0 and not allow_submitted:
		refuse_paid_cart()

	requests = get_current_cart_payment_requests(quotation.name)
	if any(request.status == "Paid" for request in requests):
		refuse_paid_cart()
	for request in requests:
		# This can include uncommitted cancellations or rows already locked for payment start.
		if request.name not in allowed_pending:
			frappe.throw(get_payment_in_progress_message(request), title=_("Checkout In Progress"))


# //// Neoffice — `doctype`: an invoice paid from the account asks the same question (invoice_payments.py).
def get_current_cart_payment_requests(quotation_name: str, doctype: str = "Quotation"):
	# Use a fresh snapshot without waiting on the request row: its paid hook may need our Quotation.
	connection = frappe.database.get_db(
		socket=frappe.conf.db_socket,
		host=frappe.conf.db_host,
		port=frappe.conf.db_port,
		user=frappe.conf.db_user or frappe.conf.db_name,
		password=frappe.conf.db_password,
		cur_db_name=frappe.conf.db_name,
	)
	try:
		# //// Neoffice — Frappe 15's `get_values` builds a query that runs on the request's own connection
		# //// (`frappe.db`), not on this one: the snapshot was never fresh, and a payment committed after the
		# //// request began was missed. The query is sent on this connection. To remove with Frappe 15.
		return connection.sql(
			"select name, status, gateway, customer_phone, order_ref"
			" from `tabGateway Payment Request`"
			" where ref_doctype = %s and ref_docname = %s and status in ('Paid', 'Pending')",
			(doctype, quotation_name),
			as_dict=True,
		)
	finally:
		connection.close()


def get_payment_in_progress_message(payment_request) -> str:
	if is_phone_collected(payment_request.gateway):
		return _("We sent an M-Pesa prompt to {0}. Wait for it to end, then try again.").format(
			isolate_left_to_right(format_mpesa_phone_for_display(payment_request.customer_phone))
		)
	return _(
		"A payment is already in progress for this order. Finish or cancel it before changing your cart."
	)


def refuse_paid_cart():
	frappe.throw(
		_("This order has already been paid. Open it from your account rather than changing the cart."),
		title=_("Already Paid"),
	)


def refuse_payment(message: str, quotation: str | None = None, **context):
	details = {"quotation": quotation, "user": frappe.session.user, **context}
	frappe.log_error(
		title=f"Checkout refused: {message}"[:140],
		message="\n".join(f"{key}: {value}" for key, value in details.items()),
		reference_doctype="Quotation" if quotation else None,
		reference_name=quotation,
		defer_insert=True,
	)
	frappe.throw(message)


# //// Neoffice — a payment opened elsewhere than on the checkout (an invoice of the account) comes back where it was
# //// opened: the page it names, or None for a cart's.
def get_opening_page(reference_id: str) -> str | None:
	"""`reference_id` is the request, or the gateway's own reference."""
	doctype = "Gateway Payment Request"
	return (
		frappe.db.get_value(doctype, reference_id, "redirect_to")
		or frappe.db.get_value(doctype, {"order_ref": reference_id}, "redirect_to")
		or None
	)


def get_confirmation_url(reference_id: str, payment_mode: str | None = None) -> str:
	query = {"reference_id": reference_id}
	if payment_mode:
		query["payment_mode"] = payment_mode
	return f"{url('/account/orders/confirmation')}?{urlencode(query)}"


def validate_store_gst_address(quotation):
	if quotation.get("company_gstin") or not india.is_gst_address_missing(quotation.company):
		return
	refuse_payment(
		_("This store can't take orders right now. Please contact the store."),
		None if quotation.is_new() else quotation.name,
		reason=f"{quotation.company} is registered for GST but has no business address with its GSTIN. "
		"Add it in Settings > Taxes.",
	)


def save_cart_quotation(quotation):
	"""Persist the shopper's own cart, elevated. Saving resolves the receivable account, and ERPNext's
	account_perm_check calls frappe.has_permission("Account") directly - no ignore_permissions reaches it."""
	validate_store_gst_address(quotation)
	if quotation.is_new():
		telemetry.capture("checkout_started")
	if india.is_installed():
		if quotation.custom_is_store_pickup and india.is_gst_registered(quotation.company):
			india.keep_pickup_address_clear(quotation)
		else:
			india.use_address_without_gstin(quotation)
	with system_user_session(), skip_auto_item_price():
		quotation.flags.ignore_permissions = True
		return quotation.save()


def _generate_quotation_for_cart(cart: dict, *, defer_save: bool = False):
	cart = get_checkout_cart(cart)
	quotation = get_cart_quotation()
	if not quotation.is_new():
		validate_cart_is_not_in_checkout(quotation.name)
	return get_quotation_for_cart(cart, quotation, defer_save=defer_save)


def get_checkout_cart(cart: dict) -> dict:
	"""The server cart's ticked lines; the browser's only without a server cart, or when a guest's is empty."""
	cart = frappe.parse_json(cart) or {}
	per_source = None  # //// Neoffice
	if (server_cart := get_session_cart()) and (server_cart.lines or not is_guest()):
		cart["items"] = [
			{"variant": {"item_code": item_code}, "qty": qty}
			for item_code, qty in get_quantities_by_item_code(server_cart.get_selected_lines()).items()
		]
		# //// Neoffice — upstream checks stock per item; with several sources each one must hold its own lines.
		per_source = get_stock_entries(get_quantities_by_source(server_cart.get_selected_lines()))
	else:
		# Commera Cart checks its own lines; these are summed per item, so only the browser's are checked.
		validate_cart_quantities(cart.get("items", []))
		if is_guest():
			# A guest's browser cart can name any item code; a published product must sell it.
			validate_items_listed(
				entry.get("variant", {}).get("item_code") for entry in cart.get("items", [])
			)
	if len(cart.get("items", [])) < 1:
		frappe.throw(_("Can't checkout with empty cart"))
	validate_stock_available(per_source or cart["items"])  # //// Neoffice — see per_source above
	return cart


def validate_cart_quantities(items: list):
	"""A browser cart never passes Commera Cart's checks, and a negative line lowers the charged total."""
	max_line_quantity = get_max_line_quantity()
	for entry in items:
		qty = flt(entry.get("qty"))
		if qty != cint(qty) or not 1 <= qty <= max_line_quantity:
			frappe.throw(_("Each cart line needs a whole quantity from 1 to {0}.").format(max_line_quantity))


# //// Neoffice — with_session_cart: an order of the partner API has no cart of its own (see the line below).
def get_quotation_for_cart(
	cart: dict, unsaved_quotation_doc, *, defer_save: bool = False, with_session_cart: bool = True
):
	prices = MarketPrices.current()
	ecommerce_warehouse = frappe.get_cached_value(
		"Commera Settings", "Commera Settings", "ecommerce_warehouse"
	)
	apply_market(unsaved_quotation_doc, prices)
	customer_language.fill(
		unsaved_quotation_doc
	)  # //// Neoffice — a customer with no language gets the page's
	set_attribution_fields(unsaved_quotation_doc)
	unsaved_quotation_doc.items = []
	for item in cart["items"]:
		unsaved_quotation_doc.append(
			"items",
			{
				"item_code": item["variant"]["item_code"],
				"qty": item["qty"],
				# //// Neoffice — the source that covers it (webshop_catalog/sources.py); a server cart's lines
				# then name their own. Upstream always sells from the one e-commerce warehouse.
				"warehouse": sources.choose_warehouse(item["variant"]["item_code"], item["qty"])
				or ecommerce_warehouse,
			},
		)
	# //// Neoffice — an order of the partner API has no cart: the key owner's own lines and codes stay out of it.
	if with_session_cart and (server_cart := get_session_cart()):
		server_cart.update_quotation(unsaved_quotation_doc)
	price_regular_lines(unsaved_quotation_doc, prices)
	if defer_save:
		return unsaved_quotation_doc

	# //// Neoffice — the cart changed: a store rule that no longer takes it would fail this very save.
	drop_undeliverable_shipping_rule(unsaved_quotation_doc)

	from commera.plugin_events import get_handlers

	if get_handlers("commera_hooks", "cart_fees"):
		save_cart_quotation(unsaved_quotation_doc)
	else:
		with system_user_session(), skip_auto_item_price():
			unsaved_quotation_doc.flags.ignore_permissions = True
			unsaved_quotation_doc.run_method("set_missing_values")
			unsaved_quotation_doc.calculate_taxes_and_totals()
	# The stored option was priced for the old cart, and payment would re-quote it for the new one.
	clear_delivery_option(unsaved_quotation_doc, recalculate=False)
	set_charges(unsaved_quotation_doc)
	return save_cart_quotation(unsaved_quotation_doc)


def get_cod_total_key(quotation_name: str) -> str:
	return f"commera:cod_total:{quotation_name}"


def get_checkout_version(quotation, addresses: dict | None = None) -> str:
	"""A digest of what the buyer approves: lines, contact, addresses, pickup or delivery, and total."""
	if addresses is None:
		address_names = [
			name for name in (quotation.customer_address, quotation.shipping_address_name) if name
		]
		addresses = {}
		if address_names:
			addresses = {
				address.name: address
				for address in frappe.get_all(
					"Address",
					filters={"name": ("in", address_names)},
					fields=["name", *VERSIONED_ADDRESS_FIELDS],
				)
			}
	else:
		addresses = {
			name: frappe._dict({k: addr.get(k) for k in ("name", *VERSIONED_ADDRESS_FIELDS)})
			for name, addr in addresses.items()
		}
	content = {
		# //// Neoffice — and the source (`warehouse`): moving a line to another one is another checkout.
		"lines": [
			(
				row.item_code,
				flt(row.qty),
				flt(row.rate),
				row.warehouse,
				parse_attributes(row.get("custom_line_attributes")),
			)
			for row in quotation.items
		],
		"attributes": parse_attributes(quotation.get("custom_cart_attributes")),
		"currency": quotation.currency,
		"email": quotation.contact_email,
		"billing_address": addresses.get(quotation.customer_address),
		"shipping_address": addresses.get(quotation.shipping_address_name),
		"pickup": (cint(quotation.custom_is_store_pickup), quotation.custom_store),
		"delivery_option": quotation.custom_delivery_option,
		"billing_identity": (quotation.get(BILLING_NAME_FIELD), quotation.get(BILLING_TAX_ID_FIELD)),
		"total": flt(quotation.grand_total),
	}
	if quotation.get("commera_b2b_po_no"):
		content["po_no"] = quotation.commera_b2b_po_no
	return sha256_hash(frappe.as_json(content))


def validate_checkout_version(quotation, expected_version: str | None):
	if expected_version is not None and expected_version != get_checkout_version(quotation):
		frappe.throw(
			_("Your checkout has changed. Please review it before placing your order."),
			title=_("Checkout Changed"),
			exc=CheckoutPriceChangedError,
		)


def save_cod_review(quotation_name: str, reviewed_total: float | None, *, quotation=None):
	"""Every cash on delivery start writes it, so an ordinary start (None) clears an earlier agent's review."""
	reviewed_version = None
	if reviewed_total is not None:
		reviewed_version = get_checkout_version(quotation or frappe.get_doc("Quotation", quotation_name))
	frappe.db.set_value(
		"Quotation",
		quotation_name,
		{REVIEWED_CHECKOUT_FIELD: reviewed_version, REVIEWED_TOTAL_FIELD: flt(reviewed_total)},
		update_modified=False,
	)


def validate_reviewed_checkout(quotation):
	"""Cash on delivery an agent started from a reviewed checkout must still be that checkout."""
	reviewed_version = quotation.get(REVIEWED_CHECKOUT_FIELD)
	if reviewed_version and reviewed_version != get_checkout_version(quotation):
		frappe.throw(
			_("Your checkout has changed. Please review it before placing your order."),
			title=_("Checkout Changed"),
			exc=CheckoutPriceChangedError,
		)


def validate_cod_total(quotation):
	# Placement re-prices for cash on delivery; a discount that ran out since checkout must not raise it quietly.
	confirmed_total = get_confirmed_cod_total(quotation)
	if confirmed_total is None:
		return
	total = get_charge_amount(quotation)
	precision = quotation.precision("grand_total")
	if flt(confirmed_total, precision) == flt(total, precision):
		return
	frappe.throw(
		_("Your order total has changed to {0}. Please review it before placing your order.").format(
			fmt_money(total, currency=quotation.currency)
		),
		title=_("Order Total Changed"),
		exc=CheckoutPriceChangedError,
	)


def get_confirmed_cod_total(quotation) -> float | None:
	"""A reviewed checkout keeps its total on the quotation, so a lost cache key cannot skip the check."""
	if quotation.get(REVIEWED_CHECKOUT_FIELD):
		return flt(quotation.get(REVIEWED_TOTAL_FIELD))
	return frappe.cache.get_value(get_cod_total_key(quotation.name))


def get_payable_total(quotation, payment_mode: str) -> float:
	if is_cod(payment_mode):
		return get_checkout_summary(quotation)["cash_on_delivery"]["total"]
	return get_charge_amount(quotation)


def copy_purchase_order(sales_order, quotation):
	# //// Neoffice — a quote may be anybody's now: the number its buyer gave is on the order too
	asked = quotation.get("commera_is_wholesale") or quotation.get("commera_is_b2b_quote")
	if asked and quotation.get("commera_b2b_po_no"):
		sales_order.po_no = quotation.commera_b2b_po_no
		sales_order.po_date = getdate()


def set_delivery_date(sales_order):
	# //// Neoffice — a line sold from a source is dated by that source's delay (webshop_catalog/sources.py)
	sources.set_delivery_dates(sales_order)
	# ERPNext fills these only for order type "Sales"; drop-ship Purchase Orders copy them into Required By.
	sales_order.delivery_date = sales_order.delivery_date or sales_order.transaction_date or getdate()
	for item in sales_order.items:
		item.delivery_date = item.delivery_date or sales_order.delivery_date


def fix_payment_schedule_dates(doc):
	today = getdate()
	for term in doc.get("payment_schedule", []):
		# //// Neoffice — the date can be text (an order mapped from its cart), which upstream compares to a
		# date: with default terms of payment a paid cart never became an order.
		if term.due_date and getdate(term.due_date) < today:
			term.due_date = today


def stamp_order_owner(sales_order, shopper: str) -> None:
	"""Hand the order back to the shopper who bought it: insert() runs as Administrator (see
	system_user_session), and every post-purchase screen gates on owner == frappe.session.user."""
	if not shopper or shopper == sales_order.owner:
		return
	sales_order.db_set("owner", shopper, update_modified=False)


def get_order_shopper(quotation) -> str | None:
	# Guest carts have no shopper account; resolve contact email so webhooks and staff syncs never own it.
	if quotation.custom_guest_cart_key:
		return None
	if shopper := get_user_by_email(quotation.contact_email):
		return shopper
	return None if is_guest() or frappe.session.user == "Administrator" else frappe.session.user
