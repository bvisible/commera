# //// Neoffice — added file (no upstream equivalent). A customer's access to the partner API.
"""A customer's access to the partner API: given by the merchant, one a customer, opened by a key of its own (not a Frappe key).
The secret is shown once and kept as a SHA-256 hash; every refusal of a key is the same 401."""

import hashlib
import hmac
import re
import secrets
from contextlib import contextmanager

import frappe
from frappe import _
from frappe.utils import add_to_date, cint, get_datetime, now_datetime

from commera import shop as shops
from commera.b2b.neo_settings import is_reseller  # //// Neoffice — who may reach the API page of the account
from commera.commera_b2b.doctype.commera_partner_access.commera_partner_access import (
	ACTIVE,
	MAX_CALLS_PER_DAY,
	MAX_CALLS_PER_MINUTE,
	REFUSED,
	REQUESTED,
	SUSPENDED,
)
from commera.commera_b2b.partner_api import SETTING, counter, quantity

DOCTYPE = "Commera Partner Access"
KEY_PREFIX = "cmk_"
KEY_PATTERN = re.compile(r"^cmk_([0-9a-f]{12})\.([A-Za-z0-9_-]{20,64})$")
MAX_USE_CASE = 500
MAX_VOLUME = 100
REQUESTS_PER_DAY = 3
KEYS_PER_HOUR = 10
MISSES = (30, 600)  # wrong keys one connection may send, in how many seconds
LAST_USED_RECORDED_MINUTES = 60
SWITCHES = (
	"scope_catalogue",
	"scope_prices",
	"scope_stock",
	"stock_as_quantity",
	"scope_orders",
	"scope_send_orders",
	"auto_confirm_orders",
)
# What the API says: English, whatever the site speaks, and stable: a program reads the code, a person the sentence.
API_TEXT = {
	"invalid_key": "The API key is missing, wrong or no longer valid.",
	"too_many_attempts": "Too many wrong keys from this connection. Try again later.",
	"rate_limited": "Too many calls this minute for this access.",
	"daily_quota": "The calls of the day for this access are spent.",
}
FIELDS = [
	"name",
	"customer",
	"status",
	"secret_hash",
	"shop",
	"scope_catalogue",
	"scope_prices",
	"scope_stock",
	"stock_as_quantity",
	"scope_orders",
	"scope_send_orders",
	"auto_confirm_orders",
	"calls_per_minute",
	"calls_per_day",
	"requested_by",
	"key_id",
	"key_user",
	"last_used_on",
]


class ApiError(Exception):
	"""An answer that is not a success: a status, a stable code a program can read, a sentence a person can."""

	def __init__(self, status, code, message, headers=None, details=None):
		super().__init__(message)
		self.status, self.code, self.message = status, code, message
		self.headers, self.details = headers or {}, details


def digest(secret: str) -> str:
	return hashlib.sha256(secret.encode()).hexdigest()


def enabled() -> bool:
	"""The merchant's box on the settings: off until he ticks it, and then the address answers."""
	return bool(cint(frappe.get_cached_doc("Commera Settings").get(SETTING)))


def get(customer, lock=False):
	if not customer or not frappe.db.exists(DOCTYPE, customer):
		return None
	return frappe.get_doc(DOCTYPE, customer, for_update=True) if lock else frappe.get_doc(DOCTYPE, customer)


def require_enabled() -> None:
	if not enabled():
		frappe.throw(_("The partner API is not open on this shop."))


def reaches(customer) -> bool:
	"""Whether this customer record may use the API pages of its account: a pro account (it may ask for an access) or a
	customer the shop gave an access to (it keeps the page whatever its account became). An ordinary account may not."""
	return bool(customer) and (is_reseller(customer) or bool(get(customer.name)))


def page_is_open_to(customer) -> bool:
	"""The API page of the account is drawn only where the shop opened the API, for a customer who reaches it."""
	return enabled() and reaches(customer)


