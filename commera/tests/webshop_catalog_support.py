# //// Neoffice — added file (no upstream equivalent)
"""Fixtures of the webshop catalogue tests: a test that leaves nothing behind, and a site_config key set for one block."""

from contextlib import contextmanager
from unittest.mock import patch

import frappe

from commera.tests.test_product_onboarding import ProductOnboardingTestCase
from commera.webshop_catalog.keys import KEYS


@contextmanager
def keys_on(*names):
	"""The named keys set to 1 in site_config while the block runs."""
	with patch.dict(frappe.local.conf, {KEYS[name]: 1 for name in names}):
		yield


class IsolatedOnboarding(ProductOnboardingTestCase):
	"""Every test starts from the fixtures alone: the class-wide rollback comes only when the class ends."""

	def setUp(self):
		frappe.db.savepoint("webshop_catalog_test")
		self.forget_settings()
		super().setUp()

	def tearDown(self):
		frappe.db.rollback(save_point="webshop_catalog_test")
		self.forget_settings()
		super().tearDown()

	def forget_settings(self):
		"""The rollback does not reach the cached copy of a Single, whose timestamp then looks newer."""
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		frappe.db.value_cache.pop("Commera Settings", None)
