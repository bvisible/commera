# //// Neoffice — added file (no upstream equivalent)
"""A Website Item saved queues its product while an import makes it: the one that came second told the seller to start
again and left an error, with the product already there (94 errors in a day on our own site, 24.12.2026)."""

from unittest.mock import patch

import frappe

from commera.commera.doctype.commera_settings.commera_settings import create_configurator_log
from commera.importers import erpnext_items as erpnext_import
from commera.tests.test_product_onboarding import ProductOnboardingTestCase


class TestAnImportMeetsAnotherRun(ProductOnboardingTestCase):
	def setUp(self):
		super().setUp()
		# As import_items does before its first batch.
		option = (erpnext_import.DEFAULT_OPTION_ATTRIBUTE, erpnext_import.DEFAULT_OPTION_VALUE)
		erpnext_import.ensure_attribute_exists(*option, "STD")

	def import_with_errors_watched(self, plans):
		failed = []
		with patch.object(erpnext_import.frappe, "log_error") as log_error:
			created = erpnext_import.import_batch(plans, create_configurator_log(), failed)
		return created, failed, log_error

	def test_a_product_made_by_another_run_in_the_meantime_is_no_failure(self):
		item_code = self.make_plain_item()
		plans = erpnext_import.plan_products([item_code])
		erpnext_import.add_product(plans[0])

		created, failed, log_error = self.import_with_errors_watched(plans)

		self.assertEqual((created, failed), ([], []))
		log_error.assert_not_called()
		self.assertEqual(frappe.db.count("Style Attribute Configurator", {"item_template": item_code}), 1)

	def test_the_name_a_renamed_item_left_behind_is_still_said(self):
		plans = erpnext_import.plan_products([self.make_plain_item()])
		configurator = erpnext_import.add_product(plans[0])
		configurator.db_set("item_template", self.make_plain_item())

		created, failed, log_error = self.import_with_errors_watched(plans)

		self.assertEqual((created, len(failed)), ([], 1))
		log_error.assert_called_once()

	def test_any_other_duplicate_is_still_said(self):
		plans = erpnext_import.plan_products([self.make_plain_item()])
		error = frappe.DuplicateEntryError("Style Attribute Variant", "a page", None)

		with patch.object(erpnext_import, "add_product", side_effect=error):
			created, failed, log_error = self.import_with_errors_watched(plans)

		self.assertEqual((created, len(failed)), ([], 1))
		log_error.assert_called_once()
