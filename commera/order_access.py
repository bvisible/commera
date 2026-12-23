import hmac
from urllib.parse import urlencode, urljoin, urlsplit

import frappe
from frappe import _
from frappe.query_builder import DocType
from frappe.query_builder.functions import Lower
from frappe.utils import add_days, cint, cstr, get_datetime, get_url, now_datetime

from commera import shop  # //// Neoffice — several shops (shop.py)
from commera.localization import StorefrontLanguages

OWNER_ACCESS = "owner"
FULL_ACCESS = "full"
LIMITED_ACCESS = "limited"
# //// Neoffice — an order of the customer this portal account orders for, which someone else placed: read only.
CUSTOMER_ACCESS = "customer"

# //// Neoffice — the old shop raised a card payment on a draft order named this way: nothing was bought.
PLACEHOLDER_PREFIX = "PENDING-"
NOT_A_PLACEHOLDER = ["name", "not like", f"{PLACEHOLDER_PREFIX}%"]

ORDER_ACCESS_FIELDS = (
	"name",
	"owner",
	"creation",
	"custom_order_access_key",
	"custom_order_access_key_issued_on",
)


def set_order_access_key(sales_order) -> str:
	# Idempotent: the confirmation email can issue the key before checkout does, and both must share one link.
	return sales_order.get("custom_order_access_key") or reset_order_access_key(sales_order)


def reset_order_access_key(sales_order) -> str:
	key = frappe.generate_hash(length=32)
	sales_order.db_set(
		{"custom_order_access_key": key, "custom_order_access_key_issued_on": now_datetime()},
		update_modified=False,
	)
	return key


def _normalize_authority(authority: str, scheme: str) -> tuple[str, int | None] | None:
	try:
		parsed = urlsplit(f"//{authority}")
		port = parsed.port
	except ValueError:
		return None
	if parsed.netloc != authority or not parsed.hostname or parsed.username is not None:
		return None
	default_port = {"http": 80, "https": 443}.get(scheme)
	return parsed.hostname.removesuffix("."), None if port == default_port else port


def get_order_email_origin(stamp: str | None = None) -> str:
	# //// Neoffice — several shops: an order's e-mail links back to the shop it was made in.
	if origin := shop.get_origin(stamp):
		return origin
	if frappe.conf.host_name or frappe.conf.hostname:
		return get_url(allow_header_override=False)

	request = getattr(frappe.local, "request", None)
	secure = request and (request.is_secure or frappe.get_request_header("X-Forwarded-Proto") == "https")
	request_scheme = "https" if secure else "http"
	request_authority = _normalize_authority(request.host, request_scheme) if request else None
	canonical_origin = None
	matches = []
	for entry in frappe.conf.domains or ():
		domain = entry if isinstance(entry, str) else entry.get("domain")
		if not domain:
			continue
		has_scheme = "://" in domain
		origin = urlsplit(domain if has_scheme else f"https://{domain}")
		authority = origin.netloc
		canonical_origin = canonical_origin or f"{origin.scheme}://{authority}"
		scheme = origin.scheme if has_scheme else request_scheme
		if request_authority is not None and request_authority == _normalize_authority(authority, scheme):
			matches.append(f"{scheme}://{authority}")

	# Default ports normalize away, so http://host:80 also matches an HTTPS request on :443.
	if matches:
		return next((match for match in matches if match.startswith(f"{request_scheme}://")), matches[0])
	if canonical_origin:
		return canonical_origin
	if request and request.host.lower() == (frappe.local.site or "").lower():
		return f"{request_scheme}://{request.host}"
	return get_url(allow_header_override=False)


def get_order_link(sales_order, *, from_request: bool = False) -> str | None:
	key = sales_order.get("custom_order_access_key")
	if not key:
		return None
	languages = StorefrontLanguages.load()
	language = languages.find(frappe.local.lang) or languages.default
	query = urlencode({"order_id": sales_order.name, "key": key})
	path = f"/{language.code.lower()}/account/orders/detail?{query}"
	if from_request:
		return get_url(path)
	return urljoin(get_order_email_origin(sales_order.get(shop.STAMP_FIELD)), path)  # //// Neoffice


def get_order_access(order_name: str | int, key: str | None = None) -> str | None:
	order = frappe.db.get_value("Sales Order", order_name, ORDER_ACCESS_FIELDS, as_dict=True)
	if not order:
		return None
	if is_shoppers_order(order):
		return OWNER_ACCESS
	if is_customers_order(order):  # //// Neoffice — see CUSTOMER_ACCESS
		return CUSTOMER_ACCESS
	return get_key_access(order, key)


# //// Neoffice — a gift card's code is money: who typed the order at the desk owns it, and is not its buyer.
def is_read_by_buyer(order_name: str | int, access: str | None) -> bool:
	from commera.core import get_cached_portal_customer

	if access != OWNER_ACCESS:
		return access in (FULL_ACCESS, CUSTOMER_ACCESS)
	user = frappe.session.user
	if frappe.db.get_value("User", user, "user_type") != "System User":
		return True
	return frappe.db.get_value("Sales Order", order_name, "customer") == get_cached_portal_customer(user)


