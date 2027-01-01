# //// Neoffice — added file (no upstream equivalent). The old shop's links that carry a code.
"""A link that carries a discount code or a sales partner's code, kept in the shopper's browser for a day.

`?sp=` credits a sales partner on the order, `?coupon=`, `?cc=` and `?discount=` put a code on the cart.
"""

from hashlib import sha256
from urllib.parse import unquote

import frappe
from frappe import _
from frappe.rate_limiter import rate_limit
from frappe.utils.data import cstr

CODE_PARAMS = ("coupon", "cc", "discount")
PARTNER_PARAM = "sp"
CODE_COOKIE = "commera_link_code"
PARTNER_COOKIE = "commera_link_partner"
# The refused code and the reason the shopper has read, as one mark.
TOLD_COOKIE = "commera_link_told"
LINK_MAX_AGE = 24 * 60 * 60
MAX_CODE_LENGTH = 140
# The counter of the cart's code field: a link is no faster way to try codes.
CODE_FIELD_COUNTER = "commera.api.storefront.browser_cart.apply_discount_code"


def remember_link_codes():
	"""before_request: a page opened with a code in its address keeps it for the cart and the checkout."""
	from commera.localization.routing import is_page_path

	request = getattr(frappe.local, "request", None)
	if not request or request.method != "GET" or not is_page_path(request.path):
		return
	for params, cookie in ((CODE_PARAMS, CODE_COOKIE), ((PARTNER_PARAM,), PARTNER_COOKIE)):
		value = next((read_value(request.args.get(param)) for param in params if request.args.get(param)), "")
		if value:
			frappe.local.cookie_manager.set_cookie(cookie, value, max_age=LINK_MAX_AGE, httponly=True)


def read_value(raw) -> str:
	value = cstr(raw).strip()
	return value if value and len(value) <= MAX_CODE_LENGTH else ""


def get_link_value(params: tuple[str, ...], cookie: str) -> str:
	"""The code of this request's address, else the one kept from an earlier page."""
	request = getattr(frappe.local, "request", None)
	if not request:
		return ""
	for param in params:
		if value := read_value(request.args.get(param)):
			return value
	return read_value(unquote(request.cookies.get(cookie) or ""))


def apply_link_code() -> bool:
	"""The cart page and the checkout of every theme: the link's code goes on the cart, once, and is then forgotten.
	True when the cart took it."""
	from commera.commera.doctype.commera_cart.commera_cart import get_session_cart
	from commera.discounts.codes import normalize_code
	from commera.discounts.selection import get_discount_codes

	code = get_link_value(CODE_PARAMS, CODE_COOKIE)
	cart = get_session_cart(for_update=False) if code else None
	if not cart or not cart.lines:
		return False  # nothing in the cart yet: the code waits for the first line
	taken = False
	try:
		if normalize_code(code) not in get_discount_codes(cart):
			priced = add_counted_code(code)
			# A page is read with GET, which Frappe rolls back: the shopper's own cart keeps its new code.
			frappe.local.flags.commit = taken = True
			tell_dropped_code(code, priced["discount_codes"])
	except frappe.ValidationError as refusal:
		frappe.clear_messages()  # a code the shop refuses, or asked too often, is not an error page
		tell_refusal(code, cstr(refusal))
	except Exception:
		frappe.log_error(
			"A code of a link could not be put on the cart", frappe.get_traceback(), defer_insert=True
		)
		tell_refusal(code, _("Something went wrong, please try again."))
	forget_link_code()
	return taken


def tell_dropped_code(code: str, states: list[dict]):
	"""The cart moved to the visitor's market, where the code takes nothing off: said as the cart's summary says it."""
	from commera.discounts.codes import normalize_code

	for state in states:
		if state.get("removed") and state["code"] == normalize_code(code):
			dropped = _("The code {0} was removed.").format(state["code"])
			tell_refusal(code, f"{dropped} {cstr(state['reason'])}".strip())


def tell_refusal(code: str, reason: str):
	"""The page being drawn says why. Not twice of a code kept from an earlier page: a shopper who goes back to the
	page of the link keeps its code again, and has read this reason."""
	asked_here = any(frappe.local.request.args.get(param) for param in CODE_PARAMS)
	mark = sha256(f"{code} {reason}".encode()).hexdigest()
	if not asked_here and mark == get_link_value((), TOLD_COOKIE):
		return
	frappe.local.flags.commera_link_refusal = {"code": code, "reason": reason}
	frappe.local.cookie_manager.set_cookie(TOLD_COOKIE, mark, max_age=LINK_MAX_AGE, httponly=True)


def get_link_code_refusal() -> dict | None:
	"""Jinja: the link's code the shop refused as it drew this page, and the reason its code field gives."""
	return frappe.local.flags.get("commera_link_refusal")


def forget_link_code():
	"""The cookie of the code goes: not sent again, and not set again by this very request."""
	frappe.local.cookie_manager.cookies.pop(CODE_COOKIE, None)
	frappe.local.cookie_manager.delete_cookie(CODE_COOKIE)


@rate_limit(limit=30, seconds=60 * 60, endpoint=CODE_FIELD_COUNTER)
def add_counted_code(code: str) -> dict:
	"""Counted with the tries of the cart's code field, same limit and same hour (frappe15._rate_limit)."""
	from commera.sdk import cart as cart_sdk

	return cart_sdk.add_discount_code(code)


def get_link_partner() -> str | None:
	"""The sales partner whose code the link carried, if the shop knows it."""
	code = get_link_value((PARTNER_PARAM,), PARTNER_COOKIE)
	return (code and frappe.db.get_value("Sales Partner", {"referral_code": code}, "name")) or None


def apply_link_partner(quotation) -> None:
	"""The checkout: the partner is written on the cart, so the order made from it is credited to them."""
	partner = get_link_partner()
	if not (partner and quotation and quotation.get("name")):
		return
	if quotation.get("referral_sales_partner") == partner:
		return
	quotation.referral_sales_partner = partner
	frappe.db.set_value("Quotation", quotation.name, "referral_sales_partner", partner, update_modified=False)
