# //// Neoffice — added file (no upstream equivalent): a template of ours is drawn in place of upstream's, everywhere a
# //// theme is read: the page, the code editor, a copy of the theme, its stylesheet, the words to translate.
import tempfile
from pathlib import Path
from unittest.mock import Mock, patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.localization import untranslated
from commera.shop_themes import template_overlay, theme_css
from commera.shop_themes.chrome_preview import find_layout_template
from commera.shop_themes.doctype.shop_theme.shop_theme import (
	ShopTheme,
	copy_starter_theme,
	get_theme_context,
)
from commera.shop_themes.theme_records import clear_records_cache
from commera.shop_themes.theme_resolver import find_theme_file, read_template_source

APP = Path(frappe.get_app_path("commera"))
THEIRS = APP / "themes" / "commera_standard"
OURS = APP / template_overlay.FOLDER / "commera_standard"
SHELL = "components/account_shell.html"


class TestTemplateOverlay(IntegrationTestCase):
	def make_app(self) -> Path:
		"""An app with a theme of two pages, one of them ours."""
		folder = tempfile.TemporaryDirectory()
		self.addCleanup(folder.cleanup)
		app = Path(folder.name).resolve()
		for path, text in {
			"themes/shop/pages/home.html": '{{ render_layout("their_index") }} theirs',
			"themes/shop/pages/cart.html": "their cart",
			"themes/shop/pages/home.py": "THEIRS = 1",
			"theme_overlay/shop/pages/home.html": '{{ render_layout("index") }} ours',
			"themes/other/pages/secret.html": "of another theme",
			"theme_overlay/other/pages/secret.html": "of another theme",
		}.items():
			(app / path).parent.mkdir(parents=True, exist_ok=True)
			(app / path).write_text(text)
		return app

	def test_each_template_of_ours_is_the_one_a_page_draws(self):
		templates = [path for path in OURS.rglob("*") if path.is_file()]
		self.assertTrue(templates)
		for path in templates:
			with self.subTest(template=str(path.relative_to(OURS))):
				self.assertEqual(find_theme_file([str(THEIRS)], str(path.relative_to(OURS))), str(path))

	def test_the_rest_of_a_page_stays_upstreams(self):
		theme = str(self.make_app() / "themes" / "shop")
		self.assertEqual(find_theme_file([theme], "pages/cart.html"), f"{theme}/pages/cart.html")
		self.assertEqual(find_theme_file([theme], "pages/home.py"), f"{theme}/pages/home.py")
		self.assertIsNone(find_theme_file([theme], "../other/pages/secret.html"))

	def test_what_a_shop_wrote_itself_stays_ahead_of_ours(self):
		self.addCleanup(clear_records_cache)
		theme = dict(theme_name="ZZ Shop Theme", theme_type="Sections", parent_theme="Commera Standard")
		frappe.get_doc(doctype="Shop Theme", **theme).insert()
		folders = get_theme_context("ZZ Shop Theme")["dirs"]
		self.assertEqual(find_theme_file(folders, SHELL), str(OURS / SHELL))
		own = dict(theme="ZZ Shop Theme", path=SHELL, content="written by the shop")
		frappe.get_doc(doctype="Shop Theme File", **own).insert()
		self.assertEqual(read_template_source(find_theme_file(folders, SHELL))[0], "written by the shop")

	def test_the_editor_finds_the_page_of_ours_that_draws_a_layout(self):
		theme = str(self.make_app() / "themes" / "shop")
		self.assertEqual(find_layout_template([theme], "index"), "pages/home.html")

	def test_a_copy_of_the_theme_starts_from_what_is_drawn(self):
		app, target = self.make_app(), Path(self.make_app(), "copy")
		starter = frappe._dict(name="Shop", module=None)
		with patch.object(frappe, "get_app_path", return_value=str(app)):
			(app / "public" / "themes" / "shop").mkdir(parents=True)
			copy_starter_theme("My Boutique", target, starter)
		pages = target / "themes" / "my_boutique" / "pages"
		self.assertTrue((pages / "home.html").read_text().endswith("ours"))
		self.assertEqual((pages / "cart.html").read_text(), "their cart")

	def test_a_renamed_theme_keeps_our_templates(self):
		app = self.make_app()
		theme = Mock(module=None, is_standard=0)
		with patch.object(frappe, "get_app_path", return_value=str(app)):
			ShopTheme.after_rename(theme, "Shop", "New Shop")
		renamed = str(app / "themes" / "new_shop")
		ours = str(app / template_overlay.FOLDER / "new_shop" / "pages" / "home.html")
		self.assertEqual(find_theme_file([renamed], "pages/home.html"), ours)

	def test_the_stylesheet_of_a_shop_is_built_from_what_is_drawn(self):
		app, target = self.make_app(), self.make_app() / "build"
		target.mkdir()
		context = {"names": ["Shop"], "apps": {"Shop": "shop"}}
		with (
			patch.object(theme_css, "get_theme_context", return_value=context),
			patch.object(theme_css, "get_records", return_value={}),
			patch.object(frappe, "get_app_path", return_value=str(app)),
		):
			theme_css.write_theme_folders("Shop", target)
		self.assertTrue((target / "shop" / "pages" / "home.html").read_text().endswith("ours"))

	def test_the_theme_sheet_reads_our_templates(self):
		sheet = (THEIRS / "tailwind.input.css").read_text()
		self.assertIn(f'@source "../../{template_overlay.FOLDER}/commera_standard";', sheet)

	def test_the_words_to_translate_are_those_of_the_page_drawn(self):
		files = untranslated.get_source_files()
		self.assertIn(OURS / SHELL, files)
		self.assertNotIn(THEIRS / SHELL, files)
