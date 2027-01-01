# //// Neoffice — added file (no upstream equivalent): a Frappe without the Portal and an ERPNext without its order
# //// page (the E2E suite runs on their develop branches): the shop's account still loads and an order still opens.
import importlib.util
import sys
import types
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.order_documents import get_order_documents
from commera.tests.stand_ins import stand_in
from commera.tests.test_admin_orders import make_test_sales_order


class TestWithoutThePortal(IntegrationTestCase):
	def test_the_account_menu_loads_where_there_is_no_portal(self):
		real = sys.modules["frappe.website.utils"]
		without = types.ModuleType(real.__name__)
		without.__dict__.update({k: v for k, v in vars(real).items() if k != "get_portal_sidebar_items"})
		spec = importlib.util.find_spec("commera.account_menu")
		account_menu = importlib.util.module_from_spec(spec)

		with stand_in({real.__name__: without}):
			spec.loader.exec_module(account_menu)

		self.assertEqual(account_menu.get_portal_sidebar_items(), [])

	def test_an_order_keeps_its_public_files_where_erpnext_has_no_order_page(self):
		order = make_test_sales_order()
		frappe.get_doc(
			{
				"doctype": "File",
				"file_name": f"zz-terms-{order.name}.txt",
				"content": "terms",
				"attached_to_doctype": order.doctype,
				"attached_to_name": order.name,
				"is_private": 0,
			}
		).insert(ignore_permissions=True)

		with stand_in({"erpnext.templates.pages.order": None}):
			documents = get_order_documents(order, payable=True)

		self.assertIsNone(documents["pay_url"])
		self.assertEqual(len(documents["attachments"]), 1)
