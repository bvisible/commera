"""Wholesale quotes backed by submitted ERPNext Sales Quotations (`order_type="Sales"`)."""

from copy import deepcopy
from functools import partial

import frappe
from bwh_payments_core.currency import to_minor_units
from erpnext.accounts.party import render_address
from erpnext.stock.doctype.item import item as erpnext_item  # //// Neoffice
from frappe import _
from frappe.translate import print_language
from frappe.utils import add_days, cint, cstr, flt, fmt_money, get_datetime, getdate, nowdate  # //// Neoffice
from frappe.utils.data import sha256_hash

from commera import (
	shop,  # //// Neoffice
	telemetry,
)
from commera.analytics import carts as cart_records  # //// Neoffice — see revise_quote
from commera.analytics.events import log_purchase, set_attribution_fields

# //// Neoffice — a quote for any buyer: who asks, who opens it, how long it holds (modules of ours).
from commera.b2b import quote_access, quote_destination, quote_party
from commera.b2b.quote_party import write_requester
from commera.b2b.quote_settings import get_new_valid_till, takes_requests
from commera.b2b.settings import (
	get_buyer_customer,  # //// Neoffice
	get_wholesale_customer,
	is_b2b_enabled,
	is_reseller,  # //// Neoffice
	plain_line,  # //// Neoffice
	plain_text,  # //// Neoffice
)
from commera.cart_charges import (
	CART_CHARGE_FIELD,
	add_cod_charge,
	get_charge_amount,
	get_checkout_summary,
	get_cod_charge,
	has_nothing_to_ship,  # //// Neoffice
	keep_shipping_rule_last,
)
from commera.cart_prices import (
	apply_market,
	describe_items,  # //// Neoffice
	get_document_market,
	price_regular_lines,
)
from commera.cart_taxes import apply_address_tax_category, apply_market_taxes  # //// Neoffice — the first
from commera.checkout_state import (
	COD_TOTAL_TTL_SECONDS,
	REVIEWED_CHECKOUT_FIELD,
	REVIEWED_TOTAL_FIELD,
	CheckoutPriceChangedError,
	copy_purchase_order,
	fix_payment_schedule_dates,
	get_checkout_version,
	get_cod_total_key,
	get_confirmation_url,
	get_order_shopper,
	get_payable_total,
	get_pending_cart_payment_requests,
	refuse_paid_cart,
	refuse_payment,
	release_cart_payment_requests,
	save_cod_review,
	set_delivery_date,
	stamp_order_owner,
	validate_cart_is_not_in_checkout,
	validate_store_gst_address,
)
from commera.commera_b2b.offline import ACCOUNT, is_offline, remember_offline_choice  # //// Neoffice
from commera.commera_ecommerce.doctype.commera_cart.commera_cart import (
	clear_ordered_cart,
	get_session_cart,
	parse_attributes,
)
from commera.commera_payment_gateways.connectors import (
	PROFILE_DOCTYPE,  # //// Neoffice — see place_quote_offline_order
	get_available_payment_modes,
	is_phone_collected,
	resolve_payment_mode,
)
from commera.compat import _make_sales_order
from commera.core import (
	COD_PAYMENT_MODE,
	get_established_customer,  # //// Neoffice
	get_user_email,
	is_cod,
	system_user_session,
)
from commera.guest import get_guest_cart_key, is_guest  # //// Neoffice
from commera.item_price_guard import skip_auto_item_price
from commera.list_query import matches_condition, parse_list_conditions
from commera.localization import street  # //// Neoffice — see format_address_summary
from commera.localization.address_countries import AddressCountries
from commera.localization.country_switcher import (  # //// Neoffice — see get_quoted_country
	get_country_names,
	get_store_country,
)
from commera.localization.market_prices import MarketPrices
from commera.order_access import get_order_link, set_order_access_key
from commera.paid_checkout import (
	ADDRESS_TEXT,
	is_address_text,  # //// Neoffice
	keep_accepted_addresses,
	keep_accepted_checkout,
	note_checkout_changes,
)
from commera.plugin_events import fire_event, get_listed_items  # //// Neoffice — get_listed_items
from commera.sdk import STORE_ORDER_TYPE
from commera.sdk.cart import validate_market_prices  # //// Neoffice — see validate_quotable_lines
from commera.sdk.lines import LineProducts
from commera.shipping.audience import are_delivered_alike  # //// Neoffice
from commera.shipping.coverage import get_store_shipping_rule, ships_to
from commera.shipping.fee_vat import split_quote_fee_row  # //// Neoffice
from commera.shipping.pricing import has_rule_options  # //// Neoffice — see quote_ships_to
from commera.taxes.regional import india
from commera.utils import get_charge_account_head, get_country_list, get_item_images, get_store_company
from commera.webshop_catalog.storefront import get_on_request_item_codes  # //// Neoffice

# //// Neoffice — upstream's constant of 14 days is the merchant's setting (quote_settings.get_new_valid_till)
CLOSED_STATUSES = ("Declined", "Superseded", "Expired")
# //// Neoffice — of one product: a quote is asked for a quantity no cart takes, not for any number
MAX_QUANTITY = 100_000

# The admin Quotes list's sortable columns, and its filters as (row key, cast). Default keeps tab order.
QUOTE_SORTS = {
	"default": None,
	"date": "date",
	"buyer": "company_name",
	"units": "unit_count",
	"valid_till": "valid_till",
	"total": "grand_total",
}
QUOTE_FILTER_VALUES = {
	"date": ("date", getdate),
	"grand_total": ("grand_total", flt),
	"status": ("status", cstr),
}


def quote_display_id(name: str | None) -> str:
	raw = cstr(name).strip()
	if raw.startswith("SAL-QTN-"):
		return f"Q-{raw[8:]}"
	if raw.startswith("CART-"):
		return f"Q-{raw[5:]}"
	return raw


# //// Neoffice — what the desk did with a sent quote (ERPNext's own status), as the shop and its merchant read it.
CLOSED_AT_THE_DESK = {"Lost": "Declined", "Ordered": "Accepted", "Partially Ordered": "Accepted"}


# //// Neoffice — upstream revises a sent or an expired quote only: one marked lost at the desk could not be made again
def is_revisable(quotation) -> bool:
	"""Declined by its buyer or withdrawn by the merchant, a quote is cancelled: that one stays closed."""
	if cint(quotation.docstatus) != 1 or quotation.get("commera_b2b_sales_order"):
		return False
	return effective_quote_status(quotation) in ("Quoted", "Expired") or quotation.get("status") == "Lost"


def effective_quote_status(quotation) -> str:
	if quotation.get("commera_b2b_sales_order") or quotation.get("commera_b2b_quote_status") == "Accepted":
		return "Accepted"
	status = cstr(quotation.get("commera_b2b_quote_status"))
	if status == "Superseded" or quotation.get("commera_b2b_superseded_by"):
		return "Superseded"
	if status == "Declined" or cint(quotation.docstatus) == 2:
		return "Declined"
	if status == "Quoted" or cint(quotation.docstatus) == 1:
		if closed := CLOSED_AT_THE_DESK.get(quotation.get("status")):  # //// Neoffice
			return closed
		if quotation.valid_till and getdate(quotation.valid_till) < getdate(nowdate()):
			return "Expired"
		return "Quoted"
	return "Requested"


# //// Neoffice — upstream reads "whose quote" and "may they act on it" as one: split, so that a buyer whose
# //// access was withdrawn keeps reading their quotes. Acting on one still needs an approved account.
def is_quote_of_customer(quotation, customer) -> bool:
	if not quotation or not customer or not cint(quotation.get("commera_is_b2b_quote")):
		return False
	return quotation.quotation_to == "Customer" and quotation.party_name == customer.name


# //// Neoffice — acting on a wholesale quote takes the approved account (any other quote: quote_access.may_act)
def is_buyer_for_quote(quotation, customer=None) -> bool:
	customer = customer or get_wholesale_customer()
	if not is_reseller(customer):  # //// Neoffice — approved, or of a group this shop admits
		return False
	return is_quote_of_customer(quotation, customer)


def has_buyer_quotes() -> bool:
	"""//// Neoffice — the account menu keeps the way to the quotes of whoever has one, a withdrawn buyer included."""
	return any(frappe.db.exists("Quotation", filters) for filters in get_buyer_quote_filters())


def get_buyer_quote_filters() -> list[dict]:
	"""//// Neoffice — the signed-in buyer's quotes: those of their customer, and those sent to the address they
	signed in with (asked before they had an account). Wholesale ones leave with the merchant's wholesale switch."""
	if is_guest():
		return []
	shown = {"commera_is_b2b_quote": 1}
	if not is_b2b_enabled():
		shown["commera_is_wholesale"] = 0
	found = []
	if customer := get_buyer_customer():
		found.append({**shown, "quotation_to": "Customer", "party_name": customer.name})
	if email := get_user_email(frappe.session.user):
		found.append({**shown, "commera_is_wholesale": 0, "contact_email": email})
	return found


# //// Neoffice — upstream loads a wholesale customer's quote alone: here also the one sent to the address the buyer
# //// signed in with, and the one the link of its e-mail opens (`key`). How it was opened stays on the document.
def load_buyer_quote(quote_name: str, *, for_update: bool = False, key: str | None = None):
	customer = get_buyer_customer()
	# //// Neoffice — upstream answers « Quote not found. »: nobody is told which numbers exist
	if not frappe.db.exists("Quotation", quote_name):
		raise frappe.PermissionError
	quotation = frappe.get_doc("Quotation", quote_name, for_update=for_update)
	# //// Neoffice — upstream: the quotation's customer is the buyer's, and nobody else reads it
	access = quote_access.get_access(quotation, customer, key)
	if not access:
		raise frappe.PermissionError
	quotation.flags.quote_access = access  # //// Neoffice
	return quotation, customer


# //// Neoffice — `party`: a quote may be made to a lead
def get_customer_addresses(customer_name: str, party: str = "Customer") -> list[dict]:
	address_names = frappe.get_all(
		"Dynamic Link",
		filters={"parenttype": "Address", "link_doctype": party, "link_name": customer_name},  # //// Neoffice
		pluck="parent",
	)
	if not address_names:
		return []
	return frappe.get_all(
		"Address",
		filters={"name": ("in", address_names), "disabled": 0},
		fields=[
			"name",
			"address_title",
			"address_type",
			"address_line1",
			"address_line2",
			"city",
			"state",
			"pincode",
			"country",
			"phone",
			"is_primary_address",
			"is_shipping_address",
			*street.house_number_fields(),  # //// Neoffice
		],
		order_by="is_primary_address desc, is_shipping_address desc, creation desc",
	)