def is_shoppers_order(order) -> bool:
	user = frappe.session.user
	if user == "Guest":
		return False
	if order.owner == user:
		return True
	sales_order = DocType("Sales Order")
	return bool(
		frappe.qb.from_(sales_order)
		.select(sales_order.name)
		.where((sales_order.name == order.name) & get_shopper_order_condition(user))
		.run()
	)


def get_shopper_order_condition(user: str):
	"""Orders the user placed, and guest-cart orders placed with their email: signing in proved they own it."""
	sales_order = DocType("Sales Order")
	if user == "Guest":
		# Match nothing: `owner == "Guest"` would hand a guest every order a guest session owns.
		return sales_order.name.isnull()
	order_line, cart = DocType("Sales Order Item"), DocType("Quotation")
	guest_orders = (
		frappe.qb.from_(order_line)
		.join(cart)
		.on(cart.name == order_line.prevdoc_docname)
		.select(order_line.parent)
		.where((order_line.parenttype == "Sales Order") & (cart.custom_guest_cart_key != ""))
	)
	email = cstr(frappe.db.get_value("User", user, "email")).lower()
	# Checkout lowercases contact_email, but User.email keeps the case the shopper signed up with.
	# //// Neoffice — a placeholder is nobody's order, whoever owns it or whatever email it carries.
	placed_by_the_shopper = (sales_order.owner == user) | (
		(Lower(sales_order.contact_email) == email) & sales_order.name.isin(guest_orders)
	)
	return placed_by_the_shopper & is_not_a_placeholder(sales_order)  # //// Neoffice


def is_customers_order(order) -> bool:  # //// Neoffice — see CUSTOMER_ACCESS
	user = frappe.session.user
	if user == "Guest":
		return False
	sales_order = DocType("Sales Order")
	return bool(
		frappe.qb.from_(sales_order)
		.select(sales_order.name)
		.where((sales_order.name == order.name) & get_customer_order_condition(user))
		.run()
	)


def get_customer_order_condition(user: str):
	"""//// Neoffice — submitted orders of the customers the portal links this account to: what ERPNext's /orders
	listed, an order taken at the office among them. The same rule, so the same rights as before."""
	sales_order = DocType("Sales Order")
	customers = get_portal_customers(user)
	if not customers:
		return sales_order.name.isnull()
	return (
		sales_order.customer.isin(customers)
		& (sales_order.docstatus == 1)
		& is_not_a_placeholder(sales_order)
	)


def get_portal_customers(user: str, doctype: str = "Sales Order") -> list[str]:
	"""//// Neoffice — the customers whose portal names this account, by ERPNext's own rule for `doctype`."""
	if user == "Guest" or frappe.get_cached_value("User", user, "user_type") != "Website User":
		return []
	from erpnext.controllers.website_list_for_contact import get_customers_suppliers

	return get_customers_suppliers(doctype, user)[0] or []


def is_not_a_placeholder(sales_order):  # //// Neoffice — see PLACEHOLDER_PREFIX
	return ~sales_order.name.like(f"{PLACEHOLDER_PREFIX}%")


def get_key_access(order, key: str | None) -> str | None:
	stored_key = order.get("custom_order_access_key")
	if not key or not stored_key:
		return None
	if not hmac.compare_digest(cstr(key).encode(), stored_key.encode()):
		return None
	return FULL_ACCESS if is_within_link_window(order) else LIMITED_ACCESS


def is_within_link_window(order) -> bool:
	link_days = cint(frappe.get_cached_value("Commera Settings", "Commera Settings", "guest_order_link_days"))
	if not link_days:
		return True
	issued_on = order.get("custom_order_access_key_issued_on") or order.get("creation")
	return now_datetime() <= add_days(get_datetime(issued_on), link_days)


def set_default_payment_mode(sales_order, method=None):
	"""//// Neoffice — a new order is cash on delivery until a checkout says otherwise, as upstream's field default
	made it. A column default would also claim every order placed before Commera (customizations.py).
	Only a mode nobody set: an order with nothing to pay is placed with an empty one, and is not paid at the door."""
	if sales_order.get("custom_ecommerce_payment_mode") is None:
		sales_order.custom_ecommerce_payment_mode = "COD"


def email_order_link(order_number: str, email: str) -> str:
	order_number = cstr(order_number).strip()
	email = cstr(email).strip().lower()
	if order_number and email:
		contact_email = frappe.db.get_value("Sales Order", order_number, "contact_email")
		if contact_email and contact_email.strip().lower() == email:
			send_order_link_email(order_number, contact_email)
	return _("If that order number and email match an order, we have emailed you a link to it.")


def send_order_link_email(order_name: str, recipient: str):
	from commera.notifications import send_order_email

	sales_order = frappe.get_doc("Sales Order", order_name)
	# A fresh key restarts the full-detail window and retires any older link that may have been shared.
	reset_order_access_key(sales_order)
	send_order_email("order_link", sales_order, [recipient])
