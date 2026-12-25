# //// Neoffice — added file (no upstream equivalent)
"""Two customers who are one, each with an access to the partner API (partner_api/merged_customers.py), merged by who does it
at the desk: a sales manager, who has no right on the accesses."""

from unittest import mock

import frappe
from frappe.tests.roles import as_role

from commera.api.admin import partner_api as merchant
from commera.commera_b2b.partner_api import access, journal
from commera.tests.test_partner_api import PartnerCase


class TestTwoCustomersMergedKeepOneAccess(PartnerCase):
	"""`self.customer` (key A) goes, `self.second_customer` (key B) stays."""

	def setUp(self):
		super().setUp()
		self.enterContext(mock.patch.object(frappe.db, "commit"))

	def merge(self):
		"""Returns what the desk is told. Heard as it is said: what another app does further in the merge may empty the messages."""
		with as_role("sales_manager"), mock.patch.object(frappe, "msgprint", wraps=frappe.msgprint) as told:
			frappe.rename_doc("Customer", self.customer, self.second_customer, merge=True)
		return str(told.call_args_list)

	def suspend(self, customer):
		with self.as_user(self.merchant):
			merchant.suspend_partner_access(customer, "for now")

	def accesses(self):
		either = ["in", [self.customer, self.second_customer]]
		return frappe.get_all(access.DOCTYPE, {"customer": either}, ["name", "customer", "status", "key_id"])

	def what_the_access_opens(self, customer):
		(row,) = frappe.get_all(access.DOCTYPE, {"customer": customer}, ["*"])
		# Frappe dates the record that stays and joins the assignments of both
		return {
			field: value
			for field, value in row.items()
			if field not in ("modified", "modified_by", "_assign")
		}

	def test_a_key_in_use_refuses_the_merge_and_goes_on_opening(self):
		before = self.accesses()

		with self.assertRaises(frappe.ValidationError) as refused:
			self.merge()

		self.assertIn(self.customer, str(refused.exception))
		self.assertEqual(self.accesses(), before)
		self.assertEqual(self.get("products", args={"page_size": 1})[0], 200)

	def test_the_access_of_who_stays_is_left_as_it_is(self):
		self.suspend(self.customer)
		kept = self.what_the_access_opens(self.second_customer)

		told = self.merge()

		self.assertEqual(self.what_the_access_opens(self.second_customer), kept)
		self.assertFalse(frappe.db.exists(access.DOCTYPE, self.customer))
		self.assertEqual(self.get("products", key="A")[1]["error"]["code"], "invalid_key")
		self.assertEqual(self.get("products", key="B", args={"page_size": 1})[0], 200)
		self.assertIn("stays as it is", told)

	def test_an_access_on_hold_is_not_opened_by_the_one_that_joins_it(self):
		self.suspend(self.customer)
		self.suspend(self.second_customer)

		self.merge()

		self.assertEqual([row.status for row in self.accesses()], ["Suspended"])
		self.assertEqual(self.get("products", key="B")[1]["error"]["code"], "access_suspended")

	def test_the_calls_of_the_access_that_goes_join_the_journal_of_the_other(self):
		self.get("products", key="A", args={"page_size": 1})
		self.suspend(self.customer)

		self.merge()

		key_id = self.keys["A"].split(".")[0].removeprefix(access.KEY_PREFIX)
		calls = frappe.get_all(journal.DOCTYPE, {"access": self.second_customer}, pluck="key_id")
		self.assertIn(key_id, calls)

	def test_the_only_access_of_the_two_refuses_too_while_its_key_is_in_use(self):
		frappe.delete_doc(access.DOCTYPE, self.second_customer, ignore_permissions=True)

		with self.assertRaises(frappe.ValidationError):
			self.merge()

		self.assertEqual(self.get("products", args={"page_size": 1})[0], 200)

	def test_the_only_access_of_the_two_follows_and_the_merchant_opens_it_again(self):
		frappe.delete_doc(access.DOCTYPE, self.second_customer, ignore_permissions=True)
		self.suspend(self.customer)

		self.merge()

		(row,) = self.accesses()
		self.assertEqual(
			(row.name, row.customer, row.status), (self.second_customer, self.second_customer, "Suspended")
		)
		# The account of the buyer of the customer who goes may be deleted with them (neoffice_theme)
		if frappe.db.exists("User", self.buyer):
			frappe.delete_doc("User", self.buyer, force=True, ignore_permissions=True)
		with self.as_user(self.merchant):
			merchant.resume_partner_access(self.second_customer)
		(row,) = self.accesses()
		self.assertEqual((row.status, row.key_id), ("Active", None))

	def test_a_customer_renamed_keeps_an_access_the_merchant_can_suspend(self):
		renamed = f"{self.customer} Renamed"
		with as_role("sales_manager"):
			frappe.rename_doc("Customer", self.customer, renamed)
		self.customer = renamed

		self.assertEqual(self.get("products", key="A", args={"page_size": 1})[0], 200)
		self.suspend(renamed)
		self.assertEqual(self.get("products", key="A")[1]["error"]["code"], "access_suspended")
