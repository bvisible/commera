# //// Neoffice — added file (no upstream equivalent)
"""A reminder leads back to a cart, and a closed shop sells nothing: what was left in it is reminded once it is open again.

A reminder kept back is « Not Sent » with a reason, which no other checkout is. After thirty days it expires as any other
(tracker.cleanup_old_abandoned_checkouts): nobody is reminded of a cart that old."""

import frappe
from frappe import _

from commera import closure, shop
from commera.abandoned_checkout import tracker

# Kept in the checkout and in the run as written here, said in the reader's language by `say_why`.
WHY = "The shop of this cart is closed: no reminder leaves until it opens again."
NOT_SENT = "Not Sent"
KEPT_BACK = {"status": "Abandoned", "recovery_email_status": NOT_SENT, "suppression_reason": ("is", "set")}


def say_why() -> str:
	return _("The shop of this cart is closed: no reminder leaves until it opens again.")


def get_stamp(checkout) -> str | None:
	"""The shop a cart was filled in: its quotation says it, and is erased after six hours when nobody ordered
	(jobs.delete_old_draft_quotations); the cart stays."""
	if stamp := shop.get_stamp("Quotation", checkout.get("quotation")):
		return stamp
	return frappe.db.get_value("Commera Cart", checkout.cart, "shop") if checkout.get("cart") else None


def keep_back(checkout) -> bool:
	"""Whether the shop of this cart is closed: its reminder does not leave now, and `start_again` finds it later."""
	if not closure.is_shop_closed(get_stamp(checkout)):
		return False
	if checkout.recovery_email_status == NOT_SENT:
		checkout.db_set("suppression_reason", WHY, update_modified=False)
	return True


def start_again() -> None:
	"""Every five minutes: a reminder kept back whose shop is open again waits its delay anew, as if its shopper had just
	left. The sweep that follows looks first whether they ordered since, or emptied their cart."""
	closed = {}
	fields = ["name", "quotation", "cart"]
	for row in frappe.get_all(tracker.ABANDONED_CHECKOUT_DOCTYPE, filters=KEPT_BACK, fields=fields):
		stamp = get_stamp(row)
		if stamp not in closed:
			closed[stamp] = closure.is_shop_closed(stamp)
		if closed[stamp]:
			continue
		checkout = frappe.get_doc(tracker.ABANDONED_CHECKOUT_DOCTYPE, row.name, for_update=True)
		# Read again under the lock of the row: the merchant may have written by hand since.
		if not checkout.suppression_reason or checkout.recovery_email_status != NOT_SENT:
			continue
		tracker.reset_abandoned_wait_if_needed(checkout)
		checkout.flags.ignore_links = True
		checkout.save(ignore_permissions=True)
