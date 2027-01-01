# //// Neoffice — added file (no upstream equivalent): the refund window shows to the centime what the server pays back.
# The dashboard's refund window reads `refundable_amount`, and its button sends no amount: whatever the
# server works out is what goes back to the customer. These tests hold that amount to the centime for an
# order that has cents (26.90), so that neither the status nor the Payment Entry rounds it to 27.

import frappe
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.tests import IntegrationTestCase
from frappe.utils.data import flt

from commera.api.admin.refunds import get_sales_order_refund_status
from commera.orders.invoicing import create_sales_invoice  # //// Neoffice — moved by upstream
from commera.platform.roles import COMMERA_ADMIN
from commera.tests import test_order_refunds as refund_tests
from commera.tests.refund_support import create_refund_payment_entry
from commera.tests.test_admin_orders import make_test_sales_order

ORDER_TOTAL = 26.9
PART = 3.55


class TestRefundAmountWithCents(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		refund_tests.TestOrderRefunds.ensure_mode_of_payment()

	@classmethod
	def tearDownClass(cls):
		super().tearDownClass()
		# The Mode of Payment is created outside the per-test rollback, so it has to be swept up here.
		frappe.db.rollback()
		frappe.delete_doc("Mode of Payment", refund_tests.GATEWAY, ignore_missing=True, force=True)
		frappe.db.commit()  # nosemgrep: frappe-manual-commit

	def make_paid_order(self):
		sales_order = make_test_sales_order(order_type="Shopping Cart", submit=False)
		sales_order.items[0].update({"qty": 1, "rate": ORDER_TOTAL})
		sales_order.disable_rounded_total = 1
		sales_order.save()
		sales_order.submit()
		sales_order.db_set("custom_ecommerce_payment_mode", refund_tests.GATEWAY, update_modified=False)
		reference = f"zz_session_{frappe.generate_hash(length=10)}"
		create_sales_invoice(sales_order, refund_tests.GATEWAY, flt(sales_order.grand_total), reference)
		return sales_order.reload()

	def act_as_the_shop_admin(self):
		email = f"zz-refund-{frappe.scrub(COMMERA_ADMIN)}@example.com"
		create_user(email, COMMERA_ADMIN)
		frappe.set_user(email)
		self.addCleanup(frappe.set_user, "Administrator")

	def test_an_order_with_cents_is_refunded_to_the_centime(self):
		order = self.make_paid_order()
		# The case has cents: no tax and no rounding turns the total into a whole number.
		self.assertEqual(flt(order.grand_total), ORDER_TOTAL)
		self.act_as_the_shop_admin()

		status = get_sales_order_refund_status(order.name)
		refund = frappe.get_doc("Payment Entry", create_refund_payment_entry(order.name))

		self.assertEqual(status["refundable_amount"], ORDER_TOTAL)
		self.assertEqual(refund.payment_type, "Pay")
		self.assertEqual(refund.docstatus, 1)
		self.assertEqual(flt(refund.paid_amount, 2), ORDER_TOTAL)
		self.assertEqual(get_sales_order_refund_status(order.name)["refundable_amount"], 0)

	def test_a_part_refund_with_cents_leaves_the_exact_balance(self):
		order = self.make_paid_order()
		# The merchant's credit note first, then the merchant's refund (a full refund makes its own note).
		refund_tests.credit_part_of(order, PART)
		self.act_as_the_shop_admin()

		refund = frappe.get_doc("Payment Entry", create_refund_payment_entry(order.name, amount=PART))
		status = get_sales_order_refund_status(order.name)

		self.assertEqual(flt(refund.paid_amount, 2), PART)
		self.assertEqual(flt(status["amount_refunded"], 2), PART)
		self.assertEqual(flt(status["refundable_amount"], 2), flt(ORDER_TOTAL - PART, 2))
