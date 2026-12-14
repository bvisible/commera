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
		# A shared bench has other runs writing Commera Settings: start again from a fresh snapshot, twice at most.
		for attempt in range(3):
			frappe.db.savepoint("webshop_catalog_test")
			self.forget_settings()
			try:
				super().setUp()
				break
			except (frappe.TimestampMismatchError, frappe.QueryDeadlockError):
				frappe.db.rollback()
				self.forget_settings()
				if attempt == 2:
					raise
		self.addCleanup(self.undo_the_test)

	def get_root_group(self):
		"""The root of the Item Group tree: a French site names it differently."""
		return frappe.db.get_value("Item Group", {"parent_item_group": ["is", "not set"]}, "name")

	def make_item_group(self):
		item_group = frappe.new_doc("Item Group")
		item_group.item_group_name = f"Onboarding Group {self.suffix}"
		item_group.parent_item_group = self.get_root_group()
		item_group.is_group = 0
		item_group.custom_displayname = item_group.item_group_name
		item_group.insert()
		return item_group.name

	def undo_the_test(self):
		frappe.db.rollback(save_point="webshop_catalog_test")
		self.forget_settings()

	def set_price(self, item_code, rate):
		price = frappe.new_doc("Item Price")
		price.item_code = item_code
		price.price_list = self.default_price_list
		price.price_list_rate = rate
		price.insert()

	def forget_settings(self):
		"""The rollback does not reach the cached copy of a Single, whose timestamp then looks newer."""
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		frappe.db.value_cache.pop("Commera Settings", None)
