# //// Neoffice — added file (no upstream equivalent)
import frappe
from frappe import _
from frappe.utils.data import cstr

from commera.guest import is_guest
from commera.localization import url

no_cache = True


def get_context(context):
	"""Hands the code of a newsletter mail to a POST: a browser's form submits itself, so a link previewer
	never confirms. The POST comes back here with `state` set."""
	context.state = cstr(frappe.form_dict.get("state"))
	context.code = cstr(frappe.form_dict.get("code"))
	context.signed_in = not is_guest()
	context.home_url = url("/")
	context.title = _("Newsletter")
	context.show_breadcrumb = False
