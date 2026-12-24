# //// Neoffice — added file (no upstream equivalent)
"""The shop's account pages wear the same shell as the portal's (17.12.2026).

One menu column, one title at the top of the content column, the width of the site (the same variables the site header
reads), and the actions of an order on one row. The portal's side is webshop's `webshop_account.scss`; the screen test
`scenarios/account-one-shell.mjs` of neoffice-devops measures both on a real page, these tests keep the template honest
on their own (no site needed)."""

import re
from pathlib import Path
from unittest import TestCase

from commera.shop_themes.template_overlay import find_drawn

THEME = Path(__file__).resolve().parents[1] / "themes" / "commera_standard"
SHELL = Path(find_drawn(THEME / "components" / "account_shell.html")).read_text()
ORDERS = THEME / "pages" / "account" / "orders"


class TestAccountOneShell(TestCase):
	def test_the_shell_takes_the_gutter_of_the_site_not_a_width_of_its_own(self):
		# section-x is the gutter every page of the shop uses: the site's --container-width and --container-padding,
		# narrowed under 768px and 576px like the header's (a gutter of 64px on a phone left the account 262px wide)
		section = re.search(r"<section[^>]*>", SHELL).group(0)
		self.assertRegex(section, r'class="[^"]*\bsection-x\b')
		self.assertNotRegex(
			section, r"max-w|max-width|padding-inline"
		)  # no width of its own, in a class or inline

	def test_the_button_for_a_guest_order_may_wrap_on_a_phone(self):
		# its label is longer than a phone's column and a button never wraps: this one must, or it leaves the column
		source = (ORDERS / "index.html").read_text()
		button = re.search(r"<a [^>]*track-order[^>]*>", source).group(0)
		self.assertIn("white-space: normal", button)
		self.assertIn("max-w-full", button)

	def test_the_title_is_the_first_thing_of_the_content_column_beside_the_menu(self):
		column = SHELL.index('<div class="min-w-0 flex-1" data-account-main>')
		title = SHELL.index("page-title", column)
		self.assertLess(column, title)
		self.assertLess(title, SHELL.index("caller()", title))
		# and not above the menu: the nav comes first in the markup, the column second
		self.assertLess(SHELL.index("<nav"), column)

	def test_every_page_gives_the_shell_its_title_and_none_prints_a_second_one(self):
		for page in map(Path, map(find_drawn, (THEME / "pages").rglob("*.html"))):
			source = page.read_text()
			for call in re.finditer(r"call account_shell\((.*?)\) ?%\}", source):
				args = call.group(1)
				if "orders" in page.parts[-2:] and page.name == "detail.html":
					continue  # the order's own header carries its title, with its status
				# //// Neoffice — the quotes pages (a wholesale feature of this fork) print their own title, the quote's, beside its status.
				if "quotes" in page.parts[-2:]:
					continue
				# //// Neoffice — the page that makes a catalogue prints its own title, the step's: it changes without leaving the page.
				if page.name == "catalogue_new.html":
					self.assertIn('<h1 class="page-title', source, "the step gives its title")
					continue
				self.assertRegex(args, r'_\("', f"{page.name} gives its title")
				body = source[call.end() :]
				self.assertNotIn(
					'<h1 class="page-title', body.split("endcall")[0], f"{page.name} prints no second title"
				)

	def test_the_actions_of_an_order_sit_on_one_row(self):
		page = Path(find_drawn(ORDERS / "detail.html")).read_text()
		self.assertIn('{% include "components/neo/order_actions.html" %}', page)
		detail = (THEME / "components" / "neo" / "order_actions.html").read_text()
		row = re.search(r"<div class=\"[^\"]*\" data-order-actions>", detail)
		self.assertIsNotNone(row, "the actions have their row")
		self.assertIn("flex-nowrap", row.group(0))
		# the row ends at the first closing tag that sits at its own indentation
		actions = detail[row.end() :].split("\n</div>\n")[0]
		controls = re.findall(r'<(?:button|a) [^>]*class="[^"]*button-(?:primary|secondary)[^"]*"', actions)
		# //// Neoffice — the PDFs left the row for the card under the total.
		self.assertGreaterEqual(len(controls), 3, "cancel, buy again, pay: every one is counted")
		for control in controls:
			self.assertIn("whitespace-nowrap", control)
			self.assertIn("shrink-0", control)

	def test_the_order_list_cards_are_marked_for_the_screen_test(self):
		self.assertIn("data-account-card", (ORDERS / "index.html").read_text())