def pick_address(addresses: list[dict], requested: str | None, flag: str) -> str | None:
	by_name = {addr.name: addr for addr in addresses}
	if requested:
		if requested not in by_name:
			raise frappe.PermissionError
		return requested
	for addr in addresses:
		if cint(addr.get(flag)):
			return addr.name
	return addresses[0].name if addresses else None


def resolve_quote_lines(lines: list[dict] | None, cart) -> list[dict]:
	"""Keep each cart line distinct so identical items with different customizations survive intact."""
	if lines is not None:
		resolved = []
		for row in lines:
			# //// Neoffice — anybody writes these lines now: upstream fails on one that is no line, and takes any number
			row = row if isinstance(row, dict) else {}
			item_code = cstr(row.get("item_code")).strip()
			qty = flt(row.get("qty"))
			if qty > MAX_QUANTITY:  # //// Neoffice — see MAX_QUANTITY
				frappe.throw(_("Ask for at most {0} of each product.").format(MAX_QUANTITY))
			if not item_code or qty != cint(qty) or qty < 1:
				frappe.throw(_("Each line needs a valid item and whole quantity of at least 1."))
			attrs = parse_attributes(row.get("attributes"))
			resolved.append(
				{
					"item_code": item_code,
					"qty": cint(qty),
					"attributes": frappe.as_json(attrs, indent=None) if attrs else None,
				}
			)
		return resolved
	if not cart:
		return []
	return [
		{
			"item_code": row.item_code,
			"qty": cint(row.qty),
			"attributes": row.attributes or None,
		}
		for row in cart.get_selected_lines()
	]


def get_quote_shipping_account(company: str) -> str:
	account = frappe.get_cached_value("Commera Settings", "Commera Settings", "charge_account_head")
	if account:
		return account
	account = frappe.db.get_value(
		"Account",
		{"company": company, "is_group": 0, "account_name": ("like", "%Freight%")},
		"name",
	)
	if account:
		return account
	account = frappe.get_cached_value("Company", company, "default_income_account")
	return account or get_charge_account_head()


def set_quote_shipping_row(quotation, amount: float):
	amount = max(flt(amount), 0.0)
	quotation.commera_quote_shipping = amount
	quotation.taxes = [row for row in quotation.taxes if row.get(CART_CHARGE_FIELD) != "shipping_rule"]
	if amount > 0:
		# //// Neoffice — the fee holds its VAT, as the checkout's does; upstream books it with none.
		quotation.calculate_taxes_and_totals()
		row = {
			"doctype": "Sales Taxes and Charges",
			"charge_type": "Actual",
			"account_head": get_quote_shipping_account(quotation.company),
			"description": _("Shipping"),
			"tax_amount": amount,
			"included_in_print_rate": 0,
			CART_CHARGE_FIELD: "shipping_rule",
		}
		for line in split_quote_fee_row(quotation, row):
			quotation.append("taxes", line)
	keep_shipping_rule_last(quotation)
	for index, row in enumerate(quotation.taxes, start=1):
		row.idx = index


def apply_quote_taxes(quotation, *, refresh_address=False):
	market = get_document_market(quotation)
	if refresh_address:
		follow_tax_category(quotation)  # //// Neoffice
	apply_market_taxes(quotation, market, switched=refresh_address)
	if india.is_installed() and (quotation.customer_address or quotation.shipping_address_name):
		india.apply_gst_details(quotation)
	set_quote_shipping_row(quotation, flt(quotation.get("commera_quote_shipping")))
	quotation.calculate_taxes_and_totals()


# //// Neoffice — added function: an address abroad has a tax category of its own, and with it the VAT of each line. ERPNext
# //// fills them once and keeps them: a quote moved home stayed at the 0% of an export.
def follow_tax_category(quotation):
	earlier = cstr(quotation.tax_category)
	apply_address_tax_category(quotation)
	if cstr(quotation.tax_category) != earlier:
		quotation.set_missing_item_details(for_validate=True)


def apply_line_rate(item, new_rate: float):
	"""Preserve list_rate reference while keeping ERPNext's calculated rate exact."""
	new_rate = max(flt(new_rate), 0.0)
	list_rate = flt(item.price_list_rate)
	if list_rate > 0 and new_rate <= list_rate:
		item.discount_amount = flt(list_rate - new_rate, item.precision("discount_amount"))
		item.discount_percentage = 0
		item.rate = new_rate
	else:
		item.price_list_rate = new_rate
		item.discount_amount = 0
		item.discount_percentage = 0
		item.rate = new_rate


# //// Neoffice — a quote takes what the shop sells this buyer, and the products whose price is on request: those come
# //// without a price, and the merchant gives it. Returned: their item codes.
def validate_quotable_lines(lines: list[dict]) -> set[str]:
	item_codes = {cstr(line["item_code"]) for line in lines}
	if unlisted := item_codes - get_listed_items(list(item_codes), sellable_only=True):
		frappe.throw(_("{0} is not for sale.").format(describe_items(unlisted)))
	on_request = get_on_request_item_codes(item_codes) & MarketPrices.current().get_unavailable(
		list(item_codes)
	)
	validate_market_prices(item_codes - on_request)
	return on_request


# //// Neoffice — added function: the checks of upstream's submit_quote_request, before the anti-robot of a visitor's
# //// request (quote_requests.is_a_person) and before anything is written.
def read_request(lines, *, po_no=None, needed_by=None, buyer_note=None):
	"""What is asked for, or what the buyer has to correct: {cart, lines, on_request, po_no, needed_by, note}."""
	po_clean = plain_line(po_no)
	note_clean = cstr(buyer_note).strip()
	if len(po_clean) > 140:
		frappe.throw(_("Use at most 140 characters for your PO number."))
	if len(note_clean) > 2000:
		frappe.throw(_("Use at most 2,000 characters for your note."))
	needed_date = None
	if needed_by:
		needed_date = getdate(needed_by)
		if needed_date < getdate(nowdate()):
			frappe.throw(_("Choose today or a future needed-by date."))
	# //// Neoffice — upstream looks for the account's e-mail here
	cart = None if lines is not None else get_session_cart(for_update=False)
	quote_lines = resolve_quote_lines(lines, cart)
	if not quote_lines:
		frappe.throw(_("Add at least one item before requesting a quote."))
	# //// Neoffice — upstream quotes anything called by hand: an offline item (showing its pro price), one with
	# //// no price at 0.00, an unknown code as a server error. A quote takes what the shop sells this buyer.
	on_request = validate_quotable_lines(quote_lines)
	return frappe._dict(
		cart=cart,
		lines=quote_lines,
		on_request=on_request,
		po_no=po_clean,
		needed_by=needed_date,
		note=plain_text(note_clean),  # //// Neoffice — plain_text
	)


# //// Neoffice — upstream takes the request of an approved wholesale account; `requester` (quote_party.py) is whoever
# //// the shop lets ask, checked by quote_requests.submit_request, the only caller. The document is returned.
def submit_quote_request(
	*,
	requester,
	asked,
	source: str | None = None,
	billing_address: str | None = None,
	shipping_address: str | None = None,
	clear_cart: bool = True,
):
	# //// Neoffice — read_request (below) checks what upstream checks here, before anything is written
	user = frappe.session.user
	cart, quote_lines, on_request = asked.cart, asked.lines, asked.on_request

	# //// Neoffice — a visitor gives an address when they accept: none of a record they typed the e-mail of.
	addresses = [] if is_guest() else get_customer_addresses(requester.name)
	bill_addr = pick_address(addresses, cstr(billing_address).strip() or None, "is_primary_address")
	ship_addr = pick_address(addresses, cstr(shipping_address).strip() or None, "is_shipping_address")

	company = get_store_company()
	warehouse = frappe.get_cached_value("Commera Settings", "Commera Settings", "ecommerce_warehouse")
	prices = MarketPrices.current()
	# //// Neoffice — upstream takes any contact with the account's e-mail: write_requester names it

	with system_user_session(), skip_auto_item_price():
		quotation = frappe.new_doc("Quotation")
		write_requester(quotation, requester, source)  # //// Neoffice — the party, the contact, their company
		quotation.company = company
		quotation.order_type = "Sales"
		quotation.ignore_pricing_rule = 1
		quotation.valid_till = get_new_valid_till()  # //// Neoffice
		quotation.commera_is_b2b_quote = 1
		quotation.commera_b2b_quote_status = "Requested"
		quotation.commera_b2b_needed_by = asked.needed_by
		quotation.commera_b2b_buyer_note = asked.note or None
		# //// Neoffice — the theme writes the shop on web carts alone: a quote of a second shop named none.
		shop.set_shop(quotation)
		if bill_addr:
			quotation.customer_address = bill_addr
		if ship_addr:
			quotation.shipping_address_name = ship_addr

		apply_market(quotation, prices)
		# //// Neoffice — upstream: always wholesale, written above. After the market, which reads « wholesale » from the price
		# //// list and drops the order number: a reseller the shop gave no list to is one all the same.
		quotation.commera_is_wholesale = cint(requester.wholesale)
		quotation.commera_b2b_po_no = asked.po_no or None
		for row in quote_lines:
			quotation.append(
				"items",
				{
					"item_code": row["item_code"],
					"qty": flt(row["qty"]),
					"warehouse": warehouse,
					"custom_line_attributes": row["attributes"],
					# //// Neoffice — a price on request: 0 is set, so that ERPNext looks for none
					**({"price_list_rate": 0, "rate": 0} if row["item_code"] in on_request else {}),
				},
			)
		# //// Neoffice — every other line is priced here (validate_quotable_lines above).
		price_request_lines(quotation, prices, on_request)
		quotation.flags.ignore_permissions = True
		quotation.run_method("set_missing_values")
		for item in quotation.items:
			if flt(item.price_list_rate) > 0 and flt(item.rate) <= 0:
				item.rate = flt(item.price_list_rate)
		validate_store_gst_address(quotation)
		apply_quote_taxes(quotation)
		if on_request:
			# //// Neoffice — ERPNext's « no sale under the cost price » reads a price the merchant has not given yet;
			# //// it is checked when they give it.
			quotation.validate_selling_price = lambda: None
		quotation.insert(ignore_permissions=True)
		quotation.db_set("owner", user, update_modified=False)

	if clear_cart and cart:
		clear_requested_cart(quotation.items, user, quotation)  # //// Neoffice

	return quotation  # //// Neoffice


