# //// Neoffice — added file (no upstream equivalent): what a request for a sign-in code brings, whatever the address.
"""Whoever asks for a code hears back. Upstream mails one to an existing shopper only and says the same sentence to all,
so a buyer who had ordered without an account waited for an e-mail nobody had sent.

- An address without account gets a code that opens its account, as at the checkout (shopper_auth.verify_checkout_otp).
- Where the shop opens no account, and for an account no code signs in, an e-mail says what to do instead.

What differs from one address to another is in the e-mail alone: the page, the job and the limit per hour are the same."""

import pickle
from urllib.parse import urljoin

import frappe
from frappe import _
from frappe.website.utils import is_signup_disabled

from commera import shop
from commera.core import OTP_EXPIRY_SECONDS, get_otp_attempts_key, get_otp_key, get_user_by_email
from commera.neo_core import count_otp_send
from commera.order_access import get_order_email_origin
from commera.shop_name import write_sender

REQUEST_PAGE = "/b2b/request"


def opens_accounts() -> bool:
	"""Whether a visitor of this shop gets an account by himself (shopper_auth.create_shopper_user)."""
	return not (shop.is_business_only() or is_signup_disabled())


def read_door() -> dict:
	"""What this shop does with a newcomer, read in the visitor's request: a job knows neither the shop nor the page's
	language prefix."""
	from commera.b2b.visitor_request import can_request_account
	from commera.localization import url

	asks_here = shop.is_business_only() and can_request_account()
	return {"opens": opens_accounts(), "request_page": url(REQUEST_PAGE) if asks_here else None}


def is_answered_by_a_code(
	email: str, purpose: str | None, door: dict | None = None, origin: str | None = None
) -> bool:
	"""True where a code is what to send: to a shopper, and to a new address where accounts open. Anyone else is written
	to here, and told what to do instead. `door` is read_door()'s answer when the visitor's request is over."""
	from commera.shopper_auth import is_shopper_account

	door = door or read_door()
	user = get_user_by_email(email)
	if door["opens"] if not user else (is_enabled(user) and is_shopper_account(user)):
		return True
	await_no_code(email, purpose)
	send_the_way_in(email, user, door, origin or get_order_email_origin())
	return False


def await_no_code(email: str, purpose: str | None) -> None:
	"""In place of commera.core.send_otp where no code leaves: it counts as one, and one nobody can type is awaited. The wrong
	tries, their limit and their end are then those of any address, and tell nobody whether this one has an account."""
	count_otp_send(email)
	awaited = pickle.dumps(frappe.generate_hash(length=64), protocol=pickle.HIGHEST_PROTOCOL)
	cache_key = frappe.cache.make_key(get_otp_key(email, purpose))
	with frappe.cache.pipeline() as transaction:
		transaction.set(cache_key, awaited, ex=OTP_EXPIRY_SECONDS)
		transaction.delete(frappe.cache.make_key(get_otp_attempts_key(email, purpose)))
		transaction.execute()
	frappe.local.cache.pop(cache_key, None)


def is_enabled(user: str) -> bool:
	return bool(frappe.db.get_value("User", user, "enabled"))


def send_the_way_in(email: str, user: str | None, door: dict, origin: str) -> None:
	"""In place of a code that would sign nobody in."""
	from commera.notifications import EMAIL_WRAPPER, get_brand_context

	brand = get_brand_context(origin=origin)
	said = describe_the_way_in(user, door, origin)
	frappe.sendmail(
		recipients=[email],
		sender=write_sender(brand["name"]),
		subject=said["title"],
		template="commera_no_code",
		args={**said, "brand": brand, "language": frappe.local.lang},
		wrapper=EMAIL_WRAPPER,
		add_css=False,
		add_unsubscribe_link=False,
		now=True,
	)


def describe_the_way_in(user: str | None, door: dict, origin: str) -> dict:
	said = {"has_account": bool(user), "button_url": None, "button_label": None}
	if not user:
		said["title"] = _("There is no account for this email address.")
		if door["request_page"]:
			said["text"] = _("This shop is reserved for approved business accounts.")
			said["button_url"] = urljoin(origin, door["request_page"])
			said["button_label"] = _("Request a business account")
		else:
			said["text"] = _("New accounts cannot be created on this site. Please contact the shop.")
	elif not is_enabled(user):
		said["title"] = _("This account is disabled.")
		said["text"] = _("Please contact the shop to use it again.")
	else:
		said["title"] = _("Please log in with your password.")
		said["text"] = _("Staff accounts sign in on the login page.")
		said["button_url"] = urljoin(origin, "/login")
		said["button_label"] = _("Log in")
	return said


def open_new_account(email: str, purpose: str | None) -> None:
	"""The right code of the sign-in was typed: a new address gets its account, which the door then signs in."""
	from commera.shopper_auth import LOGIN

	if purpose == LOGIN and not get_user_by_email(email):
		create_account(email)


def create_account(email: str) -> str:
	"""Under the name of the contact its orders wrote: Frappe copies the name of a new user onto the contact it finds for
	them, and one made of the address would replace theirs."""
	from frappe.core.doctype.user.user import get_user_contact

	from commera.shopper_auth import create_shopper_user, get_placeholder_first_name

	contact = get_user_contact(frappe._dict(name=email, email=email))
	first, last = (contact and frappe.db.get_value("Contact", contact, ["first_name", "last_name"])) or (
		None,
		None,
	)
	return create_shopper_user(email, first or get_placeholder_first_name(email), last)
