# //// Neoffice — added file (no upstream equivalent): the footer preview page and the shop's footer, kept when the footer editor went.
"""The shop's footer preview page (colours, unsafe values, theme) and the footer menu column it shows."""

import frappe
from frappe.tests import IntegrationTestCase

from commera.api.admin import menus
from commera.api.admin.theme import activate_theme
from commera.commera.doctype.commera_menu.commera_menu import FOOTER, create_entry
from commera.shop_themes.doctype.shop_theme.shop_theme import get_theme_context, resolve_active_theme
from commera.storefront.frame import get_storefront_footer
from commera.tests import pick_test_menu
from commera.www.footer_editor_preview import COLOR_PATTERN, get_context


class TestFooterPreviewPage(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		# //// Neoffice — upstream took Shop Default Theme out with the tests of its footer: the theme left draws its own.
		activate_theme("Commera Standard")

	def test_the_storefront_footer_shows_a_renamed_column(self):
		menu = pick_test_menu(self, FOOTER)
		column = create_entry(menu, "Help").name
		self.assertEqual([column.title for column in get_storefront_footer()], ["Help"])

		menus.update_node(column, display_name="Support")

		self.assertEqual([column.title for column in get_storefront_footer()], ["Support"])

	def test_color_pattern_accepts_valid_hex(self):
		self.assertTrue(COLOR_PATTERN.match("#fff"))
		self.assertTrue(COLOR_PATTERN.match("#ffffff"))

	def test_color_pattern_rejects_injection_and_non_hex(self):
		for value in ("#fff};x:expression(1)", "#fff\nx:expression(1)", "red", "#gggggg"):
			self.assertFalse(COLOR_PATTERN.match(value), repr(value))

	def test_get_context_rejects_unsafe_url_and_escapes_text(self):
		original_form_dict = frappe.local.form_dict
		frappe.local.form_dict = frappe._dict(
			footer_logo="javascript:alert(1)",
			copyright_text="<script>alert(2)</script>",
			footer_bg_color="#fff};x:expression(1)",
		)
		try:
			context = frappe._dict()
			get_context(context)
			html = context.rendered_html
		finally:
			frappe.local.form_dict = original_form_dict

		self.assertNotIn("javascript:alert", html.lower())
		self.assertNotIn("expression(1)", html)
		self.assertNotIn("<script>alert(2)", html)

	def render_preview(self, **overrides):
		original_form_dict = frappe.local.form_dict
		frappe.local.form_dict = frappe._dict(lang="en", **overrides)
		try:
			context = frappe._dict()
			get_context(context)
			return context.rendered_html
		finally:
			frappe.local.form_dict = original_form_dict

	def test_preview_hides_every_chrome_but_the_footer(self):
		html = self.render_preview()

		self.assertIn("<footer", html)
		self.assertNotIn("<header", html)
		self.assertNotIn("<nav", html)
		self.assertNotIn("breadcrumb", html)

	def test_preview_markup_is_balanced(self):
		"""The wrapper opens in one block and closes in another, so blanking the wrong one unscopes the footer."""
		html = self.render_preview()

		self.assertEqual(html.count("<div"), html.count("</div>"))
