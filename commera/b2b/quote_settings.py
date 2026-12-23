# //// Neoffice — added file (no upstream equivalent)
"""What the merchant chose for quotes (Settings, Checkout): who may ask, the answer announced, how long a quote holds."""

import frappe
from frappe import _lt
from frappe.utils import add_days, cint, nowdate

REQUESTS_FIELD = "custom_quote_requests"
ANSWER_FIELD = "custom_quote_answer"
VALIDITY_FIELD = "custom_quote_validity_days"

EVERYONE, WHOLESALE, NOBODY = "Everyone", "Wholesale Customers", "Nobody"
REQUESTERS = (EVERYONE, WHOLESALE, NOBODY)

# The answer the merchant announces -> the sentence the buyer reads. The last one announces nothing.
ONE_DAY = "One Working Day"
ANSWERS = {
	ONE_DAY: _lt("We reply within one working day."),
	"Two Working Days": _lt("We reply within two working days."),
	"One Week": _lt("We reply within a week."),
	"Not Announced": "",
}

DEFAULT_VALIDITY_DAYS = 30
MAX_VALIDITY_DAYS = 365


def read(fieldname: str):
	return frappe.get_cached_doc("Commera Settings").get(fieldname)


def get_requesters() -> str:
	"""Who may ask for a quote; a shop that never chose lets everybody ask."""
	chosen = read(REQUESTS_FIELD)
	return chosen if chosen in REQUESTERS else EVERYONE


def takes_requests() -> bool:
	"""Somebody may ask for a quote: everybody, or the wholesale customers of a shop that has them."""
	requesters = get_requesters()
	return requesters == EVERYONE or (
		requesters == WHOLESALE and bool(cint(frappe.get_cached_doc("Commera Settings").get("b2b_enabled")))
	)


def has_quotes() -> bool:
	return bool(frappe.db.exists("Quotation", {"commera_is_b2b_quote": 1}))


def shows_quotes() -> bool:
	"""Whether the merchant's menu has its « Quotes » row. Requests received before the merchant closed them are
	still answered there."""
	return takes_requests() or has_quotes()


def get_announced_answer() -> str:
	"""« We reply within one working day. », or nothing when the merchant announces no delay."""
	return str(ANSWERS.get(read(ANSWER_FIELD) or ONE_DAY, ""))


def get_validity_days() -> int:
	return min(max(cint(read(VALIDITY_FIELD)), 0), MAX_VALIDITY_DAYS) or DEFAULT_VALIDITY_DAYS


def get_new_valid_till():
	return add_days(nowdate(), get_validity_days())
