# //// Neoffice — added file (no upstream equivalent)
"""The quotes of any buyer, beside the wholesale ones: asked from the cart, opened by a link, revised, delivered to another
address, paid by a method with conditions."""

from copy import deepcopy

import frappe
from erpnext.stock.doctype.item import item as erpnext_item
from frappe import _
from frappe.translate import print_language
from frappe.utils import cint, cstr, flt, get_datetime, getdate, nowdate

from commera import shop
from commera.analytics.events import log_purchase
from commera.b2b import quote_access, quote_destination, quote_party
from commera.b2b import quotes as upstream
from commera.b2b.neo_settings import get_buyer_customer, is_reseller, plain_line, plain_text
from commera.b2b.settings import is_b2b_enabled
from commera.checkout.guest import get_guest_cart_key, is_guest
from commera.checkout.item_price_guard import skip_auto_item_price
from commera.checkout.paid_checkout import (
	ADDRESS_TEXT,
	is_address_text,
	keep_accepted_checkout,
	note_checkout_changes,
)
from commera.checkout.placement import get_order_shopper, stamp_order_owner
from commera.checkout.prices import describe_items, get_document_market, price_regular_lines
from commera.checkout.quotation import fix_payment_schedule_dates
from commera.checkout.refusals import CheckoutPriceChangedError, refuse_payment
from commera.checkout.session import (
	recheck_cart_checkout,
	validate_cart_is_not_in_checkout,
	validate_store_gst_address,
)
from commera.checkout.taxes import apply_address_tax_category
from commera.commera.doctype.commera_cart.commera_cart import clear_ordered_cart, get_session_cart
from commera.commera_b2b.offline import ACCOUNT
from commera.commera_loyalty.product import check_card_line, get_chosen_amount, get_currency_refusal
from commera.commera_loyalty.sales import get_card_item
from commera.commera_payment_gateways.connectors import PROFILE_DOCTYPE
from commera.customers.party import get_user_email
from commera.events.outbox import fire_event
from commera.localization.address_countries import AddressCountries
from commera.localization.country_switcher import get_country_names, get_store_country
from commera.localization.market_prices import MarketPrices
from commera.orders.access import set_order_access_key
from commera.platform import telemetry
from commera.platform.session import system_user_session
from commera.sdk.cart import validate_market_prices
from commera.search.spellings import finder
from commera.shipping.audience import are_delivered_alike
from commera.shipping.coverage import get_store_shipping_rule, ships_to
from commera.shipping.pricing import has_rule_options
from commera.webshop_catalog import order_warehouses
from commera.webshop_catalog.shown_prices import without_messages
from commera.webshop_catalog.storefront import get_on_request_item_codes


def narrow(rows: list[dict], search: str) -> list[dict]:
	"""The quotes a text finds: by their number, who asked, their company, their reference, the contact."""
	found = finder(search)
	said = ("name", "display_id", "customer_name", "company_name", "po_no", "contact")
	return [row for row in rows if found(*(row.get(field) for field in said))]


# Upstream revises a sent or an expired quote only: one marked lost at the desk could not be made again
def is_revisable(quotation) -> bool:
	"""Declined by its buyer or withdrawn by the merchant, a quote is cancelled: that one stays closed."""
	if cint(quotation.docstatus) != 1 or quotation.get("commera_b2b_sales_order"):
		return False
	return (
		upstream.effective_quote_status(quotation) in ("Quoted", "Expired")
		or quotation.get("status") == "Lost"
	)


# Upstream reads "whose quote" and "may they act on it" as one: split, so that a buyer whose
# access was withdrawn keeps reading their quotes. Acting on one still needs an approved account.
def is_quote_of_customer(quotation, customer) -> bool:
	if not quotation or not customer or not cint(quotation.get("commera_is_b2b_quote")):
		return False
	return quotation.quotation_to == "Customer" and quotation.party_name == customer.name


def has_buyer_quotes() -> bool:
	"""The account menu keeps the way to the quotes of whoever has one, a withdrawn buyer included."""
	return any(frappe.db.exists("Quotation", filters) for filters in get_buyer_quote_filters())


