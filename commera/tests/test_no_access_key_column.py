# //// Neoffice — added file (no upstream equivalent)
"""A site where Commera is installed but asleep has no order access key column: there are no unconfirmed orders, and no query."""

from unittest.mock import patch

from frappe.tests import IntegrationTestCase

from commera.catalog import stock


class TestNoAccessKeyColumn(IntegrationTestCase):
	def test_no_column_means_no_unconfirmed_orders(self):
		with patch.object(stock.frappe.db, "has_column", return_value=False) as has_column:
			self.assertFalse(stock.has_unconfirmed_orders())
		has_column.assert_called_once_with("Sales Order", "custom_order_access_key")
