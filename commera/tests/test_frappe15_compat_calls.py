# //// Neoffice — added file (no upstream equivalent)
"""Calls that Commera's code makes with Frappe 16 arguments or methods: Frappe 15, which the fleet runs, must answer
them as Frappe 16 does (see commera/frappe15.py)."""

import frappe
from frappe.tests import IntegrationTestCase


class TestHasPermissionPrintLogs(IntegrationTestCase):
	"""The admin order screen asks `has_permission(…, print_logs=False)` for the shipping address: Frappe 15 refused the
	call, and the screen could not open any order."""

	def test_the_argument_is_taken_and_the_answer_is_the_same(self):
		self.assertTrue(
			frappe.permissions.has_permission("ToDo", ptype="read", user="Administrator", print_logs=False)
		)

	def test_a_user_without_the_right_gets_no(self):
		self.assertFalse(
			frappe.permissions.has_permission(
				"ToDo", ptype="read", user="Guest", print_logs=False, raise_exception=False
			)
		)

	def test_a_refusal_prints_nothing_when_asked_not_to(self):
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user("Guest")
		printed = len(frappe.local.message_log)
		self.assertFalse(frappe.permissions.has_permission("ToDo", ptype="read", print_logs=False))
		self.assertEqual(len(frappe.local.message_log), printed)


class TestShippingRuleNetTotal(IntegrationTestCase):
	"""`StoreShippingRule.apply` reads the net total from `get_net_total`, which ERPNext 15's Shipping Rule lacks."""

	def test_the_net_total_is_the_documents_base_net_total(self):
		order = frappe._dict(base_net_total=125.5, apply_discount_on="Net Total", discount_amount=0)
		self.assertEqual(frappe.new_doc("Shipping Rule").get_net_total(order), 125.5)

	def test_a_rule_by_net_total_charges_the_amount_of_the_condition_the_total_falls_in(self):
		rule = frappe.new_doc("Shipping Rule")
		rule.calculate_based_on = "Net Total"
		rule.append("conditions", {"from_value": 0, "to_value": 100, "shipping_amount": 9})
		rule.append("conditions", {"from_value": 100, "to_value": 0, "shipping_amount": 5})
		self.assertEqual(
			rule.get_shipping_amount_from_rules(rule.get_net_total(frappe._dict(base_net_total=120))), 5
		)
