# //// Neoffice — added file (no upstream equivalent)
"""Home shows this shop: its own Builder page, a picture of its theme, or its name. Never the picture a theme ships,
which is the shop of another brand. And it writes a day in the order of the reader's language."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import getdate

from commera.api.admin.home import get_home, get_store_preview
from commera.api.admin.neo_orders import write_short_day
from commera.api.admin.orders import get_overview
from commera.api.admin.theme import build_editor_data
from commera.builder_themes.pages import BUILDER_PLACEHOLDER_PREVIEW, is_builder_installed
from commera.tests.shop_support import leave_shop, open_on_the_shop, put_public_files, use_shop

THEME = "Commera Standard"
NOTHING = {"image": None, "image_dark": None}


class TestHomePreview(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.clear_document_cache, "Shop Theme", THEME)
		self.addCleanup(frappe.db.rollback)
		leave_shop(self)
		open_on_the_shop(self)
		self.set_captured(None, None)

	def set_captured(self, light, dark):
		frappe.db.set_value("Shop Theme", THEME, {"thumbnail": light, "thumbnail_dark": dark})
		frappe.clear_document_cache("Shop Theme", THEME)

	def test_a_theme_nobody_photographed_asks_for_its_picture_and_shows_none(self):
		self.assertEqual(get_store_preview(THEME), NOTHING | {"capture": THEME})

	def test_a_theme_already_photographed_shows_its_picture(self):
		put_public_files(self, "/files/light.webp", "/files/dark.webp")
		self.set_captured("/files/light.webp", "/files/dark.webp")
		self.assertEqual(
			get_store_preview(THEME), {"image": "/files/light.webp", "image_dark": "/files/dark.webp"}
		)

	def test_a_picture_whose_file_is_gone_is_taken_again(self):
		self.set_captured("/files/zz-gone.webp", "/files/zz-gone.webp")
		self.assertEqual(get_store_preview(THEME), NOTHING | {"capture": THEME})

	def test_a_dark_picture_whose_file_is_gone_leaves_the_light_one_in_its_place(self):
		put_public_files(self, "/files/zz-light.webp")
		self.set_captured("/files/zz-light.webp", "/files/zz-gone.webp")
		self.assertEqual(
			get_store_preview(THEME), {"image": "/files/zz-light.webp", "image_dark": "/files/zz-light.webp"}
		)

	def test_a_picture_that_is_no_file_of_the_site_is_not_looked_for(self):
		for address in ("https://cdn.example.com/light.webp", "/assets/zz_app/light.webp"):
			self.set_captured(address, None)
			self.assertEqual(get_store_preview(THEME), {"image": address, "image_dark": address})

	def test_the_list_of_the_themes_shows_what_a_theme_ships_when_its_own_picture_is_gone(self):
		def listed():
			themes = build_editor_data()["themes"]
			return next((row.thumbnail, row.thumbnail_dark) for row in themes if row.name == THEME)

		never_photographed = listed()
		self.assertTrue(never_photographed[0])
		self.set_captured("/files/zz-gone.webp", "/files/zz-gone.webp")
		self.assertEqual(listed(), never_photographed)
		put_public_files(self, "/files/zz-light.webp")
		self.set_captured("/files/zz-light.webp", "/files/zz-gone.webp")
		self.assertEqual(listed(), ("/files/zz-light.webp", None))

	def test_without_a_theme_there_is_no_picture(self):
		self.assertEqual(get_store_preview(None), NOTHING)

	def test_home_sends_what_the_preview_shows_without_a_picture(self):
		for configured, sent in (("/files/zz-logo.png", "/files/zz-logo.png"), ("", None)):
			with patch(
				"commera.api.admin.home.get_configured_brand_assets", return_value={"logo": configured}
			):
				home = get_home()
			self.assertTrue(home["store_name"])
			self.assertEqual(home["store_logo"], sent)

	def test_a_shop_with_its_own_home_page_shows_that_page_and_not_its_theme(self):
		if not is_builder_installed():
			self.skipTest("Frappe Builder is not installed on this site")
		self.set_captured("/files/light.webp", "/files/dark.webp")
		page = frappe.new_doc("Builder Page")
		page.update({"page_title": "ZZ home", "route": "zz-home-preview", "blocks": "[]"})
		page.insert(ignore_permissions=True)
		use_shop(self, home_page=page.name, home_route=page.route)

		page.db_set("preview", "/files/zz-home.webp?v=1")
		self.assertEqual(
			get_store_preview(THEME),
			{"image": "/files/zz-home.webp?v=1", "image_dark": "/files/zz-home.webp?v=1"},
		)
		page.db_set("preview", BUILDER_PLACEHOLDER_PREVIEW)
		self.assertEqual(get_store_preview(THEME), NOTHING)


class TestHomeOldestOrderDay(IntegrationTestCase):
	def test_the_day_is_written_in_the_order_of_the_readers_language(self):
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		today = getdate("2026-12-22")
		for lang, with_year, this_year in (
			("fr", "24 nov. 2025", "3 déc."),
			("en", "Nov 24, 2025", "Dec 3"),
			("de", "24. Nov. 2025", "3. Dez."),
		):
			frappe.local.lang = lang
			self.assertEqual(write_short_day("2025-11-24", today), with_year)
			self.assertEqual(write_short_day("2026-12-03", today), this_year)

	def test_the_figure_of_the_orders_to_ship_says_that_day(self):
		with patch("commera.api.admin.neo_orders.write_short_day", return_value="ZZ day"):
			to_fulfil = next(stat for stat in get_overview()["stats"] if stat["key"] == "to_fulfil")
		self.assertEqual("ZZ day" in to_fulfil["note"], bool(to_fulfil["value"]))