# //// Neoffice — price_regular_lines asks the price lists of every line at 0: those on request would get theirs.
def price_request_lines(quotation, prices, on_request: set[str]):
	lines = quotation.items
	quotation.items = [row for row in lines if row.item_code not in on_request]
	price_regular_lines(quotation, prices)
	quotation.items = lines


# //// Neoffice — a visitor's cart is known by their browser's key, which the request itself does not keep.
def clear_requested_cart(lines, user: str, quotation=None):
	browser = get_guest_cart_key() if is_guest() else None
	asked = {**(quotation.as_dict() if quotation else {}), "custom_guest_cart_key": browser, "items": lines}
	clear_ordered_cart(frappe._dict(asked), None if browser else user)


def get_revision_changes(quotation) -> dict | None:
	prev_name = quotation.get("amended_from")
	if not prev_name or not frappe.db.exists("Quotation", prev_name):
		return None
	prev = frappe.get_doc("Quotation", prev_name)
	prev_by_key = {}
	for row in prev.items:
		key = (row.item_code, cstr(row.get("custom_line_attributes")))
		prev_by_key.setdefault(key, []).append(row)

	line_diffs = []
	for row in quotation.items:
		key = (row.item_code, cstr(row.get("custom_line_attributes")))
		old_row = prev_by_key.get(key, []).pop(0) if prev_by_key.get(key) else None
		if not old_row:
			line_diffs.append({"item_code": row.item_code, "item_name": row.item_name, "kind": "added"})
			continue
		if flt(old_row.rate) != flt(row.rate) or flt(old_row.qty) != flt(row.qty):
			line_diffs.append(
				{
					"item_code": row.item_code,
					"item_name": row.item_name,
					"kind": "changed",
					"old_rate": flt(old_row.rate),
					"new_rate": flt(row.rate),
					"old_qty": flt(old_row.qty),
					"new_qty": flt(row.qty),
				}
			)
	old_total = flt(get_charge_amount(prev))
	new_total = flt(get_charge_amount(quotation))
	return {
		"previous_name": prev.name,
		"previous_display_id": quote_display_id(prev.name),
		"old_total": old_total,
		"new_total": new_total,
		"delta": flt(new_total - old_total, quotation.precision("grand_total")),
		"lines": line_diffs,
	}


def get_latest_quote_in_chain(quote_name: str) -> str:
	current = quote_name
	seen = {current}
	while nxt := frappe.db.get_value("Quotation", current, "commera_b2b_superseded_by"):
		if nxt in seen:
			break
		seen.add(nxt)
		current = nxt
	return current


def format_address_summary(address_name: str | None) -> dict | None:
	if not address_name or not frappe.db.exists("Address", address_name):
		return None
	addr = frappe.db.get_value(
		"Address",
		address_name,
		[
			"name",
			"address_title",
			"address_line1",
			"address_line2",
			"city",
			"state",
			"pincode",
			"country",
			*street.house_number_fields(),  # //// Neoffice
		],
		as_dict=True,
	)
	if not addr:
		return None
	# //// Neoffice — upstream listed the town, the canton, the postal code and the country each on its own.
	return {
		"name": addr.name,
		"title": addr.address_title or addr.address_line1 or addr.name,
		# //// Neoffice — as its country writes it, with its house number (localization/street.py).
		"lines": street.get_address_lines(addr),
	}


def format_quote_detail(quotation, *, for_buyer: bool = False) -> dict:
	status = effective_quote_status(quotation)
	item_codes = [row.item_code for row in quotation.items]
	products = LineProducts(item_codes)
	images = get_item_images(item_codes)

	formatted_items = []
	total_savings = 0.0
	# //// Neoffice — a price the shop shows to nobody is not told by a request either, until the merchant quotes it;
	# //// nor is the shop's own price then struck out beside theirs.
	from commera.guest_gates import hides_prices

	hidden = for_buyer and hides_prices()
	untold = for_buyer and is_untold(quotation)
	for row in quotation.items:
		list_rate = flt(row.price_list_rate)
		rate = flt(row.rate)
		if hidden or untold:  # //// Neoffice
			rate = 0.0 if untold else rate
			list_rate = rate
		qty = flt(row.qty)
		if list_rate > rate:
			total_savings += (list_rate - rate) * qty
		formatted_items.append(
			{
				"name": row.name,
				"item_code": row.item_code,
				"title": products.get_title(row.item_code, row.item_name),
				"image": images.get(row.item_code),
				"qty": cint(qty) if qty == cint(qty) else qty,
				"list_rate": list_rate,
				"rate": rate,
				"amount": 0.0 if untold else flt(row.amount),  # //// Neoffice
				"on_request": rate
				<= 0,  # //// Neoffice — « On request » for the buyer, « Price to give » for the shop
				"attributes": parse_attributes(row.get("custom_line_attributes")),
			}
		)

	summary = get_checkout_summary(quotation)
	sales_order = quotation.get("commera_b2b_sales_order") or None
	order_link = None
	if sales_order and frappe.db.exists("Sales Order", sales_order):
		order_link = get_order_link(frappe.get_doc("Sales Order", sales_order))

	superseded_by = quotation.get("commera_b2b_superseded_by") or None
	latest_quote = None
	if superseded_by:
		latest_name = get_latest_quote_in_chain(quotation.name)
		latest_doc = frappe.db.get_value(
			"Quotation", latest_name, ["name", "docstatus", "commera_b2b_quote_status"], as_dict=True
		)
		if latest_doc:
			latest_quote = {
				"name": latest_doc.name,
				"display_id": quote_display_id(latest_doc.name),
				"ready": cint(latest_doc.docstatus) == 1
				and latest_doc.commera_b2b_quote_status in ("Quoted", "Accepted"),
			}
			# //// Neoffice — the link of an earlier version leads its holder to the one that replaced it
			if for_buyer and latest_quote["ready"]:
				latest_quote["link"] = get_latest_link(quotation, latest_doc.name)

	company_name = (
		frappe.db.get_value("Customer", quotation.party_name, "commera_b2b_company_name")
		or quotation.customer_name
		or quotation.party_name
	)
	require_po = requires_po_number(quotation)  # //// Neoffice — of a company, never of a person
	can_edit = (not for_buyer) and status == "Requested" and cint(quotation.docstatus) == 0
	can_send = can_edit and bool(quotation.items)
	can_revise = not for_buyer and is_revisable(quotation)  # //// Neoffice — see is_revisable
	# //// Neoffice — a buyer whose wholesale access was withdrawn reads the quote and acts on it no more.
	may_act = not for_buyer or quote_access.may_act(quotation)
	can_decline = may_act and status in ("Requested", "Quoted") and not sales_order  # //// Neoffice
	can_pay = (
		for_buyer and may_act and status == "Quoted" and cint(quotation.docstatus) == 1 and not sales_order
	)

	detail = {
		"name": quotation.name,
		"display_id": quote_display_id(quotation.name),
		"status": status,
		"docstatus": cint(quotation.docstatus),
		"customer": quotation.party_name,
		"customer_name": quotation.customer_name or quotation.party_name,
		"company_name": company_name,
		"contact_email": quotation.contact_email or "",
		"date": cstr(quotation.transaction_date),
		"valid_till": cstr(quotation.valid_till) if quotation.valid_till else None,
		"needed_by": cstr(quotation.get("commera_b2b_needed_by"))
		if quotation.get("commera_b2b_needed_by")
		else None,
		"po_no": quotation.get("commera_b2b_po_no") or "",
		"require_po": require_po,
		"buyer_note": quotation.get("commera_b2b_buyer_note") or "",
		"merchant_note": quotation.get("commera_b2b_merchant_note") or "",
		"currency": quotation.currency,
		"shipping_charge": flt(summary.get("shipping")),
		"subtotal": flt(summary.get("subtotal")),
		"savings": flt(total_savings, quotation.precision("grand_total")),
		"tax": flt(
			sum(flt(row.get("amount")) for row in summary.get("taxes") or []),
			quotation.precision("grand_total"),
		),
		"grand_total": flt(summary.get("total")),
		"summary": summary,
		"billing_address": format_address_summary(quotation.customer_address),
		"shipping_address": format_address_summary(quotation.shipping_address_name),
		"is_estimate": not (quotation.customer_address or quotation.shipping_address_name),
		"sales_order": sales_order,
		"order_link": order_link,
		"superseded_by": superseded_by,
		"latest_quote": latest_quote,
		"revision": get_revision_changes(quotation),
		"can_edit": can_edit,
		"can_send": can_send,
		"can_revise": can_revise,
		"can_decline": can_decline,
		"can_pay": can_pay,
		"items": formatted_items,
		# //// Neoffice — a line without a price: the total says nothing yet
		"needs_price": any(row["on_request"] for row in formatted_items),
	}
	# //// Neoffice — a lead accepts first, and is billed as a customer from then on (quote_party.settle_customer)
	detail["needs_acceptance"] = bool(can_pay) and not quote_party.is_settled(quotation)
	if untold:
		detail.update({"subtotal": 0.0, "tax": 0.0, "grand_total": 0.0, "savings": 0.0, "summary": {}})
		detail.update({"shipping_charge": 0.0, "merchant_note": "", "revision": None})
	if for_buyer and can_pay and not detail["needs_acceptance"]:  # //// Neoffice
		detail["checkout"] = get_buyer_quote_payment_context(quotation)
	if not for_buyer:  # //// Neoffice — what the merchant answers with: who asked, their file, where from
		detail.update(describe_request(quotation))
	return detail


# //// Neoffice — added functions (no upstream equivalent)
def is_untold(quotation) -> bool:
	"""Before the answer the buyer reads the prices they asked at. None where the shop shows none, nor once the merchant
	has begun to write theirs: what is saved is not sent, and withdrawing the request does not send it."""
	from commera.guest_gates import hides_prices

	if cint(quotation.docstatus) and not cint(quotation.get(quote_access.NEVER_SENT_FIELD)):
		return False
	begun = quotation.amended_from or get_datetime(quotation.modified) != get_datetime(quotation.creation)
	return bool(begun) or hides_prices()


def requires_po_number(quotation) -> bool:
	return bool(
		cint(quotation.get("commera_is_wholesale"))
		and cint(frappe.get_cached_doc("Commera Settings").get("b2b_require_po_number"))
	)


def get_latest_link(quotation, latest_name: str) -> str | None:
	"""Only for the same contact: the shop may have sent the new version to somebody else."""
	latest = frappe.get_doc("Quotation", latest_name)
	if cstr(latest.contact_email).lower() != cstr(quotation.contact_email).lower():
		return None
	return quote_access.get_quote_link(latest, with_key=quotation.flags.quote_access == quote_access.LINK)


