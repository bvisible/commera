# //// Neoffice — added file (no upstream equivalent)
# A list sorted by the alias of a query term in `fields`: the Customers screen sorts by its spent and order counts.

import unittest

import frappe
from frappe.tests import IntegrationTestCase
from pypika import functions

from commera.frappe15 import _lists_with_database_query


class TestOrderingByATermAlias(IntegrationTestCase):
	def get_names(self, order_by: str) -> list[str]:
		customer = frappe.qb.DocType("Customer")
		size = functions.Length(customer.name).as_("name_size")
		return frappe.get_list(
			"Customer", fields=["name", size], order_by=order_by, limit_page_length=5, pluck="name"
		)

	def test_a_list_sorts_by_the_alias_of_a_term(self):
		# a site that was just installed has no customer to sort
		for label in ("Sorted", "Sorted by the alias"):
			frappe.get_doc(
				{"doctype": "Customer", "customer_name": f"{label} {frappe.generate_hash(length=6)}"}
			).insert(ignore_permissions=True)
		sizes = [len(name) for name in self.get_names("name_size desc")]

		self.assertTrue(sizes)
		self.assertEqual(sizes, sorted(sizes, reverse=True))

	@unittest.skipIf(_lists_with_database_query(), "Frappe 15 sends an unknown alias to the database")
	def test_an_alias_that_no_term_declares_is_still_refused(self):
		with self.assertRaises(frappe.PermissionError):
			self.get_names("no_such_alias desc")
