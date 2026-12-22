# //// Neoffice — added file (no upstream equivalent): a visitor asks for a business account.
import frappe
from frappe import _

from commera.b2b import visitor_request
from commera.sdk.format import url
from commera.seo import apply_title_template, default_seo

no_cache = True


def get_context(context):
	# No form where nothing files the request: a page that could not answer is not offered.
	if not visitor_request.can_request_account():
		raise frappe.PageDoesNotExistError
	# A signed-in customer applies from their account, with the form that knows who they are.
	if frappe.session.user != "Guest":
		frappe.flags.redirect_location = url("/b2b/apply")
		raise frappe.Redirect(302)
	context.countries = frappe.get_all("Country", pluck="name", order_by="name")
	context.seo = {**default_seo(), "title": apply_title_template(_("Request a business account")), "noindex": True}
	return context
