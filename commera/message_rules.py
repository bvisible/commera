# //// Neoffice — added file (no upstream equivalent)
"""Before the shop writes to a person by itself, it asks the other apps; before they do, they ask the shop.
Each app answers for itself, by the hooks below. Upstream knows the shop's own emails and refusals alone."""

import frappe
from frappe.utils import cstr

# (customer, address) -> True when that person refused the messages this app sends by itself.
REFUSES = "neoffice_refuses_messages"
# (customer, address, since) -> True when this app asked that person for a review after this moment.
REVIEW_ASKED = "neoffice_review_asked"


def ask_the_others(hook: str, **about) -> bool:
	"""An app that cannot answer stops the message: writing to someone who refused is the one mistake not to make."""
	return any(
		frappe.get_attr(path)(**about) for path in frappe.get_hooks(hook) if not path.startswith("commera.")
	)


def has_refused(address: str, customer: str | None = None) -> bool:
	return refuses(customer, address) or refused_elsewhere(address, customer)


def refused_elsewhere(address: str, customer: str | None = None) -> bool:
	return ask_the_others(REFUSES, customer=customer, address=address)


def refuses(customer: str | None = None, address: str | None = None) -> bool:
	"""The shop's own answer (`neoffice_refuses_messages`): they refused its reminders, or every email of the company."""
	from commera.abandoned_checkout.recovery import ABANDONED_RECOVERY_EMAIL_GROUP

	theirs = {"email": ["in", addresses_of(customer, address)]}
	reminders = {**theirs, "email_group": ABANDONED_RECOVERY_EMAIL_GROUP, "unsubscribed": 1}
	return bool(
		frappe.db.exists("Email Group Member", reminders)
		or frappe.db.exists("Email Unsubscribe", {**theirs, "global_unsubscribe": 1})
	)


def addresses_of(customer: str | None, address: str | None) -> list[str]:
	"""The address about to be written to, and every other one the customer has: the refusal may have come from there."""
	found = [address]
	if customer:
		link = {"link_doctype": "Customer", "link_name": customer, "parenttype": "Contact"}
		contacts = frappe.get_all("Dynamic Link", filters=link, pluck="parent")
		found.append(frappe.db.get_value("Customer", customer, "email_id"))
		found += frappe.get_all("Contact Email", filters={"parent": ["in", contacts]}, pluck="email_id")
	return list({cstr(one).strip().lower() for one in found})
