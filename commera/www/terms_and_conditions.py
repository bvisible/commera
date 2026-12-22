# //// Neoffice — added file (no upstream equivalent)
"""The shop's terms of sale as a page: the record the checkout makes a buyer accept, read at every visit, so the
page never says something else than what the buyer accepts."""

import frappe
from frappe.utils.html_utils import sanitize_html

from commera.commera_b2b.terms import get_checkout_terms
from commera.localization import url

no_cache = True


def get_context(context):
	name = get_checkout_terms()
	record = name and frappe.db.get_value("Terms and Conditions", name, ["title", "terms"], as_dict=True)
	if not record or not record.terms:
		# Nothing to show: the page does not exist for this shop, as before it had one.
		raise frappe.DoesNotExistError
	context.title = record.title or name
	context.terms_html = sanitize_html(record.terms, always_sanitize=True)
	context.home_url = url("/")
	context.show_breadcrumb = False