def get_shop_title(quotation) -> str:
	name = quotation.get(shop.STAMP_FIELD) or shop.get_default_name()
	return cstr(frappe.get_cached_value("Website Profile", name, "title")) if name else ""


def describe_request(quotation) -> dict:
	from commera.b2b.quote_requests import get_attachments

	return {
		"buyer": quote_party.describe_buyer(quotation),
		"attachments": get_attachments(quotation),
		"source": quotation.get(quote_party.SOURCE_FIELD) or "",
		"shop": get_shop_title(quotation),
		"asked_address": quote_destination.get_asked_lines(quotation),
		# Where the delivery is priced for as long as the quote names no address.
		"delivery_country": None
		if quotation.shipping_address_name or quotation.customer_address
		else _(get_quoted_country(quotation) or ""),
	}


# //// Neoffice — end


def get_quote_address_countries(quotation):
	options = AddressCountries.of(get_document_market(quotation)).within(get_country_list())
	rule = get_store_shipping_rule()
	# //// Neoffice — has_rule_options: see quote_ships_to
	if rule and not quotation.shipping_address_name and not has_rule_options(other_than=rule):
		covered = {row.country for row in frappe.get_cached_doc("Shipping Rule", rule).countries}
		if covered:
			return [row for row in options if row["name"] in covered]
	return options


# //// Neoffice — upstream delivers by the store's Shipping Rule alone. Our delivery options priced by other ERP rules
# go further than it, and the merchant typed this quote's delivery: the store rule then refuses no country. The store
# rule may have an option of its own, made before it became the store's: that one goes no further than the rule.
def quote_ships_to(country: str) -> bool:
	rule = get_store_shipping_rule()
	# //// Neoffice — the options of other rules only, see above
	return not rule or ships_to(rule, country) or has_rule_options(other_than=rule)


# //// Neoffice — added functions: the merchant typed one delivery fee, for the address of the quote or, when it has none,
# //// for a delivery at home. It holds wherever the shop's own delivery is the same.
def get_quoted_country(quotation) -> str | None:
	if name := quotation.shipping_address_name or quotation.customer_address:
		return frappe.db.get_value("Address", name, "country")
	market = AddressCountries.of(get_document_market(quotation)).market
	if market.is_primary or not market.countries:
		return get_store_country()
	return get_country_names((market.countries[0],)).get(market.countries[0])


def is_delivered_alike(quotation, country: str, quoted_country: str | None) -> bool:
	return (
		not quoted_country
		or country == quoted_country
		or are_delivered_alike(quotation, country, quoted_country)
	)


class QuoteTermsError(CheckoutPriceChangedError):
	"""The price of the quote does not hold at the address the buyer gave (quote_destination.py, scripts/quotes.js)."""


def has_quoted_address_changed(quotation) -> bool:
	"""An address of the quote is no longer the one its VAT and its delivery were made for."""
	return any(
		not frappe.db.exists("Address", name) or not is_address_text(name, quotation.get(text_field))
		for field, text_field in ADDRESS_TEXT.items()
		if (name := quotation.get(field)) and quotation.get(text_field)
	)


def has_address_fields(address):
	return all(cstr(address.get(key)).strip() for key in ("address_line1", "city", "country"))


def quoted_address_unavailable(quotation, addresses):
	if quotation.custom_is_store_pickup:
		return False
	# //// Neoffice — no `countries` here: the market of a quoted address is the merchant's choice (see below)
	by_name = {address.name: address for address in addresses}
	for field in ADDRESS_TEXT:
		if not (name := quotation.get(field)):
			continue
		address = by_name.get(name)
		if not address or not has_address_fields(address):
			return True
		# //// Neoffice — not its market: the merchant quoted this address (validate_quote_destination)
		if not frappe.get_cached_value("Country", address.country, "code"):
			return True
		if field == "shipping_address_name" and not quote_ships_to(address.country):  # //// Neoffice
			return True
	return False


def get_buyer_quote_payment_context(quotation) -> dict:
	addresses = get_customer_addresses(quotation.party_name)
	by_link = quotation.flags.quote_access == quote_access.LINK  # //// Neoffice
	quote_access.read_as_guest(quotation)  # //// Neoffice — the methods a guest is offered
	# //// Neoffice — an address the merchant did not choose is typed again: upstream's buyer asks for another quote
	is_lost = quoted_address_unavailable(quotation, addresses)
	if is_lost and not is_address_from_link(quotation):
		return {
			"payment_methods": [],
			"needs_address": False,
			"saved_addresses": [],
			"address_error": _("This address is no longer available. Ask the store for a revised quote."),
		}

	from commera.checkout.payments import get_checkout_payment_methods
	from commera.commera_b2b.method_rules import get_installment_plans  # //// Neoffice

	methods = [] if get_charge_amount(quotation) == 0 else get_checkout_payment_methods(quotation)
	payment_methods = []
	for mode in methods:
		# //// Neoffice — the shop's offline methods are stored as codes, the buyer reads their names.
		title = _("Cash on delivery") if is_cod(mode) else (_(mode) if is_offline(mode) else mode)
		payment_methods.append(
			{
				"id": mode,
				"title": title,
				"is_cod": is_cod(mode),
				"collects_phone": (not is_cod(mode)) and is_phone_collected(mode),
				# //// Neoffice — paying on an invoice in parts: the plans this quote may choose.
				"installment_plans": get_installment_plans(quotation) if mode == ACCOUNT else [],
			}
		)
	has_address = bool(quotation.customer_address and quotation.shipping_address_name)  # //// Neoffice
	needs_address = not quotation.custom_is_store_pickup and (is_lost or not has_address)  # //// Neoffice
	# //// Neoffice — upstream lists them for a quote without an address alone: here the buyer may change the one it has
	allowed = (
		{row["name"] for row in get_quote_address_countries(quotation)}
		if addresses and not by_link
		else set()
	)
	return {
		"payment_methods": payment_methods,
		"needs_address": needs_address,
		# //// Neoffice — by the link one types an address: those of the customer are theirs, signed in
		"types_address": is_address_from_link(quotation) if has_address else by_link and needs_address,
		# //// Neoffice — the address it has: typed again, or another one of the account (quote_acceptance.set_saved_address)
		"can_change": not (needs_address or quotation.custom_is_store_pickup)
		and (is_address_from_link(quotation) or not by_link),
		"asked_address": quote_destination.get_asked_lines(quotation),  # //// Neoffice
		"saved_addresses": []
		if by_link
		else [
			{
				"name": addr.name,
				# //// Neoffice — upstream wrote the country in English, and no postal code.
				"label": ", ".join(
					part for part in (addr.address_title, *street.get_address_lines(addr)) if part
				),
			}
			for addr in addresses
			if has_address_fields(addr)
			and addr.country in allowed
			and quote_ships_to(addr.country)  # //// Neoffice
		],
	}


# //// Neoffice — asked by a visitor, a quote is made for no address: the one it has was typed through its link, or is
# //// that of an earlier order without an account (ERPNext fills it in), and may be typed again until it is paid.
def is_address_from_link(quotation) -> bool:
	return quotation.owner == "Guest"


def quote_row_summary(doc, items_by_parent: dict, images: dict, products: LineProducts) -> dict:
	status = effective_quote_status(doc)
	rows = items_by_parent.get(doc.name, [])
	first = rows[0] if rows else None
	company = doc.get("company_name") or doc.customer_name or doc.party_name
	return {
		"name": doc.name,
		"display_id": quote_display_id(doc.name),
		"status": status,
		"customer": doc.party_name,
		"customer_name": doc.customer_name or doc.party_name,
		"company_name": company,
		"date": cstr(doc.transaction_date),
		"valid_till": cstr(doc.valid_till) if doc.valid_till else None,
		"po_no": doc.get("commera_b2b_po_no") or None,
		"currency": doc.currency,
		"grand_total": flt(doc.rounded_total or doc.grand_total),
		"item_count": len(rows),
		"unit_count": sum(cint(row.qty) for row in rows),
		# //// Neoffice — a total that waits for a price, and who asks
		"needs_price": any(flt(row.rate) <= 0 for row in rows),
		"is_new": bool(doc.get("is_new")),
		"contact": doc.get("contact_display") or doc.get("contact_email") or "",
		"first_item_title": products.get_title(first.item_code, first.item_name) if first else "",
		"first_item_image": images.get(first.item_code) if first else None,
		"sales_order": doc.get("commera_b2b_sales_order") or None,
		"is_revised": bool(doc.get("amended_from")),
	}


def classify_tab(status: str) -> str:
	if status == "Requested":
		return "requested"
	if status == "Quoted":
		return "quoted"
	if status == "Accepted":
		return "accepted"
	return "closed"


def hydrate_quote_rows(docs: list[dict]) -> list[dict]:
	if not docs:
		return []
	names = [doc.name for doc in docs]
	items = frappe.get_all(
		"Quotation Item",
		filters={"parent": ("in", names)},
		fields=["parent", "item_code", "item_name", "qty", "rate"],  # //// Neoffice — rate
		order_by="idx asc",
	)
	items_by_parent: dict[str, list] = {}
	for row in items:
		items_by_parent.setdefault(row.parent, []).append(row)
	item_codes = list({row.item_code for row in items})
	products = LineProducts(item_codes)
	images = get_item_images(item_codes)
	# //// Neoffice — a quote may be made to a lead
	customers = list({doc.party_name for doc in docs if doc.party_name and doc.quotation_to == "Customer"})
	company_names = {}
	if customers:
		for cust in frappe.get_all(
			"Customer",
			filters={"name": ("in", customers)},
			fields=["name", "commera_b2b_company_name"],
		):
			company_names[cust.name] = cust.commera_b2b_company_name
	for doc in docs:
		doc["company_name"] = (
			company_names.get(doc.party_name)
			or doc.get(quote_party.COMPANY_FIELD)  # //// Neoffice — the company typed with the request
			or doc.customer_name
			or doc.party_name
		)
		doc["is_new"] = doc.quotation_to == "Lead" and not (
			doc.get("contact_email") and get_established_customer(doc.contact_email)
		)
	return [quote_row_summary(doc, items_by_parent, images, products) for doc in docs]


