# //// Neoffice — added file (no upstream equivalent)
"""Closing the open checkouts of a placed order: a dead link or a broken cart never leaves the others open."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_to_date, now_datetime

from commera.abandoned_checkout import tracker

try:
	from frappe.tests.roles import as_role
except (
	ImportError
):  # upstream Frappe, which the second CI lane runs, has no personas: the act runs as the session user
	from contextlib import nullcontext as as_role

CHECKOUT = tracker.ABANDONED_CHECKOUT_DOCTYPE


class TestCheckoutClosing(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		key = frappe.generate_hash(length=8)
		self.email = f"zz-closing-{key}@example.com"
		customer = frappe.get_doc(
			{"doctype": "Customer", "customer_name": f"ZZ Closing {key}", "customer_type": "Individual"}
		)
		customer.name = customer.customer_name
		customer.db_insert()
		self.order = frappe.get_doc(
			{
				"doctype": "Sales Order",
				"customer": customer.name,
				"customer_name": customer.customer_name,
				"contact_email": self.email,
				"company": frappe.db.get_value("Company", {}, "name"),
				"order_type": "Shopping Cart",
				"grand_total": 250,
				"transaction_date": frappe.utils.nowdate(),
			}
		)
		self.order.name = f"ZZ-CLOSING-{key}"
		self.order.db_insert()

	def make_checkout(self, minutes_idle: int = 20, **values) -> str:
		checkout = frappe.get_doc(
			{
				"doctype": CHECKOUT,
				"status": "Abandoned",
				"email": self.email,
				"recovery_email_status": "Not Sent",
				"last_activity_at": add_to_date(now_datetime(), minutes=-minutes_idle),
				**values,
			}
		)
		checkout.flags.ignore_links = True
		checkout.insert(ignore_permissions=True, ignore_mandatory=True)
		return checkout.name

	def status_of(self, name: str) -> str:
		return frappe.db.get_value(CHECKOUT, name, "status")

	def close(self, quotation=None):
		with as_role("Guest"):
			tracker.mark_checkout_recovered(self.order, quotation)

	def test_a_cart_of_a_deleted_account_is_closed_by_the_order(self):
		name = self.make_checkout(user=f"zz-gone-{frappe.generate_hash(length=8)}@example.com")
		self.close()
		self.assertEqual(self.status_of(name), "Recovered")

	def test_a_cart_that_cannot_be_closed_leaves_the_others_to_the_order(self):
		broken, other = self.make_checkout(), self.make_checkout()
		close_one = tracker.set_checkout_recovered

		def fail_on_the_broken_one(checkout, sales_order_name):
			if checkout.name == broken:
				checkout.db_set("status", "Recovered")
				raise frappe.ValidationError("broken cart")
			close_one(checkout, sales_order_name)

		with patch.object(tracker, "set_checkout_recovered", fail_on_the_broken_one):
			self.close()
		self.assertEqual(self.status_of(other), "Recovered")
		# What was half written for the broken cart is undone.
		self.assertEqual(self.status_of(broken), "Abandoned")

	def test_a_number_given_again_does_not_close_the_cart_of_the_old_quotation(self):
		"""Frappe hands the number of a deleted last quotation to the next one."""
		number = f"ZZ-QTN-{frappe.generate_hash(length=8)}"
		old = self.make_checkout(minutes_idle=120, quotation=number, email="zz-somebody-else@example.com")
		own = self.make_checkout(minutes_idle=5, quotation=number, email="zz-other-address@example.com")
		quotation = frappe._dict(
			name=number, contact_email=None, creation=add_to_date(now_datetime(), minutes=-30)
		)
		self.close(quotation)
		self.assertEqual(self.status_of(own), "Recovered")
		self.assertEqual(self.status_of(old), "Abandoned")