def get_buyer_quote_filters() -> list[dict]:
	"""The signed-in buyer's quotes: those of their customer, and those sent to the address they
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


# An address abroad has a tax category of its own, and with it the VAT of each line. ERPNext
# fills them once and keeps them: a quote moved home stayed at the 0% of an export.
def follow_tax_category(quotation):
	earlier = cstr(quotation.tax_category)
	apply_address_tax_category(quotation)
	if cstr(quotation.tax_category) != earlier:
		quotation.set_missing_item_details(for_validate=True)


# A quote takes what the shop sells this buyer, and the products whose price is on request: those come
# without a price, and the merchant gives it. Returned: their item codes. That the shop lists them is upstream's check
# (resolve_quote_lines).
def validate_quotable_lines(lines: list[dict]) -> set[str]:
	item_codes = {cstr(line["item_code"]) for line in lines}
	cards = [line for line in lines if line["item_code"] == get_card_item()]
	if cards and (refusal := get_currency_refusal()):
		frappe.throw(refusal)
	on_request = get_on_request_item_codes(item_codes) & MarketPrices.current().get_unavailable(
		list(item_codes)
	)
	validate_market_prices(item_codes - on_request)
	# The page of a gift card says no amount to ask a quote for: the merchant writes it, as any price on request.
	return on_request | {
		line["item_code"] for line in cards if get_chosen_amount(line.get("attributes")) <= 0
	}


def has_a_price_to_write(unpriced: set[str]) -> bool:
	"""Whether one of these lines, left at nothing, is one whose price only the merchant gives."""
	return get_card_item() in unpriced or bool(get_on_request_item_codes(unpriced))


# The checks of upstream's submit_quote_request, before the anti-robot of a visitor's
# request (quote_requests.is_a_person) and before anything is written.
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
	# upstream looks for the account's e-mail here
	cart = None if lines is not None else get_session_cart(for_update=False)
	quote_lines = upstream.resolve_quote_lines(lines, cart)
	if not quote_lines:
		frappe.throw(_("Add at least one item before requesting a quote."))
	# the amount of a gift card is checked when it goes into the cart, and here when it comes without a cart
	for line in quote_lines if cart is None else ():
		if get_chosen_amount(line["attributes"]) > 0:
			check_card_line(line["item_code"], line["attributes"])
	# upstream quotes anything called by hand: an offline item (showing its pro price), one with
	# no price at 0.00, an unknown code as a server error. A quote takes what the shop sells this buyer.
	on_request = validate_quotable_lines(quote_lines)
	return frappe._dict(
		cart=cart,
		lines=quote_lines,
		on_request=on_request,
		po_no=po_clean,
		needed_by=needed_date,
		note=plain_text(note_clean),  # plain_text
	)


# Price_regular_lines asks the price lists of every line at 0: those on request would get theirs.
def price_request_lines(quotation, prices, on_request: set[str]):
	lines = quotation.items
	quotation.items = [row for row in lines if row.item_code not in on_request]
	price_regular_lines(quotation, prices)
	quotation.items = lines


# Upstream asks ERPNext for no rule here: the page said 90, the cart too, and the request started at 100.
def set_request_values(quotation):
	"""The ERP's rules are taken off as in a cart, and then left out: from here on the price is the one the merchant writes. An
	article a rule gives is theirs to add, and a price on request stays theirs to say."""
	kept = {"order_type": quotation.order_type, "ignore_pricing_rule": 1}
	quotation.update({"order_type": "Shopping Cart", "ignore_pricing_rule": 0})
	asked = list(quotation.items)
	on_request = [row for row in asked if not flt(row.price_list_rate)]
	with without_messages():
		quotation.run_method("set_missing_values")
		quotation.calculate_taxes_and_totals()
	quotation.update({**kept, "pricing_rules": []})
	quotation.items = asked
	for row in asked:
		row.pricing_rules = None
		# ERPNext 15 would add the margin of the rule again to whatever price the merchant writes.
		if row.margin_type:
			row.update({"margin_type": None, "margin_rate_or_amount": 0})
			upstream.apply_line_rate(row, row.rate)
	for row in on_request:
		row.update(dict.fromkeys(("price_list_rate", "rate", "discount_percentage", "discount_amount"), 0))


def lost_its_price(item) -> bool:
	"""ERPNext left no rate on the line. Not one whose whole price a rule takes off: there is nothing to pay."""
	taken_off = flt(item.discount_percentage) or flt(item.discount_amount)
	return flt(item.price_list_rate) > 0 and flt(item.rate) <= 0 and not taken_off


# A visitor's cart is known by their browser's key, which the request itself does not keep.
def clear_requested_cart(lines, user: str, quotation=None):
	browser = get_guest_cart_key() if is_guest() else None
	asked = {**(quotation.as_dict() if quotation else {}), "custom_guest_cart_key": browser, "items": lines}
	clear_ordered_cart(frappe._dict(asked), None if browser else user)


# Added functions (no upstream equivalent)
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


# Upstream delivers by the store's Shipping Rule alone. Our delivery options priced by other ERP rules
# go further than it, and the merchant typed this quote's delivery: the store rule then refuses no country. The store
# rule may have an option of its own, made before it became the store's: that one goes no further than the rule.
def quote_ships_to(country: str) -> bool:
	rule = get_store_shipping_rule()
	# the options of other rules only, see above
	return not rule or ships_to(rule, country) or has_rule_options(other_than=rule)


# Added functions: the merchant typed one delivery fee, for the address of the quote or, when it has none,
# for a delivery at home. It holds wherever the shop's own delivery is the same.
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


# Asked by a visitor, a quote is made for no address: the one it has was typed through its link, or is
# that of an earlier order without an account (ERPNext fills it in), and may be typed again until it is paid.
def is_address_from_link(quotation) -> bool:
	return quotation.owner == "Guest"


# Upstream takes a line at nothing (a negative price typed on the screen becomes 0) and emails
# the quote at 0.00, even to a customer whose wholesale access was just withdrawn.
def validate_quote_prices(quotation):
	if any(flt(row.rate) <= 0 for row in quotation.items):
		frappe.throw(_("Enter a unit price above zero for every line."))


# Upstream keeps the shop's own price beside the one quoted
def forget_hidden_prices(quotation) -> None:
	"""A shop that shows its prices to nobody gives one here: its own, kept beside it as the price before discount,
	would be printed on the quote, its e-mail, the order and the invoice."""
	from commera.guest_gates import shows_no_price

	if shows_no_price():
		for row in quotation.items:
			row.update({"price_list_rate": row.rate, "discount_amount": 0, "discount_percentage": 0})


def validate_quote_recipient(quotation):
	if not cint(quotation.get("commera_is_wholesale")):  # anybody's quote
		if quotation.quotation_to == "Customer" and frappe.db.get_value(
			"Customer", quotation.party_name, "disabled"
		):
			frappe.throw(_("This customer is disabled. Enable them before sending the quote."))
		return
	# approved, or of a group the quote's shop admits.
	fields = ["name", "disabled", "commera_b2b_status"]
	customer = frappe.db.get_value("Customer", quotation.party_name, fields, as_dict=True)
	approved = customer and not customer.disabled and is_reseller(customer, quotation.get(shop.STAMP_FIELD))
	if not approved:
		frappe.throw(
			_("This customer no longer has wholesale access. Approve them again before sending the quote.")
		)


# Added functions: what ERPNext refuses of the order is said before the payment. Said after it, the buyer
# has paid and there is no order.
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
	# paid on two of their quotes or carts, one number makes one order: the other payment that waits is
	# closed first.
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


def validate_order(quotation, payment_mode: str):
	"""What ERPNext would refuse of the order, said before the quote is paid."""
	order_warehouses.refuse_what_the_erp_would(quotation)
	validate_selling_price(quotation, payment_mode)


def validate_selling_price(quotation, payment_mode: str):
	"""ERPNext refuses an order under its cost when Selling Settings say so, and the cost may have risen since the quote was
	sent. Its own sentence names that cost, which is not for the buyer."""
	if not cint(frappe.db.get_single_value("Selling Settings", "validate_selling_price")):
		return
	with system_user_session(), skip_auto_item_price():
		order = upstream.map_quote_to_sales_order(quotation, payment_mode)
		order.run_method("calculate_taxes_and_totals")
		try:
			order.validate_selling_price()
		except frappe.ValidationError:
			frappe.clear_last_message()
			frappe.throw(_("The prices of this quote no longer hold. Ask the store for a revised quote."))


# As upstream's lock_for_edit: the payments of a quote before the quote, for the paid hook holds its request while it waits for
# the quote. Read again with its key, which a plain read forgets.
def lock_buyer_quote(quote_name: str, key: str | None = None):
	"""The quote its buyer is about to change: a payment that settles meanwhile is over first, and refuses the change."""
	quotation, customer = upstream.load_buyer_quote(quote_name, key=key)
	upstream.validate_quote_payable(quotation, customer)
	released = validate_cart_is_not_in_checkout(quotation.name)
	quotation, customer = upstream.load_buyer_quote(quote_name, for_update=True, key=key)
	recheck_cart_checkout(quotation, released, allow_submitted=True)
	return quotation, customer


# Upstream writes the fields of a quote once no earlier payment can settle: one that does commits, and its order
# would read what the buyer chose since.
def take_choice(quotation, method: str | None, installment_plan: str | None) -> dict:
	"""What the buyer chose to pay with, set in memory. Returned for `save_quote_fields`: the browser that pays, the
	address asked for before (they pay for this one), the plan of an invoice, and no offline method yet."""
	from commera.commera_b2b.method_rules import PLAN_FIELD, check_installment_plan
	from commera.commera_b2b.offline import CHOICE_FIELD

	plan = check_installment_plan(quotation, method, installment_plan)
	values = {
		**quote_access.get_browser_mark(quotation),
		**quote_destination.get_forgotten(quotation),
		CHOICE_FIELD: "",
	}
	if quotation.meta.has_field(PLAN_FIELD):
		values[PLAN_FIELD] = plan.name if plan else ""
	quotation.update(values)
	return values


def price_destination(quotation, updates: dict):
	"""The charges the shop's rules give this quote with the addresses in `updates`. Upstream's lines,
	taken out of `validate_quote_destination`, which asks twice."""
	# The tax engine skips submitted documents. Price a draft copy without changing the sent quote.
	preview = deepcopy(quotation)
	preview.docstatus = 0
	preview.update(updates)
	with system_user_session(), skip_auto_item_price():
		validate_store_gst_address(preview)
		upstream.apply_quote_taxes(preview, refresh_address=True)
	return upstream.quote_charge_terms(preview)


# An accepted quote paid without a gateway (commera_b2b.offline), as a cart is.
def place_quote_offline_order(quotation_name: str, method: str):
	"""Place a quote's order on the offline method chosen on the quote page, idempotent under row lock."""
	from commera.buyer_standing import check_buyer_standing
	from commera.checkout.gateways import get_checkout_payment_methods

	# an invoice paid in parts: the plan chosen on the quote page.
	from commera.commera_b2b.method_rules import PLAN_FIELD, choose_installment_plan
	from commera.commera_b2b.offline import CHOICE_FIELD, TRANSFER, hold_for_payment, set_order_payment_terms

	quotation = frappe.get_doc("Quotation", quotation_name, for_update=True)
	if existing := quotation.get("commera_b2b_sales_order"):
		return frappe.get_doc("Sales Order", existing)
	open_to_order = upstream.effective_quote_status(quotation) == "Quoted" and cint(quotation.docstatus) == 1
	# may_act: whoever the quote opens to, not an approved wholesale buyer alone
	if not open_to_order or has_linked_order(quotation) or not quote_access.may_act(quotation):
		refuse_payment(_("This quote is no longer available to order."), quotation.name)
	# A crafted confirmation link must never order on a method the buyer did not choose.
	if quotation.get(CHOICE_FIELD) != method:
		refuse_payment(_("Choose your payment method on the checkout page."), quotation.name)
	if method not in get_checkout_payment_methods(quotation, strict=True):
		refuse_payment(_("This payment method is not available for your order."), quotation.name)
	check_buyer_standing(quotation, method)
	# as upstream does for cash on delivery
	upstream.save_quote_fields(quotation, upstream.validate_quote_destination(quotation))
	# the plan the buyer chose must still exist and fit the total of the quote.
	choose_installment_plan(quotation, method, quotation.get(PLAN_FIELD) if method == ACCOUNT else None)

	shopper = get_order_shopper(quotation)
	with print_language(quotation.language), system_user_session(), skip_auto_item_price():
		changes = keep_accepted_checkout(quotation)
		sales_order = upstream.map_quote_to_sales_order(quotation, method)
		# on account, or on the plan the buyer chose.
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