def describe(customer) -> dict | None:
	"""The access as its owner and the merchant read it, or None when there is none. No secret, no hash."""
	doc = get(customer)
	if not doc:
		return None
	return {
		"customer": doc.customer,
		"status": doc.status,
		"shop": doc.shop or "",
		"use_case": doc.use_case or "",
		"expected_volume": doc.expected_volume or "",
		"requested_on": str(doc.requested_on or ""),
		**{field: bool(doc.get(field)) for field in SWITCHES},
		"calls_per_minute": doc.calls_per_minute,
		"calls_per_day": doc.calls_per_day,
		"stock_warehouses": quantity.warehouses_of(doc.name) or [],
		"stock_warehouses_barred": quantity.barred_of(doc.name),
		"decision_note": doc.decision_note or "",
		"decided_on": str(doc.decided_on or ""),
		"key_id": f"{KEY_PREFIX}{doc.key_id}" if doc.key_id else "",
		"key_created_on": str(doc.key_created_on or ""),
		"last_used_on": str(doc.last_used_on or ""),
	}


# ---------------------------------------------------------------------------------------------
# What the customer does


def request(customer: str, user: str, use_case, expected_volume, wants_to_send_orders=False) -> None:
	"""A customer asks for an access. Raises, in words, what is wrong with the request."""
	use_case = " ".join(str(use_case or "").split())
	volume = " ".join(str(expected_volume or "").split())
	if not use_case:
		frappe.throw(_("Say what you want to do with the API."))
	if len(use_case) > MAX_USE_CASE:
		frappe.throw(_("Say it in {0} characters at most.").format(MAX_USE_CASE))
	if any(char in use_case + volume for char in "<>"):
		# //// Neoffice — the signs are named in words: written as they are, the message loses them as markup.
		frappe.throw(_("Write it without the less-than and greater-than signs."))
	if len(volume) > MAX_VOLUME:
		frappe.throw(_("The expected volume is {0} characters at most.").format(MAX_VOLUME))
	if cint(wants_to_send_orders):
		# //// Neoffice — the shop reads it where it reads the use case (the dashboard shows that field), in the buyer's words.
		use_case = f"{use_case}\n{_('I also want to send orders.')}"
	frappe.db.get_value("Customer", customer, "name", for_update=True)
	doc = get(customer, lock=True)
	if doc and doc.status in (REQUESTED, ACTIVE, SUSPENDED):
		frappe.throw(_("You already have an access, or a request that waits for an answer."))
	if counter.hit("request", customer, 86400)[0] > REQUESTS_PER_DAY:
		frappe.throw(_("Too many requests today. Try again tomorrow."))
	if not doc:
		doc = frappe.new_doc(DOCTYPE)
		doc.customer = customer
	doc.status = REQUESTED
	doc.requested_by = user
	doc.use_case = use_case
	doc.expected_volume = volume
	doc.requested_on = now_datetime()
	doc.decision_note = ""
	doc.decided_by = doc.decided_on = None
	doc.flags.ignore_permissions = True
	doc.save()


def new_key(customer: str, user: str) -> str:
	"""A new key for an access that is Active: the whole key, which nobody will read again. `user` made it."""
	frappe.db.get_value("Customer", customer, "name", for_update=True)
	doc = get(customer, lock=True)
	if not doc or doc.status != ACTIVE:
		frappe.throw(_("There is no active access to make a key for."))
	if counter.hit("key", customer, 3600)[0] > KEYS_PER_HOUR:
		frappe.throw(_("Too many keys made this hour. Try again later."))
	key_id, secret = secrets.token_hex(6), secrets.token_urlsafe(30)
	doc.key_id, doc.secret_hash, doc.key_created_on = key_id, digest(secret), now_datetime()
	doc.key_user = user
	doc.last_used_on = None
	doc.flags.ignore_permissions = True
	doc.save()
	return f"{KEY_PREFIX}{key_id}.{secret}"


def revoke_key(customer: str) -> None:
	"""The key stops working at once; the access, the portal and the orders of the customer are untouched."""
	doc = get(customer, lock=True)
	if doc and doc.key_id:
		doc.key_id = doc.secret_hash = doc.key_user = None
		doc.key_created_on = doc.last_used_on = None
		doc.flags.ignore_permissions = True
		doc.save()


# ---------------------------------------------------------------------------------------------
# What the merchant does. The methods that call these check his right first (api/admin/partner_api.py).


