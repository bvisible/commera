import frappe  # //// Neoffice
from bwh_payments_core.engine.payment_request import refund_on_payment_entry
from frappe import _  # //// Neoffice

from commera.plugin_events import on_payment_entry_submit


# //// Neoffice — the provider is asked before the entry is submitted: its refusal leaves the entry a draft, where
# //// upstream asked after the books were written and its call committed them.
def before_submit(doc, method=None):
	refund_on_payment_entry(doc)
	failed = {"payment_entry": doc.name, "status": "Failed"}
	if doc.payment_type == "Pay" and frappe.db.exists("Gateway Refund", failed):
		# Nothing else is written yet: the refusal is kept, or its amount stays held.
		frappe.db.commit()  # nosemgrep: frappe-manual-commit
		frappe.throw(_("The payment provider refused the refund: nothing was booked."))


def on_submit(doc, method=None):
	on_payment_entry_submit(doc)  # //// Neoffice — the refund moved to before_submit
