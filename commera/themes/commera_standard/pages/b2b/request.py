# //// Neoffice — added file (no upstream equivalent): a visitor asks for a business account.
import frappe
from frappe import _

from commera.b2b import visitor_request
from commera.discovery.seo import apply_title_template, default_seo
from commera.sdk.format import url
from commera.sdk.shop import get_country_options

no_cache = True


def get_context(context):
	# No form where nothing files the request: a page that could not answer is not offered.
	if not visitor_request.can_request_account():
		raise frappe.PageDoesNotExistError
	# A signed-in customer applies from their account, with the form that knows who they are.
	if frappe.session.user != "Guest":
		frappe.flags.redirect_location = url("/b2b/apply")
		raise frappe.Redirect(302)
	# Named in the visitor's language, stored by the name the country has here.
	context.countries = get_country_options(frappe.get_all("Country", fields=["name"]))
	context.seo = {
		**default_seo(),
		"title": apply_title_template(_("Request a pro account")),
		"noindex": True,
	}
	return context