def _apply(doc, choices: dict) -> None:
	"""Put the merchant's choices on the access: only the ones he named, each checked."""
	if choices.get("shop") is not None:
		doc.shop = str(choices["shop"]).strip()
	for field in SWITCHES:
		if choices.get(field) is not None:
			doc.set(field, 1 if cint(choices[field]) else 0)
	if doc.auto_confirm_orders and not doc.scope_send_orders:
		# Confirming at once is a way of sending: taking the send scope back takes it back too.
		if cint(choices.get("auto_confirm_orders")):
			frappe.throw(_("Orders can be confirmed at once only for an access that may send orders."))
		doc.auto_confirm_orders = 0
	for field, label, top in (
		("calls_per_minute", _("Calls per minute"), MAX_CALLS_PER_MINUTE),
		("calls_per_day", _("Calls per day"), MAX_CALLS_PER_DAY),
	):
		if choices.get(field) is not None:
			if not 1 <= cint(choices[field]) <= top:
				frappe.throw(_("{0}: between 1 and {1}.").format(label, top))
			doc.set(field, cint(choices[field]))
	if choices.get("stock_warehouses") is not None:
		names = list(dict.fromkeys(str(name) for name in choices["stock_warehouses"] if name))
		for name in names:
			if not frappe.db.exists("Warehouse", name):
				frappe.throw(_("There is no warehouse named {0}.").format(name))
		if refused := sorted(set(names) - set(quantity.get_warehouses_to_tell(names))):
			frappe.throw(
				_(
					"{0}: choose a warehouse of the company that sells, not one for transit, work in progress or rejects."
				).format(", ".join(refused))
			)
		# The screen shows only those still allowed: sent back as shown, the barred ones stay, or no choice would be left
		# and the shop's own stock would be told.
		if (
			doc.is_new()
			or set(names) != set(quantity.warehouses_of(doc.name) or [])
			or not quantity.barred_of(doc.name)
		):
			doc.set("stock_warehouses", [{"warehouse": name} for name in names])


def _decide(doc, status: str, note: str = "") -> None:
	doc.status = status
	doc.decided_by, doc.decided_on = frappe.session.user, now_datetime()
	doc.decision_note = (note or "").strip()[:500]
	doc.flags.ignore_permissions = True
	doc.save()


def give(customer: str, note: str = "", **choices) -> None:
	"""Give the access: a new one, the answer to a request, or back after a refusal or a suspension."""
	frappe.db.get_value("Customer", customer, "name", for_update=True)
	doc = get(customer, lock=True)
	if not doc:
		doc = frappe.new_doc(DOCTYPE)
		doc.customer = customer
	was = None if doc.is_new() else doc.status
	_apply(doc, choices)
	_decide(doc, ACTIVE, note)
	if was in (REQUESTED, REFUSED):
		tell_the_buyer(doc, "given")


def change(customer: str, **choices) -> None:
	"""Change what an access may do. The key stays; the next call is read with the new choices."""
	doc = get(customer, lock=True)
	if not doc:
		frappe.throw(_("This customer has no access."))
	_apply(doc, choices)
	doc.flags.ignore_permissions = True
	doc.save()


def refuse(customer: str, note: str = "") -> None:
	doc = get(customer, lock=True)
	if not doc or doc.status not in (REQUESTED, REFUSED):
		frappe.throw(_("There is no request to refuse."))
	_decide(doc, REFUSED, note)
	revoke_key(customer)
	tell_the_buyer(doc, "refused")


def suspend(customer: str, note: str = "") -> None:
	"""The key stops working at once; the portal, the invoices and the orders of the customer are untouched."""
	doc = get(customer, lock=True)
	if not doc or doc.status != ACTIVE:
		frappe.throw(_("Only an active access can be suspended."))
	_decide(doc, SUSPENDED, note)
	tell_the_buyer(doc, "suspended")


def resume(customer: str) -> None:
	doc = get(customer, lock=True)
	if not doc or doc.status != SUSPENDED:
		frappe.throw(_("Only a suspended access can be resumed."))
	_decide(doc, ACTIVE, "")
	tell_the_buyer(doc, "resumed")


@contextmanager
def in_language(language):
	"""The words of a message are the reader's, not the merchant's who made the decision."""
	before = frappe.local.lang
	frappe.local.lang = language or before
	try:
		yield
	finally:
		frappe.local.lang = before


