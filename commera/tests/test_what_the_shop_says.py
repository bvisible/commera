# //// Neoffice — added file (no upstream equivalent). What a walk through the shop on Frappe 16 found (25.12.2026).
""" "One Size" under a mug, a buyer's cancel nobody heard of, a reason said twice: each word a buyer or a merchant read wrong."""

from unittest.mock import patch

import frappe
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from frappe.tests import IntegrationTestCase
from frappe.utils import flt, nowdate

from commera import order_notice
from commera.api.admin.fulfilment import record_payment
from commera.api.storefront import orders
from commera.catalog.option_rules import DEFAULT_SIZE_VALUE
from commera.commera_b2b import offline
from commera.discounts import usage
from commera.orders.lifecycle import read_orders
from commera.sdk.orders import get_order
from commera.tests.test_admin_orders import COMPANY, acting_as, make_test_sales_order
from commera.tests.test_order_access import make_website_user
from commera.tests.test_swiss_payments import ensure_bank_account

BELL = "commera.order_notice.ring"


class TestAnItemWithoutSizes(IntegrationTestCase):
	def test_its_line_says_no_size_and_a_real_size_is_said(self):  # role-check: ok the order is the scenery
		for size, said in ((DEFAULT_SIZE_VALUE, None), ("XL", "XL")):
			with self.subTest(size=size):
				order = make_test_sales_order()
				variant = frappe.get_doc(
					{"doctype": "Style Attribute Variant", "attribute_value": "Standard"}
				)
				variant.append("sizes", {"item_code": order.items[0].item_code, "size": size})
				variant.name = variant.sizes[0].parent = frappe.generate_hash(length=10)
				for row in (variant, *variant.sizes):
					row.db_insert()

				self.assertEqual(read_orders([order.name])[order.name].lines[0].size, said)
				self.assertEqual(get_order(order.name)["items"][0]["size"], said)


class TestABuyerCancels(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		ensure_bank_account()
		self.shopper = make_website_user()
		self.order = make_test_sales_order(order_type="Shopping Cart")
		self.order.db_set({"owner": self.shopper, "custom_ecommerce_payment_mode": offline.TRANSFER})

	def cancel(self) -> list[str]:
		frappe.set_user(self.shopper)
		with patch(BELL) as bell:
			orders.cancel_order(self.order.name)
		frappe.set_user("Administrator")
		return [call.args[2] for call in bell.call_args_list]

	def test_the_shop_hears_of_the_money_it_has_to_send_back(self):
		paid = flt(self.order.rounded_total or self.order.grand_total)
		with acting_as("client_admin"):
			record_payment(self.order.name, paid, "Bank transfer")

		(said,) = self.cancel()

		self.assertIn(self.order.name, said)
		self.assertIn(f"{paid:.2f}", said)

	def test_money_received_by_two_means_is_said_whole(self):
		paid = flt(self.order.rounded_total or self.order.grand_total)
		with acting_as("client_admin"):
			record_payment(self.order.name, paid - 1, "Bank transfer")
			record_payment(self.order.name, 1, "Cash")

		(said,) = self.cancel()

		self.assertIn(f"{paid:.2f}", said)

	def test_the_share_of_a_transfer_that_paid_two_orders_is_said(self):
		"""The cancel writes it as paid back at once: nobody has sent it."""
		other = frappe.copy_doc(self.order)
		other.custom_ecommerce_payment_mode = None
		other.insert(ignore_permissions=True).submit()
		self.pay_together(self.order, other)

		(said,) = self.cancel()

		self.assertIn(f"{flt(self.order.rounded_total or self.order.grand_total):.2f} to give back", said)

	def pay_together(self, *orders):
		account = frappe.db.get_value("Account", {"company": COMPANY, "account_type": "Bank", "is_group": 0})
		entry = get_payment_entry("Sales Order", orders[0].name, bank_account=account)
		entry.references = []
		paid = {order.name: order.rounded_total or order.grand_total for order in orders}
		for order in orders:
			amounts = dict.fromkeys(
				("total_amount", "outstanding_amount", "allocated_amount"), paid[order.name]
			)
			row = {"reference_doctype": "Sales Order", "reference_name": order.name}
			entry.append("references", row | amounts)
		entry.paid_amount = entry.received_amount = sum(paid.values())
		entry.update({"reference_no": frappe.generate_hash(length=10), "reference_date": nowdate()})
		entry.insert(ignore_permissions=True)
		entry.submit()

	def test_a_bell_that_fails_does_not_undo_the_cancel(self):
		"""A provider may have given the money back already."""
		frappe.set_user(self.shopper)
		with patch(BELL, side_effect=lambda *_args, **_kwargs: frappe.throw("no bell")):
			orders.cancel_order(self.order.name)
		self.assertNotIn("no bell", str(frappe.local.message_log), "the buyer reads no error")
		frappe.set_user("Administrator")

		self.assertEqual(frappe.db.get_value("Sales Order", self.order.name, "docstatus"), 2)
		self.assertTrue(frappe.db.exists("Error Log", {"reference_name": self.order.name}))

	def test_money_on_its_way_back_is_not_asked_for_again(self):
		"""60 by card, which the provider is sending back, and 40 by transfer."""
		status = {"can_refund": True, "pending": True, "remaining_captured": 100, "refundable_amount": 40}
		with patch("commera.orders.refunds.get_refund_status", return_value=status):
			self.assertEqual(order_notice.get_money_to_send(self.order.name), 40)
			status["pending"] = False
			self.assertEqual(order_notice.get_money_to_send(self.order.name), 100)

	def test_an_order_nobody_paid_owes_nothing_back(self):
		(said,) = self.cancel()

		self.assertIn(self.order.name, said)
		self.assertNotIn("give back", said)

	def test_the_shops_own_cancel_rings_nobody(self):
		with patch(BELL) as bell, acting_as("client_admin"):
			order_notice.tell_of_a_cancel(self.order.name)

		bell.assert_not_called()


class TestAnOrderPastItsLimit(IntegrationTestCase):
	def test_a_reason_given_twice_is_said_once(self):  # role-check: ok the order is the scenery
		order = make_test_sales_order()
		usage.note_exceeded_limits(order, ["ONCE has been used up.", "ONCE has been used up.", "Another."])

		note = frappe.db.get_value(
			"Comment", {"reference_name": order.name, "comment_type": "Comment"}, "content"
		)
		self.assertEqual((note.count("ONCE"), note.count("Another.")), (1, 1))