def list_buyer_quotes(status: str | None = None, page: int = 1, page_size: int = 20) -> dict:
	# //// Neoffice — upstream empties the list once access is withdrawn; the buyer keeps their quotes.
	mine = {
		name
		for filters in get_buyer_quote_filters()
		for name in frappe.get_all("Quotation", filters=filters, pluck="name")
	}
	if not mine:
		return {"quotes": [], "total": 0, "all_total": 0, "counts": {}, "ready_quotes": [], "filter": "all"}
	docs = frappe.get_all(
		"Quotation",
		filters={"name": ("in", list(mine))},  # //// Neoffice
		fields=[
			"name",
			"docstatus",
			"status",  # //// Neoffice — CLOSED_AT_THE_DESK
			"quotation_to",  # //// Neoffice — it may be a lead, see hydrate_quote_rows
			quote_party.COMPANY_FIELD,  # //// Neoffice
			"party_name",
			"customer_name",
			"transaction_date",
			"valid_till",
			"currency",
			"grand_total",
			"rounded_total",
			"amended_from",
			"creation",  # //// Neoffice — is_untold
			"modified",  # //// Neoffice — is_untold
			quote_access.NEVER_SENT_FIELD,  # //// Neoffice — is_untold
			"commera_b2b_quote_status",
			"commera_b2b_po_no",
			"commera_b2b_sales_order",
			"commera_b2b_superseded_by",
		],
		order_by="creation desc",
	)
	counts = {"all": len(docs), "quoted": 0, "requested": 0, "accepted": 0, "closed": 0}
	ready = []
	filtered = []
	active = cstr(status).lower() or "all"
	if active not in counts:
		active = "all"
	for doc in docs:
		st = effective_quote_status(doc)
		bucket = classify_tab(st)
		counts[bucket] += 1
		if st == "Quoted":
			ready.append(doc)
		if active == "all" or bucket == active:
			filtered.append((bucket, doc))

	if active == "all":
		priority = {"quoted": 0, "requested": 1, "accepted": 2, "closed": 3}
		filtered.sort(key=lambda pair: priority.get(pair[0], 9))
	ordered_docs = [doc for _, doc in filtered]

	page = max(cint(page), 1)
	page_size = min(max(cint(page_size) or 20, 1), 50)
	start = (page - 1) * page_size
	shown = ordered_docs[start : start + page_size]
	rows = hydrate_quote_rows(shown)
	for row, doc in zip(rows, shown, strict=True):  # //// Neoffice — the total the quote's page does not tell
		if is_untold(doc):
			row.update({"grand_total": 0.0, "needs_price": True})
	return {
		"quotes": rows,  # //// Neoffice
		"total": len(ordered_docs),
		"all_total": len(docs),
		"page": page,
		"page_size": page_size,
		"counts": counts,
		"ready_quotes": [
			{"name": d.name, "display_id": quote_display_id(d.name), "valid_till": cstr(d.valid_till) or None}
			for d in ready
		],
		"filter": active,
	}


def list_admin_quotes(
	status: str | None = None,
	search: str | None = None,
	start: int = 0,
	page_length: int = 20,
	sort_by: str = "default",
	sort_order: str = "desc",
	conditions: list | str | None = None,
) -> dict:
	if sort_by not in QUOTE_SORTS:
		frappe.throw(_("Cannot sort by {0}.").format(sort_by))
	conditions = parse_list_conditions(conditions, tuple(QUOTE_FILTER_VALUES))
	docs = frappe.get_all(
		"Quotation",
		filters={"commera_is_b2b_quote": 1},
		fields=[
			"name",
			"docstatus",
			"status",  # //// Neoffice — CLOSED_AT_THE_DESK
			"quotation_to",  # //// Neoffice
			quote_party.COMPANY_FIELD,  # //// Neoffice
			"contact_display",  # //// Neoffice
			"party_name",
			"customer_name",
			"contact_email",
			"transaction_date",
			"valid_till",
			"currency",
			"grand_total",
			"rounded_total",
			"amended_from",
			"commera_b2b_quote_status",
			"commera_b2b_po_no",
			"commera_b2b_sales_order",
			"commera_b2b_superseded_by",
		],
		order_by="modified desc",
	)
	needle = cstr(search).strip().lower()
	tab_counts = {"requested": 0, "quoted": 0, "accepted": 0, "closed": 0}
	rows = hydrate_quote_rows(docs)
	if needle:
		rows = [
			row
			for row in rows
			if needle in row["name"].lower()
			or needle in row["display_id"].lower()
			or needle in row["customer_name"].lower()
			or needle in row["company_name"].lower()
			or needle in cstr(row.get("po_no")).lower()
			or needle in cstr(row.get("contact")).lower()  # //// Neoffice
		]
	rows = [row for row in rows if matches_quote_conditions(row, conditions)]
	active = cstr(status).lower() or "all"
	filtered = []
	for row in rows:
		bucket = classify_tab(row["status"])
		tab_counts[bucket] += 1
		if active == "all" or bucket == active:
			filtered.append((bucket, row))
	if active == "all" and sort_by == "default":
		priority = {"requested": 0, "quoted": 1, "accepted": 2, "closed": 3}
		filtered.sort(key=lambda pair: priority.get(pair[0], 9))
	ordered_rows = sort_quote_rows([row for _, row in filtered], sort_by, sort_order)
	start = max(cint(start), 0)
	page_length = min(max(cint(page_length) or 20, 1), 100)
	return {
		"quotes": ordered_rows[start : start + page_length],
		"total": len(ordered_rows),
		"tab_counts": tab_counts,
		"requests_open": takes_requests(),  # //// Neoffice — the page says it when nobody may ask any more
	}


def matches_quote_conditions(row: dict, conditions: list) -> bool:
	for fieldname, operator_name, value in conditions:
		key, cast = QUOTE_FILTER_VALUES[fieldname]
		if not matches_condition(row[key], operator_name, value, cast):
			return False
	return True


def sort_quote_rows(rows: list, sort_by: str, sort_order: str) -> list:
	"""A quote without the value, such as one with no expiry, goes last either way."""
	if sort_by == "default":
		return rows
	key = QUOTE_SORTS[sort_by]
	known = [row for row in rows if row.get(key) not in (None, "")]
	unknown = [row for row in rows if row.get(key) in (None, "")]
	value = (lambda row: cstr(row[key]).casefold()) if sort_by == "buyer" else (lambda row: row[key])
	return sorted(known, key=value, reverse=sort_order == "desc") + unknown


def apply_quote_edits(
	quotation,
	*,
	items: list[dict] | None = None,
	shipping_charge: float | None = None,
	valid_till: str | None = None,
	merchant_note: str | None = None,
):
	if cint(quotation.docstatus) != 0 or effective_quote_status(quotation) != "Requested":
		frappe.throw(_("Only open quote requests can be edited. Revise a sent quote instead."))
	if items is not None:
		by_name = {row.name: row for row in quotation.items}
		for entry in items:
			row = by_name.get(cstr(entry.get("name")))
			if not row:
				continue
			if "qty" in entry and entry["qty"] is not None:
				qty = flt(entry["qty"])
				if qty != cint(qty) or qty < 1:
					frappe.throw(_("Enter a whole quantity of at least 1."))
				row.qty = cint(qty)
			if "rate" in entry and entry["rate"] is not None:
				rate = flt(entry["rate"])
				if rate < 0:
					frappe.throw(_("Unit price cannot be negative."))
				apply_line_rate(row, rate)
	if shipping_charge is not None:
		if flt(shipping_charge) < 0:
			frappe.throw(_("Shipping fee cannot be negative."))
		quotation.commera_quote_shipping = flt(shipping_charge)
	if valid_till is not None:
		clean_date = cstr(valid_till).strip()
		if clean_date:
			parsed = getdate(clean_date)
			if parsed < getdate(nowdate()):
				frappe.throw(_("Choose today or a future expiry date."))
			quotation.valid_till = parsed
	if merchant_note is not None:
		note = cstr(merchant_note).strip()
		if len(note) > 2000:
			frappe.throw(_("Use at most 2,000 characters for your note."))
		quotation.commera_b2b_merchant_note = plain_text(note) or None  # //// Neoffice — plain_text

	quotation.ignore_pricing_rule = 1
	apply_quote_taxes(quotation)


# //// Neoffice — upstream takes a line at nothing (a negative price typed on the screen becomes 0) and emails
# //// the quote at 0.00, even to a customer whose wholesale access was just withdrawn.
def validate_quote_prices(quotation):
	if any(flt(row.rate) <= 0 for row in quotation.items):
		frappe.throw(_("Enter a unit price above zero for every line."))


# //// Neoffice — added: upstream keeps the shop's own price beside the one quoted
def forget_hidden_prices(quotation) -> None:
	"""A shop that shows its prices to nobody gives one here: its own, kept beside it as the price before discount,
	would be printed on the quote, its e-mail, the order and the invoice."""
	from commera.guest_gates import shows_no_price

	if shows_no_price():
		for row in quotation.items:
			row.update({"price_list_rate": row.rate, "discount_amount": 0, "discount_percentage": 0})


def validate_quote_recipient(quotation):
	if not cint(quotation.get("commera_is_wholesale")):  # //// Neoffice — anybody's quote
		if quotation.quotation_to == "Customer" and frappe.db.get_value(
			"Customer", quotation.party_name, "disabled"
		):
			frappe.throw(_("This customer is disabled. Enable them before sending the quote."))
		return
	# //// Neoffice — approved, or of a group the quote's shop admits.
	fields = ["name", "disabled", "commera_b2b_status"]
	customer = frappe.db.get_value("Customer", quotation.party_name, fields, as_dict=True)
	approved = customer and not customer.disabled and is_reseller(customer, quotation.get(shop.STAMP_FIELD))
	if not approved:
		frappe.throw(
			_("This customer no longer has wholesale access. Approve them again before sending the quote.")
		)


# //// Neoffice — end


def save_admin_quote_pricing(
	quote_name: str,
	*,
	items: list[dict] | None = None,
	shipping_charge: float | None = None,
	valid_till: str | None = None,
	merchant_note: str | None = None,
	preview_only: bool = False,
) -> dict:
	quotation = frappe.get_doc("Quotation", quote_name, for_update=not preview_only)
	if not cint(quotation.get("commera_is_b2b_quote")):
		frappe.throw(_("This quotation was not asked for in the shop."))  # //// Neoffice — nor only wholesale
	if preview_only:
		quotation = frappe.get_doc(quotation.as_dict())
	with skip_auto_item_price():
		apply_quote_edits(
			quotation,
			items=items,
			shipping_charge=shipping_charge,
			valid_till=valid_till,
			merchant_note=merchant_note,
		)
		if not preview_only:
			validate_quote_prices(quotation)  # //// Neoffice — the screen's preview still takes a 0
			with quote_party.reads_its_lead(quotation):  # //// Neoffice
				quotation.save()
	return format_quote_detail(quotation, for_buyer=False)


