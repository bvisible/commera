# //// Neoffice — added file (no upstream equivalent): a page with nothing to show says so, with an icon that exists.
"""An unknown icon name is no error in a template: the page prints jinja's own words (« no such element ») to the customer."""

from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase, UnitTestCase
from frappe.utils.jinja import get_jenv
from jinja2 import nodes

from commera.localization import url
from commera.shop_themes.template_overlay import find_drawn
from commera.shop_themes.theme_resolver import get_theme_environment, load_page_controller
from commera.tests.test_account_menu import render_starter_page
from commera.tests.test_order_access import make_website_user

THEMES = Path(frappe.get_app_path("commera"), "themes")
STARTER = THEMES / "commera_standard"
# Where each macro takes the name of an icon: its place, its keyword, and whether it may be left out.
TAKES_AN_ICON = {"empty_state": (2, "icon_name"), "icon": (0, "name")}


def get_environment():
	return get_theme_environment(get_jenv(), [str(STARTER)])


def get_names(node):
	"""The names an argument can give, or None when it is no plain text (a variable, a translated word)."""
	if isinstance(node, nodes.Const):
		return [node.value]
	if isinstance(node, nodes.CondExpr) and node.expr2:
		branches = get_names(node.expr1), get_names(node.expr2)
		return None if None in branches else branches[0] + branches[1]
	return None


def get_wrong_icons(source, known):
	"""(line, macro, argument) of each call that names no icon of the theme."""
	wrong = []
	for call in get_environment().parse(source).find_all(nodes.Call):
		macro = getattr(call.node, "name", None)
		if macro not in TAKES_AN_ICON:
			continue
		place, keyword = TAKES_AN_ICON[macro]
		given = [pair.value for pair in call.kwargs if pair.key == keyword] or call.args[place : place + 1]
		if not given:
			continue
		names = get_names(given[0])
		# `icon` is also given variables, checked where they are set; a page's empty state is always written out.
		if names is None and macro == "icon":
			continue
		if names is None or not set(names) <= set(known):
			wrong.append((call.lineno, macro, names))
	return wrong


class TestIconsOfTheTheme(UnitTestCase):
	def setUp(self):
		self.known = get_environment().get_template("components/macros/icons.html").module.icon_paths

	def test_every_page_names_icons_the_theme_draws(self):
		seen = 0
		for page in sorted(STARTER.rglob("*.html")):
			source = Path(find_drawn(page)).read_text()
			seen += source.count("empty_state(")
			with self.subTest(page=str(page.relative_to(STARTER))):
				self.assertEqual(get_wrong_icons(source, self.known), [])
		self.assertGreater(seen, 10)

	def test_a_word_in_place_of_the_icon_is_seen(self):
		for call in (
			'empty_state("a", "b", _("Back"), "/x")',
			'empty_state("a", icon_name="nothing")',
			'icon("nothing")',
		):
			with self.subTest(call=call):
				self.assertEqual(len(get_wrong_icons("{{ " + call + " }}", self.known)), 1)
		self.assertEqual(
			get_wrong_icons('{{ empty_state("a") }}{{ icon("bag" if x else "file") }}', self.known), []
		)


class TestQuotesPageWithNothingToShow(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(setattr, frappe.local, "form_dict", frappe.local.form_dict)
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		frappe.set_user(make_website_user())
		frappe.local.lang = "en"
		frappe.local.form_dict = frappe._dict()

	def check(self, html, title, label, href):
		self.assertNotIn("no such element", html)
		state = html[html.index(title) :]
		self.assertRegex(state, rf'<a href="{href}" class="button-\w+">{label}</a>')

	def test_a_buyer_without_a_quote_is_sent_to_the_shop(self):
		self.check(
			render_starter_page("account/quotes/index"),
			"No quotes yet",
			"Continue shopping",
			url("/products"),
		)

	def test_an_empty_filter_leads_back_to_all_the_quotes(self):
		nothing = {"quotes": [], "total": 0, "all_total": 2, "counts": {"all": 2}, "filter": "closed"}
		page = load_page_controller([str(STARTER)], "pages/account/quotes/index.html")
		with patch.object(page, "list_buyer_quotes", return_value=nothing):
			html = render_starter_page("account/quotes/index")
		self.check(html, "No quotes in this view", "View all quotes", url("/account/quotes"))

	def test_a_quote_that_is_not_there_leads_back_to_the_list(self):
		frappe.local.form_dict = frappe._dict(id="ZZ-NOT-A-QUOTE")
		self.check(
			render_starter_page("account/quotes/detail"),
			"Quote not available",
			"Back to quotes",
			url("/account/quotes"),
		)
