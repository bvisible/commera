# //// Neoffice — added file (no upstream equivalent)
from frappe.tests import IntegrationTestCase

from commera.api.admin.catalog import get_attribute_usage_counts, get_value_usage, get_value_usage_counts


class TestUsageOfNoAttribute(IntegrationTestCase):
	"""A site without Item Attributes asks for the usage of none: the answer is empty, not an SQL error."""

	def test_no_attribute_is_used_by_no_product(self):
		self.assertEqual(get_attribute_usage_counts([]), {})
		self.assertEqual(get_value_usage_counts([]), {})
		self.assertEqual(get_value_usage([]), ({}, {}))
