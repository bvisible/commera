# //// Neoffice — added file (no upstream equivalent). Which customers make catalogues of the shop's products.
"""Those of a group the merchant ticked, plus the ones he gave it to alone, minus the ones he cut. Read at each call and at
each opening of a link or a feed: a cut stops them all at once."""

import frappe
from frappe.utils import cint, now_datetime

from commera import shop
from commera.b2b.neo_settings import get_buyer_customer
from commera.b2b.settings import is_b2b_enabled
from commera.commera_b2b.reseller_catalogues import (
	CATALOGUE,
	CLOSED_SETTING,
	EXCEPTION,
	FEED,
	GROUP_FIELD,
	PROFILE,
)
from commera.commera_b2b.reseller_catalogues.refusals import Refused

OPEN, CUT, NONE = "open", "cut", "none"
GIVEN_STATUS, CUT_STATUS = "Given", "Cut"


def enabled() -> bool:
	"""Whether the shop lets anybody make catalogues: it sells to businesses, and the merchant did not close them."""
	return is_b2b_enabled() and not cint(frappe.get_cached_doc("Commera Settings").get(CLOSED_SETTING))


def is_group_ticked(group: str | None) -> bool:
	"""Read on the customer's own group, never on the one above it, like its price list and its terms."""
	if not group or not frappe.get_meta("Customer Group").has_field(GROUP_FIELD):
		return False
	return bool(cint(frappe.get_cached_value("Customer Group", group, GROUP_FIELD)))


def get_exception(customer: str):
	"""Found by the customer it is about: a customer renamed keeps it."""
	return frappe.db.get_value(
		EXCEPTION, {"customer": customer}, ["name", "status", "decided_by", "decided_on"], as_dict=True
	)


def get_state(customer: str | None) -> str:
	"""open: they make catalogues; cut: the merchant took it from them alone; none: nothing gives it to them."""
	if not customer:
		return NONE
	record = frappe.db.get_value(
		"Customer", customer, ["disabled", "customer_group", "commera_b2b_status"], as_dict=True
	)
	if not record or record.disabled or record.commera_b2b_status == "Rejected":
		return NONE
	exception = get_exception(customer)
	if exception:
		return CUT if exception.status == CUT_STATUS else OPEN
	return OPEN if is_group_ticked(record.customer_group) else NONE


def is_open(customer: str | None) -> bool:
	return enabled() and get_state(customer) == OPEN


def shows_page(customer) -> bool:
	"""The page is drawn for who makes catalogues, and for who was cut: it says so. Nobody else learns of it."""
	return bool(customer) and enabled() and get_state(customer.name) != NONE


def require_open() -> str:
	"""The customer of this session, who may make catalogues. Never a name the caller sends."""
	customer = get_buyer_customer()
	if not customer or not is_open(customer.name):
		raise frappe.PermissionError
	return customer.name


def require_shop(name: str | None) -> None:
	"""The shop something was made in must still be there: `in_shop` answers with the main one, and its prices, for a
	name it does not know."""
	if name and not (shop.has_profiles() and frappe.db.exists("Website Profile", name)):
		raise Refused("closed")


# ---------------------------------------------------------------------------------------------
# What the merchant decides


def decide(customer: str, status: str) -> None:
	frappe.db.get_value("Customer", customer, "name", for_update=True)  # two clicks make one exception
	if name := frappe.db.get_value(EXCEPTION, {"customer": customer}, "name", for_update=True):
		doc = frappe.get_doc(EXCEPTION, name)
	else:
		doc = frappe.new_doc(EXCEPTION, customer=customer)
	doc.status, doc.decided_by, doc.decided_on = status, frappe.session.user, now_datetime()
	doc.flags.ignore_permissions = True
	doc.save()


def give(customer: str) -> None:
	decide(customer, GIVEN_STATUS)


def cut(customer: str) -> None:
	"""Their links and their feeds stop with the next reading. Nothing they made is deleted."""
	decide(customer, CUT_STATUS)


def give_back(customer: str) -> None:
	"""The exception goes when their group gives it to them; else it becomes theirs alone."""
	if is_group_ticked(frappe.db.get_value("Customer", customer, "customer_group")):
		if exception := get_exception(customer):
			frappe.delete_doc(EXCEPTION, exception.name, ignore_permissions=True, force=True)
		return
	decide(customer, GIVEN_STATUS)


def forget_customer(doc, method=None) -> None:
	"""on_trash of a Customer: what they made goes with them, and holds nobody back."""
	for doctype in (CATALOGUE, FEED, PROFILE, EXCEPTION):
		if frappe.db.table_exists(doctype):
			for name in frappe.get_all(doctype, filters={"customer": doc.name}, pluck="name"):
				frappe.delete_doc(doctype, name, ignore_permissions=True, force=True)


def keep_one_of_each(doc, method=None, old=None, new=None, merge=False) -> None:
	"""before_rename of a Customer: two records merged keep the brand, the margins and the exception of the one that
	stays. A customer has one of each, so the other's would stop the merge."""
	if not merge or not old or not new:
		return
	for doctype in (PROFILE, EXCEPTION):
		if not frappe.db.table_exists(doctype) or not frappe.db.exists(doctype, {"customer": new}):
			continue
		for name in frappe.get_all(doctype, filters={"customer": old}, pluck="name"):
			frappe.delete_doc(doctype, name, ignore_permissions=True, force=True)