def tell_the_buyer(doc, event: str) -> None:
	"""The buyer who asked reads the shop's answer by e-mail, as the page of their account promises. Never a key, never
	a failure for the merchant: an answer that cannot be mailed is still the answer."""
	recipient = (doc.requested_by or doc.key_user or "").strip()
	if "@" not in recipient:
		return
	from commera.emails.notifications import send_in_shop_frame

	try:
		language = frappe.db.get_value("User", recipient, "language")
		with in_language(language):
			subject, lines = {
				"given": (
					_("Your API access is open"),
					[
						_("The shop opened your API access."),
						_("Open API access in your account to create your key."),
					],
				),
				"refused": (
					_("Your API access request was not accepted"),
					[_("The shop did not accept your API access request.")],
				),
				"suspended": (
					_("Your API access is suspended"),
					[
						_("The shop suspended your API access. The calls of your key are refused."),
						_("Get in touch with the shop to restore it."),
					],
				),
				"resumed": (
					_("Your API access is back"),
					[_("The shop resumed your API access. Your key works again.")],
				),
			}[event]
			if doc.decision_note and event != "resumed":
				lines.append(frappe.utils.escape_html(doc.decision_note))
			link = frappe.utils.get_url("/account/api-access")
			message = "".join(f"<p>{line}</p>" for line in lines) + f'<p><a href="{link}">{link}</a></p>'
			send_in_shop_frame(recipient, subject, message)
	except Exception:
		frappe.log_error("Partner API: the answer could not be mailed", frappe.get_traceback())
		frappe.clear_messages()


# ---------------------------------------------------------------------------------------------
# What a call must show


def authenticate(header, peer=None):
	"""The access a key opens, as a dict, or a 401 (the same for unknown and wrong; only the real secret learns why).
	A connection that sends many wrong keys is slowed (429)."""
	match = KEY_PATTERN.match((header or "").strip())
	row = None
	if match:
		row = frappe.db.get_value(DOCTYPE, {"key_id": match.group(1)}, FIELDS, as_dict=True)
	# a hash is compared even when no row was found, so that the time taken does not tell the two cases apart
	expected = (row and row.secret_hash) or "0" * 64
	same = hmac.compare_digest(digest(match.group(2) if match else ""), expected)
	if not (row and same):
		if peer and counter.hit("miss", peer, MISSES[1])[0] > MISSES[0]:
			raise ApiError(
				429, "too_many_attempts", API_TEXT["too_many_attempts"], {"Retry-After": str(MISSES[1])}
			)
		raise ApiError(401, "invalid_key", API_TEXT["invalid_key"])
	if row.status != ACTIVE:
		raise ApiError(
			401, "access_suspended" if row.status == SUSPENDED else "access_closed", API_TEXT["invalid_key"]
		)
	if frappe.db.get_value("Customer", row.customer, "disabled"):
		raise ApiError(401, "access_closed", API_TEXT["invalid_key"])
	if row.shop and shops.has_profiles() and not frappe.db.exists("Website Profile", row.shop):
		# Its shop is gone: read without it, the catalogue would be the whole store's, at the public price.
		raise ApiError(401, "access_closed", API_TEXT["invalid_key"])
	row.stock_warehouses = quantity.warehouses_of(row.name)
	return row


def check_quota(row) -> None:
	"""The calls of this minute and of these 24 hours against the access's allowance: a 429 with a Retry-After."""
	count, left = counter.hit("minute", row.name, 60)
	if count > (row.calls_per_minute or 60):
		raise ApiError(429, "rate_limited", API_TEXT["rate_limited"], {"Retry-After": str(left)})
	count, left = counter.hit("day", row.name, 86400)
	if count > (row.calls_per_day or MAX_CALLS_PER_DAY):
		raise ApiError(429, "daily_quota", API_TEXT["daily_quota"], {"Retry-After": str(left)})


def record_use(row) -> None:
	"""Write when the key was last used, to the hour: a write for every call would be a lock for every call."""
	last = row.get("last_used_on")
	if last and get_datetime(last) > add_to_date(now_datetime(), minutes=-LAST_USED_RECORDED_MINUTES):
		return
	frappe.db.set_value(DOCTYPE, row.name, "last_used_on", now_datetime(), update_modified=False)
	frappe.db.commit()