def send_admin_quote(
	quote_name: str,
	*,
	items: list[dict] | None = None,
	shipping_charge: float | None = None,
	valid_till: str | None = None,
	merchant_note: str | None = None,
) -> dict:
	quotation = frappe.get_doc("Quotation", quote_name, for_update=True)
	if not cint(quotation.get("commera_is_b2b_quote")):
		frappe.throw(_("This quotation was not asked for in the shop."))  # //// Neoffice — nor only wholesale
	validate_quote_recipient(quotation)  # //// Neoffice
	with skip_auto_item_price():
		apply_quote_edits(
			quotation,
			items=items,
			shipping_charge=shipping_charge,
			valid_till=valid_till,
			merchant_note=merchant_note,
		)
		if not quotation.items:
			frappe.throw(_("Add at least one item before sending a quote."))
		validate_quote_prices(quotation)  # //// Neoffice
		forget_hidden_prices(quotation)  # //// Neoffice
		if not quotation.valid_till or getdate(quotation.valid_till) < getdate(nowdate()):
			quotation.valid_till = get_new_valid_till()  # //// Neoffice
		quotation.commera_b2b_quote_status = "Quoted"
		with quote_party.reads_its_lead(quotation):  # //// Neoffice
			quotation.save()
			quotation.submit()
		# //// Neoffice — the link of its e-mail opens the quote and pays it
		quote_access.set_access_key(quotation)

	try:
		from commera.notifications import send_quote_ready_email

		send_quote_ready_email(quotation)
	except Exception:
		frappe.log_error(
			title="Could not send the quote_ready email",
			reference_doctype="Quotation",
			reference_name=quotation.name,
		)
	return format_quote_detail(quotation, for_buyer=False)


def revise_admin_quote(quote_name: str) -> dict:
	from commera.commera_b2b.method_rules import forget_method_fee  # //// Neoffice

	old = frappe.get_doc("Quotation", quote_name, for_update=True)
	if not cint(old.get("commera_is_b2b_quote")):
		frappe.throw(_("This quotation was not asked for in the shop."))  # //// Neoffice — nor only wholesale
	if not is_revisable(old):  # //// Neoffice — see is_revisable
		frappe.throw(_("Only a sent or expired quote without an order can be revised."))
	validate_cart_is_not_in_checkout(old.name)

	with skip_auto_item_price():
		old.cancel()
		old.db_set("commera_b2b_quote_status", "Superseded", update_modified=False)

		revised = frappe.copy_doc(old, ignore_no_copy=False)
		revised.amended_from = old.name
		revised.docstatus = 0
		revised.commera_is_b2b_quote = 1
		# //// Neoffice — upstream: always a wholesale quote
		revised.commera_is_wholesale = cint(old.get("commera_is_wholesale"))
		revised.commera_b2b_quote_status = "Requested"
		revised.commera_b2b_po_no = old.get("commera_b2b_po_no") or None
		revised.commera_b2b_sales_order = None
		revised.commera_b2b_superseded_by = None
		revised.commera_quote_shipping = flt(old.get("commera_quote_shipping"))
		if not revised.valid_till or getdate(revised.valid_till) < getdate(nowdate()):
			revised.valid_till = get_new_valid_till()  # //// Neoffice
		revised.ignore_pricing_rule = 1
		# //// Neoffice — the surcharge of the method the buyer had begun to pay with is not part of the offer
		forget_method_fee(revised)
		# //// Neoffice — the address its buyer gave meanwhile, with the VAT of that country
		apply_quote_taxes(revised, refresh_address=quote_destination.move_to_asked_address(old, revised))
		with quote_party.reads_its_lead(revised):  # //// Neoffice
			revised.insert()
		revised.db_set("owner", old.owner, update_modified=False)
		old.db_set("commera_b2b_superseded_by", revised.name, update_modified=False)
		cart_records.move_quotation(old.name, revised.name)  # //// Neoffice — the cart it came from follows

	return format_quote_detail(revised, for_buyer=False)


def decline_quote(quotation, reason: str | None = None, *, by_buyer: bool = False) -> dict:
	if quotation.get("commera_b2b_sales_order"):
		frappe.throw(_("This quote has already been converted to an order."))
	if effective_quote_status(quotation) not in ("Requested", "Quoted"):
		frappe.throw(_("This quote can no longer be declined."))
	validate_cart_is_not_in_checkout(quotation.name)

	with system_user_session():
		if cint(quotation.docstatus) == 1:
			quotation.flags.ignore_permissions = True
			quotation.cancel()
		quotation.db_set("commera_b2b_quote_status", "Declined", update_modified=True)
		if text := plain_text(reason):  # //// Neoffice — upstream: cstr(reason).strip()
			prefix = _("Buyer declined quote: {0}") if by_buyer else _("Seller declined quote: {0}")
			quotation.add_comment("Comment", prefix.format(text))
	quotation.reload()
	return format_quote_detail(quotation, for_buyer=by_buyer)


# //// Neoffice — added functions: what ERPNext refuses of the order is said before the payment. Said after it, the buyer
# //// has paid and there is no order.
def has_linked_order(quotation) -> bool:
	from commera.b2b import quote_reminders

	return quote_reminders.has_linked_order(quotation)


def validate_quoted_items(quotation):
	codes = {row.item_code for row in quotation.items}
	ended = set(frappe.get_all("Item", {"name": ("in", list(codes)), "is_sales_item": 0}, pluck="name"))
	for code in codes - ended:
		try:
			erpnext_item.validate_end_of_life(code)  # some lines it takes have a disabled item
		except frappe.ValidationError:
			frappe.clear_last_message()
			ended.add(code)
	if ended:
		frappe.throw(
			_("{0} is no longer for sale. Ask the store for a revised quote.").format(describe_items(ended))
		)


def validate_order_number(quotation, po_no: str):
	"""ERPNext makes no second order of a customer with one number, unless Selling Settings allow it."""
	if not po_no or cint(
		frappe.db.get_single_value("Selling Settings", "allow_against_multiple_purchase_orders")
	):
		return
	used = {"customer": quotation.party_name, "po_no": po_no, "docstatus": ("<", 2)}
	if frappe.db.exists("Sales Order", used):
		frappe.throw(
			_("You have already ordered with the number {0}. Please enter another one.").format(po_no)
		)
	# //// Neoffice — paid on two of their quotes or carts, one number makes one order: the other payment that waits is
	# //// closed first.
	others = frappe.get_all(
		"Quotation",
		filters={
			"quotation_to": "Customer",
			"party_name": quotation.party_name,
			"commera_b2b_po_no": po_no,
			"commera_b2b_sales_order": ("is", "not set"),
			"name": ("!=", quotation.name),
		},
		fields=["name", "docstatus", "commera_is_b2b_quote"],
	)
	for row in others:
		# What may still be paid: a quote that was sent, a cart that was not ordered.
		if row.docstatus != cint(row.commera_is_b2b_quote):
			continue
		try:
			validate_cart_is_not_in_checkout(row.name)
		except frappe.ValidationError:
			frappe.clear_last_message()
			frappe.throw(
				_("A payment with the number {0} is already under way. Please enter another one.").format(
					po_no
				)
			)


def validate_selling_price(quotation, payment_mode: str):
	"""ERPNext refuses an order under its cost when Selling Settings say so, and the cost may have risen since the quote was
	sent. Its own sentence names that cost, which is not for the buyer."""
	if not cint(frappe.db.get_single_value("Selling Settings", "validate_selling_price")):
		return
	with system_user_session(), skip_auto_item_price():
		order = map_quote_to_sales_order(quotation, payment_mode)
		order.run_method("calculate_taxes_and_totals")
		try:
			order.validate_selling_price()
		except frappe.ValidationError:
			frappe.clear_last_message()
			frappe.throw(_("The prices of this quote no longer hold. Ask the store for a revised quote."))


# //// Neoffice — upstream refuses the payment of a sent quote once quotes are switched off: the merchant stops taking
# //// requests there, and an offer they sent stays one until its date.
def validate_quote_payable(quotation, customer):
	if not quote_access.may_act(quotation, customer):  # //// Neoffice
		raise frappe.PermissionError
	# //// Neoffice — upstream reads its own order alone: one the merchant makes of it at the desk, be it a draft, is an order
	if quotation.get("commera_b2b_sales_order") or has_linked_order(quotation):
		frappe.throw(_("An order has already been placed for this quote."))
	status = effective_quote_status(quotation)
	if status == "Expired":
		frappe.throw(_("This quote has expired. Request a new quote to continue."))
	if status == "Superseded":
		frappe.throw(_("This quote has been revised. Review the latest version to pay."))
	if status != "Quoted" or cint(quotation.docstatus) != 1:
		frappe.throw(_("Only a sent quote can be paid."))
	# //// Neoffice — the desk submits a quotation whose price on request was left at nothing
	unpriced = {row.item_code for row in quotation.items if flt(row.rate) <= 0 and not row.is_free_item}
	if get_on_request_item_codes(unpriced):
		frappe.throw(_("A price is missing on this quote. Please contact the store."))
	validate_quoted_items(quotation)  # //// Neoffice


def quote_charge_terms(quotation):
	def minor(amount):
		return to_minor_units(flt(amount), quotation.currency)

	return (
		minor(quotation.grand_total),
		minor(get_charge_amount(quotation)),
		[
			(
				row.charge_type,
				row.account_head,
				flt(row.rate),
				minor(row.tax_amount),
				cint(row.included_in_print_rate),
			)
			for row in quotation.taxes
		],
	)


def price_destination(quotation, updates: dict):
	"""//// Neoffice — the charges the shop's rules give this quote with the addresses in `updates`. Upstream's lines,
	taken out of `validate_quote_destination`, which asks twice."""
	# The tax engine skips submitted documents. Price a draft copy without changing the sent quote.
	preview = deepcopy(quotation)
	preview.docstatus = 0
	preview.update(updates)
	with system_user_session(), skip_auto_item_price():
		validate_store_gst_address(preview)
		apply_quote_taxes(preview, refresh_address=True)
	return quote_charge_terms(preview)


