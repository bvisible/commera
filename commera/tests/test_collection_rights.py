# //// Neoffice — added file (no upstream equivalent)
"""Putting products in a collection: an account without the right is refused before the collection is read, so the answer does
not say which names exist."""

import frappe

from commera.api.admin.catalog import add_products_to_collection, remove_products_from_collection
from commera.catalog.collection_products import CATEGORY
from commera.tests.guest_gate_support import CUSTOMER, STAFF, VISITOR, GateCase

TITLE = "ZZ Rights Collection"


class TestWhoFillsACollection(GateCase):
	def setUp(self):
		super().setUp()
		row = {"doctype": CATEGORY, "title": TITLE, "enabled": 1}
		self.collection = frappe.get_doc(row).insert(ignore_permissions=True).name
		self.product = self.variant.item_style

	def test_a_customer_is_refused_the_same_whether_the_collection_exists_or_not(self):
		self.assertEqual(frappe.db.get_value("User", CUSTOMER, "user_type"), "Website User")
		for user in (CUSTOMER, VISITOR):
			frappe.set_user(user)
			for call in (add_products_to_collection, remove_products_from_collection):
				for name in (self.collection, "ZZ No Such Collection"):
					with self.subTest(user=user, call=call.__name__, name=name):
						self.assertRaises(frappe.PermissionError, call, [self.product], name)

	def test_the_shop_s_staff_fills_it_and_is_told_of_a_wrong_name(self):
		frappe.set_user(STAFF)

		self.assertEqual(
			add_products_to_collection([self.product], self.collection)["updated"], [self.product]
		)
		self.assertEqual(
			remove_products_from_collection([self.product], self.collection)["updated"], [self.product]
		)
		with self.assertRaisesRegex(frappe.ValidationError, "does not exist"):
			add_products_to_collection([self.product], "ZZ No Such Collection")
