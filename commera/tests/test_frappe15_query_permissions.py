# //// Neoffice — added file (no upstream equivalent)
"""`frappe.qb.get_query(…, ignore_permissions=False)` is Frappe 16, and the admin screens pass it: on Frappe 15 the
query must take it and narrow itself to what the user may read, as Frappe 16 does."""

import frappe
from frappe.tests import IntegrationTestCase


class TestQueryIgnorePermissions(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, frappe.session.user)

	def test_the_query_takes_the_argument_for_a_user_who_may_read(self):
		frappe.set_user("Administrator")
		query = frappe.qb.get_query("ToDo", fields=["name"], ignore_permissions=False)
		self.assertIn("tabToDo", str(query))
		query.run()

	def test_a_user_who_may_read_nothing_of_the_doctype_is_refused(self):
		frappe.set_user("Guest")
		with self.assertRaises(frappe.PermissionError):
			frappe.qb.get_query("ToDo", fields=["name"], ignore_permissions=False).run()

	def test_without_the_argument_nothing_is_narrowed(self):
		frappe.set_user("Guest")
		frappe.qb.get_query("ToDo", fields=["name"]).run()