# //// Neoffice — `quoted_charges`, `quoted_country`: those of the address this one replaces (quote_acceptance.set_address)
def validate_quote_destination(
	quotation, billing_address=None, shipping_address=None, quoted_charges=None, quoted_country=None
):
	"""Only attach an address to a sent quote if its negotiated charges still hold."""
	from commera.checkout.addresses import validate_store_pickup

	if quotation.custom_is_store_pickup:
		validate_store_pickup(quotation.custom_store)
		return

	addresses = {row.name: row for row in get_customer_addresses(quotation.party_name)}
	countries = AddressCountries.of(get_document_market(quotation))
	quoted_country = quoted_country or get_quoted_country(quotation)  # //// Neoffice
	updates = {}
	for field, candidate in (
		("shipping_address_name", shipping_address),
		("customer_address", billing_address),
	):
		current = quotation.get(field)
		chosen = cstr(candidate).strip()
		if current and chosen and chosen != current:
			frappe.throw(
				_("Your checkout has changed. Please review it before placing your order."),
				CheckoutPriceChangedError,
			)
		name = current or chosen or cstr(shipping_address).strip()
		if not name:
			frappe.throw(_("Choose a delivery address before paying for this quote."))
		if name not in addresses:
			if not current:
				raise frappe.PermissionError
			frappe.throw(_("This address is no longer available. Ask the store for a revised quote."))
		address = addresses[name]
		if not has_address_fields(address) or not frappe.get_cached_value("Country", address.country, "code"):
			frappe.throw(_("Choose a complete address with a street, city and country."))
		# //// Neoffice — an address the merchant's own quote was sent for is accepted: refusing it here left a quote
		# nobody could pay, and a revised one would have been refused the same way.
		if not current:
			countries.validate(address.country)
		if field == "shipping_address_name" and not quote_ships_to(address.country):  # //// Neoffice
			frappe.throw(
				_("We do not deliver to {0}. Please choose another address.").format(_(address.country))
			)
		# //// Neoffice — upstream delivers a quote made for no address to every country of the store's rule, one fee for all
		if field == "shipping_address_name" and not current:
			if not is_delivered_alike(quotation, address.country, quoted_country):
				frappe.throw(
					_("This quote was made for a delivery to {0}. Ask the store for a revised quote.").format(
						_(quoted_country)
					),
					QuoteTermsError,  # //// Neoffice — see above
				)
		text_field = ADDRESS_TEXT[field]
		# //// Neoffice — see is_address_text
		if current and quotation.get(text_field) and not is_address_text(name, quotation.get(text_field)):
			frappe.throw(_("This address has changed. Ask the store for a revised quote."))
		if not current or not quotation.get(text_field):
			# //// Neoffice — rendered here only: upstream rendered every address before comparing
			updates.update({field: name, text_field: render_address(name, check_permissions=False)})

	# //// Neoffice — upstream compares the taxes its rules give today with those of the sent quote. That also refused a
	# quote whose tax template the merchant chose at the desk, and one revised after a surcharge (its rows in another
	# order). Only what the buyer's address changes counts: the same rules, without it and with it.
	charges = price_destination(quotation, updates)
	# //// Neoffice — `quoted_charges`: the address it was sent for is no longer on it
	if charges != quote_charge_terms(quotation) and charges != (
		quoted_charges or price_destination(quotation, {})
	):
		frappe.throw(
			_("Taxes or shipping have changed. Ask the store for a revised quote."),
			QuoteTermsError if updates else CheckoutPriceChangedError,  # //// Neoffice — see QuoteTermsError
		)
	if updates:
		quotation.db_set(updates, update_modified=False)


def start_buyer_quote_payment(
	quote_name: str,
	payment_mode: str,
	*,
	po_no: str | None = None,
	expected_total: float | None = None,
	payment_phone: str | None = None,
	billing_address: str | None = None,
	shipping_address: str | None = None,
	birth_date: str | None = None,  # //// Neoffice — asked by a method with a minimum age (method_rules)
	accepted_method_terms: bool = False,  # //// Neoffice — the terms of the chosen method (method_rules)
	installment_plan: str | None = None,  # //// Neoffice — an invoice paid in parts (method_rules)
	key: str | None = None,  # //// Neoffice — the link of the quote's e-mail (quote_access)
) -> dict:
	# //// Neoffice — a quote is paid like a cart: the method's surcharge, its conditions, and the offline ones.
	from commera.buyer_standing import check_buyer_standing
	from commera.checkout.payments import (
		get_checkout_payment_methods,
		get_gateway_customer,
		validate_free_checkout,
		validate_invoice_currency,
		validate_mpesa_checkout,
	)

	# //// Neoffice — a quote is paid like a cart: the surcharge and the conditions of the method.
	from commera.commera_b2b.method_rules import (
		carry_method_fee,
		check_method_conditions,
		choose_installment_plan,
		price_with_method,
	)

	quotation, customer = load_buyer_quote(quote_name, for_update=True, key=key)  # //// Neoffice — key
	validate_quote_payable(quotation, customer)
	# //// Neoffice — accepted first (quote_acceptance.py): a lead is a customer by then. The names of the customer's
	# //// saved addresses are theirs, signed in: whoever pays by the link types one, and names at most the quote's own.
	if not quote_party.is_settled(quotation):
		frappe.throw(_("Accept the quote before paying for it."))
	if quotation.flags.quote_access == quote_access.LINK:
		known = {None, "", quotation.customer_address, quotation.shipping_address_name}
		if not {billing_address, shipping_address} <= known:
			raise frappe.PermissionError
	quote_access.stamp_paying_browser(quotation)

	if frappe.db.exists(
		"Gateway Payment Request",
		{"ref_doctype": "Quotation", "ref_docname": quotation.name, "status": "Paid"},
	):
		refuse_paid_cart()

	effective_po = (  # //// Neoffice — plain_line
		plain_line(po_no) if po_no is not None else cstr(quotation.get("commera_b2b_po_no")).strip()
	)
	if len(effective_po) > 140:
		frappe.throw(_("Use at most 140 characters for your PO number."))
	if requires_po_number(quotation) and not effective_po:  # //// Neoffice — of a company, never of a person
		frappe.throw(_("Enter a purchase order number before placing your order."))
	if effective_po != cstr(quotation.get("commera_b2b_po_no")).strip():
		quotation.db_set("commera_b2b_po_no", effective_po or None, update_modified=False)
		quotation.commera_b2b_po_no = effective_po or None
	validate_order_number(quotation, effective_po)  # //// Neoffice

	validate_quote_destination(quotation, billing_address, shipping_address)
	validate_selling_price(quotation, payment_mode)  # //// Neoffice
	quote_destination.forget(
		quotation
	)  # //// Neoffice — they pay for this address, whatever they asked before
	# //// Neoffice — upstream refuses the payment when the stock went down since. A quote is asked for a product that is
	# //// sold out, or for more than there is: the merchant who sent it promised the goods, by a date they wrote.

	# //// Neoffice — the surcharge of the chosen method (or its plan): a sent quote is not re-priced, a copy of it is.
	chosen_method = None if is_cod(payment_mode) else resolve_payment_mode(payment_mode)
	choose_installment_plan(quotation, chosen_method, installment_plan)
	priced = price_with_method(quotation, chosen_method)
	payable_total = get_payable_total(priced, payment_mode)
	if expected_total is not None and to_minor_units(expected_total, quotation.currency) != to_minor_units(
		payable_total, quotation.currency
	):
		frappe.throw(
			_("Your quote total is {0}. Please review it before placing your order.").format(
				fmt_money(payable_total, currency=quotation.currency)
			),
			title=_("Order Total Changed"),
			exc=CheckoutPriceChangedError,
		)

	pending_requests = get_pending_cart_payment_requests(quotation.name, for_update=True)
	remember_offline_choice(quotation, None)  # //// Neoffice — set again below when chosen offline
	if payable_total == 0 and get_charge_amount(quotation) == 0:
		validate_free_checkout(quotation, pending_requests)
		place_quote_paid_order(quotation, payment_mode="")
		return {"order_url": get_confirmation_url(quotation.name), "reference_id": quotation.name}

	payment_methods = get_checkout_payment_methods(quotation, strict=True)
	carry_method_fee(quotation, priced)  # //// Neoffice — the order mapped from the quote gets the fee rows

	if is_cod(payment_mode):
		if COD_PAYMENT_MODE not in payment_methods:
			refuse_payment(_("Cash on delivery is not available."), quotation.name)
		check_buyer_standing(quotation, COD_PAYMENT_MODE)  # //// Neoffice — as on a cart
		release_cart_payment_requests(pending_requests, keep_synced_payment=True)
		save_quote_cod_confirmation(quotation, payable_total)
		return {
			"order_url": get_confirmation_url(quotation.name, payment_mode=COD_PAYMENT_MODE),
			"reference_id": quotation.name,
		}

	gateway = resolve_payment_mode(payment_mode)
	if not gateway:
		refuse_payment(
			_("Please select a valid payment mode."),
			quotation.name,
			requested=payment_mode,
			available=get_available_payment_modes(),
		)
	if gateway not in payment_methods:
		refuse_payment(
			_("This payment method is not available for your order."),
			quotation.name,
			gateway=gateway,
			currency=quotation.currency,
		)
	validate_invoice_currency(quotation)
	check_buyer_standing(quotation, gateway)  # //// Neoffice — frozen or over the limit, as on a cart
	check_method_conditions(quotation, gateway, birth_date, accepted_method_terms)  # //// Neoffice
	# //// Neoffice — no gateway: the confirmation page places the order, as on a cart (commera_b2b.offline).
	if is_offline(gateway):
		release_cart_payment_requests(pending_requests, keep_synced_payment=True)
		remember_offline_choice(quotation, gateway)
		frappe.cache.set_value(
			get_cod_total_key(quotation.name), payable_total, expires_in_sec=COD_TOTAL_TTL_SECONDS
		)
		return {
			"order_url": get_confirmation_url(quotation.name, payment_mode=gateway),
			"reference_id": quotation.name,
		}

	charge_amount = get_charge_amount(priced)  # //// Neoffice — with the method's surcharge
	gateway_customer = get_gateway_customer(quotation)
	validate_mpesa_checkout(quotation, gateway, charge_amount, gateway_customer, payment_phone)
	release_cart_payment_requests(pending_requests, keep_synced_payment=True)
	# A failed gateway attempt must not revive an earlier COD confirmation.
	if quotation.get(REVIEWED_CHECKOUT_FIELD):
		save_cod_review(quotation.name, None)
		frappe.cache.delete_value(get_cod_total_key(quotation.name))

	payment_request = frappe.get_doc(
		{
			"doctype": "Gateway Payment Request",
			"gateway": gateway,
			"amount": charge_amount,
			"currency_code": quotation.currency,
			"company": quotation.company,
			"ref_doctype": quotation.doctype,
			"ref_docname": quotation.name,
			"customer_ref": quotation.party_name,
			"customer_address": quotation.customer_address,
			**gateway_customer,
		}
	).insert(ignore_permissions=True)
	return {"order_url": payment_request.order_url, "reference_id": payment_request.name}


