# //// Neoffice — added file (no upstream equivalent)

# A storefront menu can hold dozens of entries (a shop that sells many trades has one per item group). The header
# measures the row and puts what does not fit under "More", so the logo and the cart never leave the screen.

from pathlib import Path

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils.jinja import get_jenv

from commera.shop_themes.theme_resolver import get_theme_environment
from commera.tests.builder_header_support import without_builder_header
from commera.tests.test_country_switcher import STARTER_THEME


def render_header_with(items):
	environment = get_theme_environment(get_jenv(), [str(STARTER_THEME)])
	section = frappe._dict(settings=frappe._dict(menu="main-menu", show_search=True))
	menu = {"handle": "main-menu", "title": "Main menu", "items": items}
	commera = frappe._dict(shop=frappe._dict(get_menu=lambda name: menu))
	context = {"section": section, "commera": commera, "theme": {}, "shop_name": "Linen House"}
	with without_builder_header():  # the row measured here is the shop's own header
		return environment.get_template("theme://sections/header.html").render(context)


def link(title, url=None):
	return {"title": title, "url": url or f"/c/{title.lower()}", "items": []}


class TestTheHeaderMenuFits(IntegrationTestCase):
	def test_a_long_menu_keeps_every_entry_and_offers_a_more_menu(self):
		titles = [f"Group {number:02d}" for number in range(12)]

		html = render_header_with([link(title) for title in titles])

		self.assertIn("data-menu-more", html)
		for title in titles:
			self.assertEqual(
				html.count(f"<bdi>{title}</bdi>"), 3, title
			)  # in the row, under More, in the drawer

	def test_the_row_can_shrink_so_a_long_menu_never_pushes_the_logo_out(self):
		html = render_header_with([link(f"Group {number}") for number in range(12)])

		self.assertIn("grid-cols-[minmax(0,1fr)_minmax(0,auto)_minmax(0,1fr)]", html)
		self.assertNotIn("grid-cols-[1fr_minmax(0,auto)_1fr]", html)

	def test_an_entry_with_a_submenu_keeps_its_links_under_more(self):
		group = {
			"title": "Snowboards",
			"url": "/c/snowboards",
			"items": [link("Boards", "/c/boards"), link("Bindings", "/c/bindings")],
		}

		html = render_header_with([group] + [link(f"Group {number}") for number in range(5)])

		# in the row's submenu, under More, and in the phone drawer
		self.assertEqual(html.count('href="/c/boards"'), 3)
		self.assertEqual(html.count('href="/c/bindings"'), 3)

	def test_every_entry_is_numbered_for_the_measure(self):
		html = render_header_with([link(f"Group {number}") for number in range(4)])

		for number in range(4):
			self.assertIn(f'x-show="{number} < fit"', html)

	def test_the_compiled_sheet_has_the_classes_the_row_needs(self):
		"""The theme sheet is compiled by hand and committed: a class the template uses and the sheet lacks does nothing
		(the first push of the row left the grid unstyled on the shop)."""
		sheet = (
			Path(__file__).resolve().parents[1]
			/ "public"
			/ "themes"
			/ "commera_standard"
			/ "tailwind.output.css"
		)
		css = sheet.read_text(encoding="utf-8")

		self.assertIn(r".grid-cols-\[minmax\(0\,1fr\)_minmax\(0\,auto\)_minmax\(0\,1fr\)\]", css)
		self.assertIn(r".xl\:invisible", css)
