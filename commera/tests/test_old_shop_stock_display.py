# //// Neoffice — added file (no upstream equivalent)

# A shop taken over from the webshop goes on saying of its stock what it said there.

import frappe
from frappe.tests import IntegrationTestCase

from commera.shop_themes.doctype.shop_theme.shop_theme import build_theme_context, clear_theme_cache
from commera.shop_themes.sections import get_page_layout
from commera.webshop_catalog.stock_display import copy_stock_display, get_stock_settings, undo_stock_display

LAYOUT, THEME, NAME = "Theme Layout", "Commera Standard", "Commera Standard-product"
HIDDEN = {"show_stock_availability": 0, "show_quantity_in_website": 1}


class TestOldShopStockDisplay(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(clear_theme_cache)
		self.addCleanup(frappe.db.rollback)
		frappe.db.delete(LAYOUT, {"name": NAME})

	def save_layout(self, settings, **values):
		main = {"id": "main", "type": "main_product", "settings": settings, "blocks": []}
		layout = frappe.as_json({"sections": [main]})
		frappe.get_doc(
			doctype=LAYOUT, name=NAME, theme=THEME, page="product", published_layout=layout, **values
		).db_insert()
		return layout

	def get_settings(self):
		sections = get_page_layout(build_theme_context(THEME), "product")["sections"]
		return next(section["settings"] for section in sections if section["type"] == "main_product")

	def test_each_choice_of_the_webshop_has_its_own_on_the_page(self):
		for shows_stock, shows_quantity, expected in (
			(0, 0, {"stock_display": "nothing"}),
			(0, 1, {"stock_display": "nothing"}),
			(1, 1, {"stock_display": "exact_quantity"}),
			(1, 0, {"stock_display": "in_stock", "low_stock": 0}),
		):
			webshop = {"show_stock_availability": shows_stock, "show_quantity_in_website": shows_quantity}
			self.assertEqual(get_stock_settings(webshop), expected)

	def test_a_page_never_saved_keeps_its_sections_and_takes_the_choice(self):
		before = [
			section["id"] for section in get_page_layout(build_theme_context(THEME), "product")["sections"]
		]
		journal = {}

		copy_stock_display(journal, HIDDEN)

		layout = get_page_layout(build_theme_context(THEME), "product")
		self.assertEqual([section["id"] for section in layout["sections"]], before)
		self.assertEqual(self.get_settings()["stock_display"], "nothing")
		# The theme editor must still be able to save it.
		frappe.get_doc(LAYOUT, NAME).save()

		self.assertTrue(undo_stock_display(journal))
		self.assertFalse(frappe.db.exists(LAYOUT, NAME))

	def test_a_page_the_merchant_arranged_keeps_the_rest_and_comes_back_as_it_was(self):
		layout = self.save_layout({"show_quantity": False})
		journal = {}

		copy_stock_display(journal, HIDDEN)

		self.assertEqual(self.get_settings(), {"show_quantity": False, "stock_display": "nothing"})
		undo_stock_display(journal)
		self.assertEqual(frappe.db.get_value(LAYOUT, NAME, "published_layout"), layout)

	def test_a_draft_that_waits_takes_it_too(self):
		main = {"id": "main", "type": "main_product", "settings": {"low_stock": 9}, "blocks": []}
		self.save_layout({}, draft_layout=frappe.as_json({"sections": [main]}))

		copy_stock_display({}, HIDDEN)

		draft = frappe.parse_json(frappe.db.get_value(LAYOUT, NAME, "draft_layout"))
		self.assertEqual(draft["sections"][0]["settings"], {"low_stock": 9, "stock_display": "nothing"})

	def test_what_the_merchant_chose_in_the_editor_is_never_changed(self):
		layout = self.save_layout({"stock_display": "exact_quantity"})

		self.assertEqual(copy_stock_display({}, HIDDEN), {})
		self.assertEqual(frappe.db.get_value(LAYOUT, NAME, "published_layout"), layout)

	def test_a_shop_that_never_had_the_webshop_is_left_alone(self):
		self.assertEqual(copy_stock_display({}, {}), {})
		self.assertFalse(frappe.db.exists(LAYOUT, NAME))
