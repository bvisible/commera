# //// Neoffice — added file (no upstream equivalent).
import ast
from pathlib import Path

import frappe
from frappe.model.naming import set_new_name
from frappe.tests import IntegrationTestCase

from commera import migrate
from commera.core import new_cart_quotation
from commera.naming import TRANSACTION_SERIES, add_naming_series, get_series_options
from commera.patches import add_transaction_naming_series, give_the_site_its_numbering_back
from commera.tests.test_admin_orders import make_test_sales_order


def series_of_the_site() -> dict:
	return {doctype: get_series_options(doctype) for doctype in TRANSACTION_SERIES}


class TestTheSiteKeepsItsNumbering(IntegrationTestCase):
	"""The series of an invoice, an order or a payment are set in Document Naming Settings, by the site alone."""

	def setUp(self):
		self.addCleanup(lambda: [frappe.clear_cache(doctype=doctype) for doctype in TRANSACTION_SERIES])
		give_the_site_its_numbering_back.execute()
		self.own = series_of_the_site()

	def test_a_site_never_offers_a_series_of_the_shop(self):
		for doctype, series in TRANSACTION_SERIES.items():
			self.assertNotIn(series, self.own[doctype].split("\n"), doctype)

	def test_neither_an_install_nor_an_update_adds_a_series(self):
		tree = ast.parse(Path(migrate.__file__).read_text())
		called = {
			node.func.id for node in ast.walk(tree) if isinstance(node, ast.Call) and hasattr(node.func, "id")
		}
		self.assertIn("add_commera_roles", called)
		self.assertNotIn("add_naming_series", called)

		add_transaction_naming_series.execute()

		self.assertEqual(series_of_the_site(), self.own)

	def test_a_site_that_got_the_shop_series_gets_its_own_back(self):
		add_naming_series()
		self.assertNotEqual(series_of_the_site(), self.own)

		give_the_site_its_numbering_back.execute()

		self.assertEqual(series_of_the_site(), self.own)
		for doctype, options in self.own.items():
			default = frappe.get_meta(doctype).get_field("naming_series").default
			self.assertEqual(default, options.split("\n")[0], doctype)

	def test_a_cart_has_the_number_of_the_shop_and_a_quotation_the_one_of_the_site(self):
		customer = frappe.get_doc("Customer", make_test_sales_order().customer)
		cart = new_cart_quotation(customer, "cart-number@example.com")
		written_in_the_desk = frappe.new_doc("Quotation")
		for quotation in (cart, written_in_the_desk):
			set_new_name(quotation)

		self.assertTrue(cart.name.startswith("CART-"), cart.name)
		self.assertFalse(written_in_the_desk.name.startswith("CART-"), written_in_the_desk.name)
		self.assertEqual(written_in_the_desk.naming_series, self.own["Quotation"].split("\n")[0])
