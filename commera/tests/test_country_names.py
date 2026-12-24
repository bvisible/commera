# //// Neoffice — added file (no upstream equivalent): the merchant picks and types a country, and reads a language, by
# //// the name they know (commera/localization/country_names.py, language_names.py); the record keeps its English name.
from unittest.mock import patch

import frappe
from frappe.tests.utils import FrappeTestCase

from commera.api.admin.delivery_options import preview_delivery
from commera.api.admin.settings import get_link_options
from commera.localization.country_names import find_country
from commera.localization.language_names import as_admin_dict, get_name_in
from commera.localization.languages import Language

FRENCH = {"Switzerland": "Suisse", "Germany": "Allemagne", "Egypt": "Égypte", "Eswatini": "Eswatini"}


class TestCountryNames(FrappeTestCase):
	def setUp(self):
		self.enterContext(patch("commera.localization.country_names._", lambda name: FRENCH.get(name, name)))

	def test_a_country_is_offered_by_the_name_the_merchant_reads(self):
		self.assertEqual(get_link_options("Country", "suis"), [{"label": "Suisse", "value": "Switzerland"}])

	def test_the_name_of_the_record_finds_it_too(self):
		self.assertIn({"label": "Allemagne", "value": "Germany"}, get_link_options("Country", "germ"))

	def test_an_accent_changes_neither_the_search_nor_the_order(self):
		self.assertIn({"label": "Égypte", "value": "Egypt"}, get_link_options("Country", "egypte"))
		labels = [option["label"] for option in get_link_options("Country")]
		self.assertLess(labels.index("Égypte"), labels.index("Suisse"))

	def test_a_typed_country_is_found_by_either_name_and_never_by_a_part(self):
		self.assertEqual(find_country(" suisse "), "Switzerland")
		self.assertEqual(find_country("Switzerland"), "Switzerland")
		self.assertIsNone(find_country("Suis"))
		self.assertIsNone(find_country(""))

	def test_the_delivery_test_takes_the_name_the_merchant_types(self):
		self.assertEqual(preview_delivery("Suisse", 50, 1), preview_delivery("Switzerland", 50, 1))


class TestLanguageNames(FrappeTestCase):
	def setUp(self):
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)

	def test_the_dashboard_says_a_language_in_the_merchants_words_and_the_shop_keeps_its_names(self):
		frappe.local.lang = "fr"
		german = Language.from_code("de")
		self.assertEqual(as_admin_dict(german)["name"], "Allemand")
		self.assertEqual(as_admin_dict(german)["endonym"], "Deutsch")
		self.assertEqual(german.as_dict()["name"], "German")

	def test_every_language_is_said_not_only_those_the_catalogues_hold(self):
		frappe.local.lang = "fr-CH"
		self.assertEqual(get_name_in("es", frappe.local.lang), "Espagnol")
		frappe.local.lang = "it"
		self.assertEqual(get_name_in("de", frappe.local.lang), "Tedesco")
