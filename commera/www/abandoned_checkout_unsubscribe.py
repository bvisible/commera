import frappe
from frappe import _
from frappe.utils.data import cint, cstr

from commera.abandoned_checkout.recovery import is_recovery_unsubscribed, verify_unsubscribe_token
from commera.localization import url

no_cache = True


def get_context(context):
	email = cstr(frappe.form_dict.get("email")).strip().lower()
	token = cstr(frappe.form_dict.get("token")).strip()
	valid = verify_unsubscribe_token(email, token)
	context.email = email
	context.token = token
	context.valid = valid
	# //// Neoffice — upstream believed `done=1` alone: any address was told it is unsubscribed, though nothing was done.
	context.unsubscribed = valid and (
		bool(cint(frappe.form_dict.get("done"))) or is_recovery_unsubscribed(email)
	)
	context.shop_url = url("/")
	context.csrf_token = (
		frappe.sessions.get_csrf_token()
		if frappe.session.user != "Guest"
		else cstr(frappe.session.data.get("csrf_token"))
	)
	# //// Neoffice — the same refusal stops the emails after an order (automation/follow_ups.py); upstream speaks of
	# //// abandoned checkouts alone. The words are here once, for this page and the theme's.
	context.title = _("Unsubscribe from reminders and follow-ups")
	context.what_stops = _(
		"The shop will stop writing to {0} about carts left behind and past orders."
	).format(email)
	context.what_stopped = _(
		"The shop will no longer write to {0} about carts left behind and past orders. You will still get the confirmation and delivery emails of your orders."
	).format(email)
	context.show_breadcrumb = False