def map_quote_to_sales_order(quotation, payment_mode: str):
	"""Map a submitted quote without letting ERPNext reprice negotiated lines."""
	sales_order = _make_sales_order(quotation.name, ignore_permissions=True)
	sales_order.order_type = STORE_ORDER_TYPE
	sales_order.ignore_pricing_rule = 1
	sales_order.commera_is_wholesale = cint(
		quotation.commera_is_wholesale
	)  # //// Neoffice — upstream: always
	sales_order.commera_b2b_quote = quotation.name
	sales_order.custom_ecommerce_payment_mode = payment_mode
	sales_order.skip_delivery_note = cint(
		has_nothing_to_ship(quotation)
	)  # //// Neoffice — as the checkout does
	keep_accepted_addresses(sales_order, quotation)
	copy_purchase_order(sales_order, quotation)
	for so_item, q_item in zip(sales_order.items, quotation.items, strict=False):
		so_item.price_list_rate = flt(q_item.price_list_rate)
		so_item.discount_amount = flt(q_item.discount_amount)
		so_item.discount_percentage = 0
		so_item.rate = flt(q_item.rate)
		so_item.custom_line_attributes = q_item.get("custom_line_attributes")
	set_delivery_date(sales_order)
	fix_payment_schedule_dates(sales_order)
	set_attribution_fields(sales_order)
	return sales_order


def place_quote_paid_order(
	quotation,
	payment_mode: str,
	gateway_amount=None,
	gateway_reference=None,
	*,
	gateway_request=None,
):
	"""Convert a settled quote to an order once, including quotes with nothing due."""
	from commera.checkout.payments import invoice_settled_order, record_checkout_purchase

	if existing := quotation.get("commera_b2b_sales_order"):
		return frappe.get_doc("Sales Order", existing)
	# //// Neoffice — the merchant ordered it at the desk while its buyer was paying: the money is kept and told to the
	# //// shop (doc_events/payment_request.py), never a second order.
	if has_linked_order(quotation):
		frappe.throw(_("An order has already been placed for this quote."))

	shopper = get_order_shopper(quotation)
	with print_language(quotation.language), system_user_session(), skip_auto_item_price():
		changes = keep_accepted_checkout(quotation)
		sales_order = map_quote_to_sales_order(quotation, payment_mode)
		sales_order.flags.ignore_permissions = True
		sales_order.insert()
		set_order_access_key(sales_order)
		sales_order.submit()
		note_checkout_changes(sales_order, changes)

		quotation.db_set(
			{"commera_b2b_quote_status": "Accepted", "commera_b2b_sales_order": sales_order.name},
			update_modified=True,
		)

		paid = invoice_settled_order(
			sales_order, payment_mode, gateway_amount, gateway_reference, gateway_request
		)

	stamp_order_owner(sales_order, shopper)
	record_checkout_purchase(sales_order, shopper, payment_mode, paid)
	return sales_order


def get_quote_cod_version(quotation) -> str:
	"""A digest of the quote revision and terms a cash on delivery buyer approves."""
	content = {
		"quote": quotation.name,
		"checkout": get_checkout_version(quotation),
		"currency": (quotation.currency, flt(quotation.conversion_rate)),
		"addresses": (quotation.customer_address, quotation.shipping_address_name),
		"charges": [
			(row.charge_type, row.account_head, row.description, flt(row.rate), flt(row.tax_amount))
			for row in quotation.taxes
		],
		"amount": get_charge_amount(quotation),
	}
	return sha256_hash(frappe.as_json(content))


def save_quote_cod_confirmation(quotation, total: float):
	"""The quotation holds what was approved; the cache key only limits how long the approval lasts."""
	quotation.db_set(
		{REVIEWED_CHECKOUT_FIELD: get_quote_cod_version(quotation), REVIEWED_TOTAL_FIELD: total},
		update_modified=False,
	)
	frappe.cache.set_value(get_cod_total_key(quotation.name), total, expires_in_sec=COD_TOTAL_TTL_SECONDS)


def validate_quote_cod_confirmation(quotation):
	"""Refuse a confirmation that is missing, expired, or given for other terms."""
	is_live = frappe.cache.get_value(get_cod_total_key(quotation.name), expires=True) is not None
	if is_live and quotation.get(REVIEWED_CHECKOUT_FIELD) == get_quote_cod_version(quotation):
		return
	frappe.throw(
		_("Your checkout has changed. Please review it before placing your order."),
		title=_("Checkout Changed"),
		exc=CheckoutPriceChangedError,
	)


def validate_quote_cod_order_total(quotation, sales_order):
	"""The order must cost exactly what the buyer approved, in the currency they approved."""
	currency = quotation.currency
	confirmed_total = flt(quotation.get(REVIEWED_TOTAL_FIELD))
	order_total = get_charge_amount(sales_order)
	if sales_order.currency == currency and to_minor_units(confirmed_total, currency) == to_minor_units(
		order_total, currency
	):
		return
	frappe.throw(
		_("Your order total has changed to {0}. Please review it before placing your order.").format(
			fmt_money(order_total, currency=sales_order.currency)
		),
		title=_("Order Total Changed"),
		exc=CheckoutPriceChangedError,
	)


def place_quote_cod_order(quotation_name: str):
	"""Place a COD Sales Order from a submitted quote, idempotent under row lock."""
	from commera.checkout.payments import get_checkout_payment_methods

	quotation, customer = load_buyer_quote(quotation_name, for_update=True)
	if existing := quotation.get("commera_b2b_sales_order"):
		return frappe.get_doc("Sales Order", existing)
	validate_quote_payable(quotation, customer)
	if COD_PAYMENT_MODE not in get_checkout_payment_methods(quotation, strict=True):
		refuse_payment(_("Cash on delivery is not available."), quotation.name)
	from commera.buyer_standing import check_buyer_standing  # //// Neoffice — as place_cod_order does

	check_buyer_standing(quotation, COD_PAYMENT_MODE)

	validate_quote_cod_confirmation(quotation)
	validate_quote_destination(quotation)

	shopper = get_order_shopper(quotation)
	with system_user_session(), skip_auto_item_price():
		sales_order = map_quote_to_sales_order(quotation, COD_PAYMENT_MODE)
		cod_charge = get_cod_charge(quotation)
		if cod_charge:
			account_head = frappe.get_cached_value(
				"Commera Settings", "Commera Settings", "charge_account_head"
			)
			add_cod_charge(sales_order, cod_charge, account_head)
		sales_order.calculate_taxes_and_totals()
		validate_quote_cod_order_total(quotation, sales_order)
		frappe.db.after_commit.add(partial(frappe.cache.delete_value, get_cod_total_key(quotation.name)))

		sales_order.flags.ignore_permissions = True
		sales_order.insert()
		# Saving recalculates and runs hooks, so the stored total is checked too; a refusal rolls it back.
		validate_quote_cod_order_total(quotation, sales_order)
		set_order_access_key(sales_order)
		quotation.db_set(
			{"commera_b2b_quote_status": "Accepted", "commera_b2b_sales_order": sales_order.name},
			update_modified=True,
		)

	stamp_order_owner(sales_order, shopper)
	log_purchase(sales_order, visitor_user=shopper)
	fire_event("order_placed", "Sales Order", sales_order.name)
	telemetry.capture("order_received", {"payment_mode": "cod"})
	return sales_order


# //// Neoffice — an accepted quote paid without a gateway (commera_b2b.offline), as a cart is.
def place_quote_offline_order(quotation_name: str, method: str):
	"""Place a quote's order on the offline method chosen on the quote page, idempotent under row lock."""
	from commera.buyer_standing import check_buyer_standing
	from commera.checkout.payments import get_checkout_payment_methods

	# //// Neoffice — an invoice paid in parts: the plan chosen on the quote page.
	from commera.commera_b2b.method_rules import PLAN_FIELD, choose_installment_plan
	from commera.commera_b2b.offline import CHOICE_FIELD, TRANSFER, hold_for_payment, set_order_payment_terms

	quotation = frappe.get_doc("Quotation", quotation_name, for_update=True)
	if existing := quotation.get("commera_b2b_sales_order"):
		return frappe.get_doc("Sales Order", existing)
	open_to_order = effective_quote_status(quotation) == "Quoted" and cint(quotation.docstatus) == 1
	# //// Neoffice — may_act: whoever the quote opens to, not an approved wholesale buyer alone
	if not open_to_order or has_linked_order(quotation) or not quote_access.may_act(quotation):
		refuse_payment(_("This quote is no longer available to order."), quotation.name)
	# A crafted confirmation link must never order on a method the buyer did not choose.
	if quotation.get(CHOICE_FIELD) != method:
		refuse_payment(_("Choose your payment method on the checkout page."), quotation.name)
	if method not in get_checkout_payment_methods(quotation, strict=True):
		refuse_payment(_("This payment method is not available for your order."), quotation.name)
	check_buyer_standing(quotation, method)
	validate_quote_destination(quotation)  # as upstream does for cash on delivery
	# //// Neoffice — the plan the buyer chose must still exist and fit the total of the quote.
	choose_installment_plan(quotation, method, quotation.get(PLAN_FIELD) if method == ACCOUNT else None)

	shopper = get_order_shopper(quotation)
	with print_language(quotation.language), system_user_session(), skip_auto_item_price():
		changes = keep_accepted_checkout(quotation)
		sales_order = map_quote_to_sales_order(quotation, method)
		# //// Neoffice — on account, or on the plan the buyer chose.
		set_order_payment_terms(sales_order, method, quotation)
		fix_payment_schedule_dates(sales_order)
		sales_order.flags.ignore_permissions = True
		sales_order.insert()
		set_order_access_key(sales_order)
		sales_order.submit()
		note_checkout_changes(sales_order, changes)
		quotation.db_set(
			{"commera_b2b_quote_status": "Accepted", "commera_b2b_sales_order": sales_order.name},
			update_modified=True,
		)
		if method == TRANSFER:
			hold_for_payment(sales_order)

	stamp_order_owner(sales_order, shopper)
	log_purchase(sales_order, visitor_user=shopper)
	fire_event("order_placed", "Sales Order", sales_order.name)
	gateway_settings = frappe.get_cached_value(PROFILE_DOCTYPE, method, "gateway_settings")
	telemetry.capture("order_received", {"payment_mode": telemetry.get_provider(gateway_settings)})
	return sales_order
