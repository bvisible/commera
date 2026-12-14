# //// Neoffice — added file (no upstream equivalent)
"""What a visitor types in the shop's search comes back as text, never as markup."""

import frappe
from frappe.tests import IntegrationTestCase
from frappe.website.serve import get_response_content
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from commera.localization.routing import localize_request

PROBE = '"><neo-probe>'


class IntegrationTestSearchEcho(IntegrationTestCase):
	def products_page(self, query):
		for name in ("form_dict", "request", "lang"):
			self.addCleanup(setattr, frappe.local, name, getattr(frappe.local, name, None))
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.local.request = Request(
			EnvironBuilder(path="/products", query_string={"search": query}).get_environ()
		)
		frappe.local.request_cache.clear()
		frappe.set_user("Guest")
		localize_request()
		frappe.local.form_dict = frappe._dict(search=query)
		return get_response_content(frappe.local.request.path)

	def test_the_searched_words_stay_in_the_field(self):
		html = self.products_page("zz linen shirt")

		self.assertIn('name="search" value="zz linen shirt"', html)

	def test_markup_in_the_search_is_printed_as_text(self):
		html = self.products_page(PROBE)

		self.assertIn('name="search" value="&#34;&gt;&lt;neo-probe&gt;"', html)
		self.assertNotIn(PROBE, html)
