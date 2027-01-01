# //// Neoffice — added file (no upstream equivalent)
"""The page « Ask for a quote » (/cart/quote): the cart's lines, or the one product whose page led here."""

import frappe
from frappe.utils import cint, cstr

from commera import guest_forms, guest_gates
from commera.b2b import quote_requests
from commera.b2b.neo_quotes import validate_quotable_lines
from commera.b2b.neo_settings import is_reseller
from commera.b2b.settings import get_wholesale_customer
from commera.checkout.guest import is_guest
from commera.checkout.stock import get_cart_price, validate_items_listed
from commera.commera.doctype.commera_cart.commera_cart import MAX_LINE_QUANTITY
from commera.localization.address_countries import AddressCountries
from commera.localization.address_states import get_phone_countries
from commera.localization.market_prices import MarketPrices
from commera.sdk import account
from commera.sdk.lines import LineProducts
from commera.webshop_catalog.quantities import add_units


def describe(form) -> dict | None:
	"""None: this page has nothing to ask for here. `form`: item, qty and `sold_out` when a product leads to it."""
	if not quote_requests.may_request():
		return None
	lines, source = None, quote_requests.CART
	if item_code := cstr(form.get("item")).strip():
		line = describe_product(item_code, min(max(cint(form.get("qty")), 1), MAX_LINE_QUANTITY))
		if not line:
			return None
		lines = [line]
		source = quote_requests.SOLD_OUT if cint(form.get("sold_out")) else quote_requests.PRODUCT
	elif guest_gates.is_cart_closed():
		return None
	return {
		"lines": lines,
		"source": source,
		"currency": MarketPrices.current().currency,
		"is_cart": guest_gates.has_request_cart(),
		"form": guest_forms.QUOTE if is_guest() else None,
		"person": None if is_guest() else describe_person(),
		"asks_po_no": not is_guest() and is_reseller(get_wholesale_customer()),
		"needs_po_no": bool(cint(frappe.get_cached_doc("Commera Settings").get("b2b_require_po_number"))),
		"phone_countries": get_phone_countries(),
		"country": AddressCountries.current().default_country(),
		"accept": ",".join(f".{extension}" for extension in quote_requests.FILE_STARTS),
		"max_file_bytes": quote_requests.MAX_FILE_BYTES,
	}


def describe_product(item_code: str, qty: int) -> dict | None:
	"""The product as a line of the cart shows it, without the price the shop does not tell this reader."""
	try:
		validate_items_listed([item_code])
		on_request = validate_quotable_lines([{"item_code": item_code, "qty": qty}])
	except frappe.ValidationError:
		frappe.clear_last_message()
		return None
	rate = None
	if item_code not in on_request and not guest_gates.hides_prices():
		_compare_at, rate = get_cart_price(item_code)
	line = {
		"item_code": item_code,
		"qty": qty,
		"title": frappe.get_cached_value("Item", item_code, "item_name"),
		"product": LineProducts([item_code]).get_cart_products().get(item_code),
		"rate": rate,
		"amount": None if rate is None else rate * qty,
		"on_request": rate is None,
	}
	add_units([line])
	return line


def describe_person() -> dict:
	profile = account.get_profile()
	customer = get_wholesale_customer()
	return {
		"full_name": profile["full_name"],
		"email": profile["email"],
		"phone": profile["phone"] or "",
		"company": (customer.get("commera_b2b_company_name") or customer.customer_name) if customer else "",
	}
