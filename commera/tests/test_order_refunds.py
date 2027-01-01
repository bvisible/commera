# Copyright (c) 2026, company@bwhstudios.com and Contributors
# Refunds are the money path: these run the real capture chain (Sales Order -> Sales Invoice ->
# Payment Entry) rather than hand-building a Payment Entry, because the bug under test was that the
# refund lookup never matched what that chain actually writes.

from unittest.mock import Mock, patch

import frappe
from bwh_payments_core import testing  # //// Neoffice — a gateway that answers, for the provider's side
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from erpnext.accounts.party import get_party_account
from erpnext.accounts.utils import unlink_ref_doc_from_payment_entries
from filelock import FileLock  # //// Neoffice
from frappe.core.doctype.user_permission.test_user_permission import create_user  # //// Neoffice
from frappe.realtime import clear_realtime_log  # //// Neoffice
from frappe.tests import IntegrationTestCase
from frappe.utils.data import flt
from frappe.utils.file_lock import release_document_locks  # //// Neoffice

from commera import refunds  # //// Neoffice
from commera.api.admin.analytics import get_revenue_report
from commera.api.admin.customers import get_customers
from commera.api.admin.fulfilment import fulfil_items, mark_processing, record_payment  # //// Neoffice
from commera.api.admin.orders import (
	cancel_order,
	get_customer_summary,
	get_order,
	get_orders,
	read_paid_orders,
)
from commera.api.admin.refunds import create_order_refund, get_sales_order_refund_status
from commera.commera_b2b.customizations import SALES_ORDER_FIELD  # //// Neoffice
from commera.commera_payment_gateways.doctype.gateway_payment_request.gateway_payment_request import (
	GatewayPaymentRequest,
)
from commera.orders.invoicing import create_payment_entry, create_sales_invoice, read_order_invoices
from commera.orders.lifecycle import (
	read_order,  # //// Neoffice — upstream's api.admin.orders no longer re-exports it
)
from commera.orders.packages import log_fulfilment_event
from commera.orders.payments import OriginalPaymentEntry, describe_payment_state  # //// Neoffice
from commera.orders.refunds import (  # //// Neoffice — get_refund_status, submit_refund_payment_entry
	cancel_failed_refund_entries,
	cancel_shopper_order,
	get_order_payments,
	get_refund_status,
	submit_refund_payment_entry,  # see cancel_the_legacy_way
)
from commera.orders.status import update_sales_order_ecommerce_status  # //// Neoffice
from commera.orders.totals import get_rounded_or_grand_total
from commera.platform.compat import make_sales_invoice, make_sales_return  # //// Neoffice
from commera.platform.roles import COMMERA_ADMIN
from commera.sdk import STORE_ORDER_TYPE  # //// Neoffice
from commera.tests.test_admin_customers import make_customer, make_item, make_webshop_order
from commera.tests.test_admin_fulfilment import (
	SPLIT_OF_31,
	locking_reads_before_insert,
	make_order_totalling,
	record_queries,
)
from commera.tests.test_admin_orders import (
	COMPANY,
	ITEM_RATE,
	acting_as,  # //// Neoffice — the accountant's own acts, not Administrator's
	make_test_sales_order,
)
from commera.tests.test_order_access import make_staff_user
from commera.tests.test_return_credit_notes import (
	COD_CHARGE,
	SHIPPING,
	TAX_RATE,
	get_credit_notes,
	make_delivery_return,
	make_order,
	return_items,
	ship,
)
from commera.tests.test_server_cart import commit_on_other_connection

try:
	from erpnext.selling.doctype.sales_order.mapper import make_delivery_note
except ImportError:
	from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note

GATEWAY = "ZZ Refund Gateway"
CASH_ACCOUNT = "Cash - LSD"


def create_refund_payment_entry(order_id, amount=None, expected_version=None):
	return create_order_refund(order_id, amount=amount, expected_version=expected_version)["payment_entry"]


class TestOrderRefunds(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.ensure_mode_of_payment()

	@classmethod
	def tearDownClass(cls):
		super().tearDownClass()
		# The Mode of Payment is created outside the per-test rollback, so it has to be swept up here.
		frappe.db.rollback()
		frappe.delete_doc("Mode of Payment", GATEWAY, ignore_missing=True, force=True)
		frappe.db.commit()  # nosemgrep: frappe-manual-commit

	@classmethod
	def ensure_mode_of_payment(cls, name: str = GATEWAY):  # //// Neoffice — any gateway's name
		"""refund_on_payment_entry only mirrors a payout when the mode of payment is named after the gateway."""
		# //// Neoffice — `name` instead of the one gateway.
		if not frappe.db.exists("Mode of Payment", name):
			frappe.get_doc(
				{"doctype": "Mode of Payment", "mode_of_payment": name, "enabled": 1, "type": "Bank"}
			).insert(ignore_permissions=True)

		# get_default_bank_cash_account refuses to post a Payment Entry without this row.
		mode_of_payment = frappe.get_doc("Mode of Payment", name)  # //// Neoffice
		if not any(row.company == COMPANY for row in mode_of_payment.accounts):
			mode_of_payment.append("accounts", {"company": COMPANY, "default_account": CASH_ACCOUNT})
			mode_of_payment.save(ignore_permissions=True)
		frappe.db.commit()  # nosemgrep: frappe-manual-commit

	def make_paid_order(self, sales_order=None):
		"""An order billed and captured the way checkout does it, gateway session and all."""
		sales_order = sales_order or make_test_sales_order()
		sales_order.db_set("custom_ecommerce_payment_mode", GATEWAY, update_modified=False)
		self.gateway_reference = f"zz_session_{frappe.generate_hash(length=10)}"
		create_sales_invoice(sales_order, GATEWAY, flt(sales_order.grand_total), self.gateway_reference)
		return sales_order.reload()

	def make_cod_order(self):
		sales_order = make_test_sales_order()
		sales_order.db_set("custom_ecommerce_payment_mode", "COD", update_modified=False)
		return sales_order.reload()

	def test_a_prepaid_order_is_refundable(self):
		"""The regression: the capture is booked against the Sales Invoice, so a Payment Entry
		Reference lookup keyed on "Sales Order" found nothing and reported every order unrefundable."""
		sales_order = self.make_paid_order()

		self.assertEqual(
			frappe.get_all(
				"Payment Entry Reference",
				filters={"reference_doctype": "Sales Order", "reference_name": sales_order.name},
			),
			[],
			"the old lookup should still match nothing - that is the bug",
		)

		status = get_sales_order_refund_status(sales_order.name)

		self.assertTrue(status["can_refund"])
		self.assertIsNone(status["reason"])
		self.assertAlmostEqual(status["refundable_amount"], flt(sales_order.grand_total))
		self.assertEqual(status["currency"], sales_order.currency)

	def test_an_order_with_rounding_off_shows_and_refunds_its_grand_total(self):
		sales_order = make_test_sales_order(submit=False)
		sales_order.disable_rounded_total = 1
		sales_order.save()
		sales_order.submit()
		sales_order = self.make_paid_order(sales_order)
		order_row = frappe.db.get_value(
			"Sales Order",
			sales_order.name,
			["grand_total", "rounded_total", "disable_rounded_total"],
			as_dict=True,
		)

		status = get_sales_order_refund_status(sales_order.name)

		self.assertEqual(flt(sales_order.rounded_total), 0)
		self.assertTrue(status["can_refund"])
		self.assertAlmostEqual(status["refundable_amount"], flt(sales_order.grand_total))
		self.assertAlmostEqual(get_rounded_or_grand_total(order_row), flt(sales_order.grand_total))

	def test_the_capture_is_found_through_the_sales_invoice(self):
		sales_order = self.make_paid_order()

		payments = get_order_payments(sales_order.name)

		self.assertEqual(len(payments), 1)
		self.assertEqual(payments[0].reference_no, self.gateway_reference)
		self.assertEqual(payments[0].mode_of_payment, GATEWAY)

	def test_a_cod_order_reports_a_reason_instead_of_raising(self):
		sales_order = self.make_cod_order()

		status = get_sales_order_refund_status(sales_order.name)

		self.assertFalse(status["can_refund"])
		self.assertIn("delivery", status["reason"].lower())
		self.assertEqual(status["refundable_amount"], 0.0)

	def test_an_unpaid_order_reports_a_reason_instead_of_raising(self):
		sales_order = make_test_sales_order()
		sales_order.db_set("custom_ecommerce_payment_mode", GATEWAY, update_modified=False)

		status = get_sales_order_refund_status(sales_order.name)

		self.assertFalse(status["can_refund"])
		self.assertIn("no payment", status["reason"].lower())

	def act_as(self, role: str):
		email = f"zz-refund-{frappe.scrub(role)}@example.com"
		# //// Neoffice — who acted before (a shopper) may not make the account
		frappe.set_user("Administrator")
		create_user(email, role)
		frappe.set_user(email)
		self.addCleanup(frappe.set_user, "Administrator")

	# //// Neoffice — the shop's cancel button belongs to the shopper who placed the order.
	def act_as_shopper_of(self, *orders):
		shopper = create_user("zz-refund-shopper@example.com", "Customer").name
		for order in orders:
			values = {"owner": shopper, "order_type": STORE_ORDER_TYPE}  # //// Neoffice — a shop order
			order.db_set(values, update_modified=False)
		frappe.set_user(shopper)
		self.addCleanup(frappe.set_user, "Administrator")

	# //// Neoffice — a cancel pays out only what a provider gave back. Money nobody has sent back (a transfer, a payment
	# recorded by hand) stays the order's: the merchant gives it back once it is sent, which is what this does.
	def cancel_and_give_back(self, order):
		shopper = frappe.session.user
		cancel_shopper_order(order.name)
		frappe.set_user("Administrator")
		self.act_as(COMMERA_ADMIN)
		# //// Neoffice — a cancel gives back the money of one receipt; the merchant gives back the others one by one.
		for _attempt in range(4):
			if not get_sales_order_refund_status(order.name)["can_refund"]:
				break
			create_refund_payment_entry(order.name)
		frappe.set_user(shopper)

	# //// Neoffice — writing an order was enough to pay its money back.
	def test_writing_an_order_is_not_enough_to_refund_it(self):
		sales_order = self.make_paid_order()
		self.act_as("Sales User")
		self.assertTrue(frappe.has_permission("Sales Order", ptype="write", doc=sales_order.name))

		with self.assertRaises(frappe.PermissionError):
			create_refund_payment_entry(sales_order.name)

		refunds = {"payment_type": "Pay", "reference_no": self.gateway_reference, "docstatus": 1}
		self.assertFalse(frappe.db.exists("Payment Entry", refunds))

	# //// Neoffice
	def test_the_shop_admin_refunds_as_it_records_payments(self):
		sales_order = self.make_paid_order()
		self.act_as(COMMERA_ADMIN)

		entry = create_refund_payment_entry(sales_order.name)

		self.assertEqual(frappe.db.get_value("Payment Entry", entry, "docstatus"), 1)

	def test_receipt_determines_whether_refunding_moves_money(self):
		order = self.make_paid_order()
		offline = get_sales_order_refund_status(order.name)
		self.assertTrue(offline["manual"])
		request = self.make_refund_request(order, refunded=0)
		request.db_set({"status": "Paid", "currency_code": order.currency})
		order.db_set("custom_ecommerce_payment_mode", "COD")
		online = get_sales_order_refund_status(order.name)
		self.assertFalse(online["manual"])
		self.assertNotEqual(offline["version"], online["version"])

	def test_mpesa_requires_manual_payout_and_blocks_shopper_cancellation(self):
		from commera.commera_payment_gateways.doctype.gateway_payment_request.test_gateway_payment_request import (
			TestMpesaPaymentRequest,
		)

		TestMpesaPaymentRequest.configure_mpesa(self)
		self.addCleanup(frappe.clear_document_cache, "Mpesa Gateway Settings", "Mpesa Gateway Settings")
		self.addCleanup(frappe.clear_document_cache, "Payment Gateway Profile", "M-Pesa")
		order = self.make_paid_order()
		order.db_set("custom_ecommerce_payment_mode", "M-Pesa")
		self.assertTrue(get_sales_order_refund_status(order.name)["manual"])
		with self.assertRaisesRegex(frappe.ValidationError, "manual refund"):
			cancel_shopper_order(order.name)
		self.assertEqual(order.reload().docstatus, 1)
		self.assertFalse(self.refunds_for(order))

	def test_a_reviewed_refund_cannot_move_to_a_different_balance(self):
		order = self.make_paid_order()
		credit_part_of(order, 10)  # //// Neoffice — a part goes back against the merchant's credit note
		review = get_sales_order_refund_status(order.name)
		create_refund_payment_entry(order.name, 10, expected_version=review["version"])
		with self.assertRaisesRegex(frappe.ValidationError, "refund has changed"):
			create_refund_payment_entry(order.name, 10, expected_version=review["version"])
		self.assertEqual(get_sales_order_refund_status(order.name)["amount_refunded"], 10)

	def test_a_full_refund_creates_a_matching_pay_payment_entry(self):
		sales_order = self.make_paid_order()

		refund = frappe.get_doc("Payment Entry", create_refund_payment_entry(sales_order.name))

		self.assertEqual(refund.payment_type, "Pay")
		self.assertEqual(refund.docstatus, 1)
		self.assertAlmostEqual(flt(refund.paid_amount), flt(sales_order.grand_total))
		# Both are load-bearing for refund_on_payment_entry, which will not mirror the
		# payout to the gateway unless the reference_no and the mode of payment both match.
		self.assertEqual(refund.reference_no, self.gateway_reference)
		self.assertEqual(refund.mode_of_payment, GATEWAY)

	def test_refund_totals_keep_three_decimal_order_currency_amounts(self):
		order = self.make_paid_order(make_order_totalling(31))
		# //// Neoffice — a part of the money goes back against a credit note
		refund = refund_part(order, 1)
		frappe.db.set_value("Payment Entry", refund, {"paid_amount": 1.001, "base_paid_amount": 1.001})
		get_precision = frappe.get_precision

		def order_precision(doctype, fieldname, currency=None, doc=None):
			if doctype == "Sales Order" and fieldname == "grand_total" and currency == order.currency:
				return 3
			if doctype == "Payment Entry" and fieldname == "paid_amount" and currency is None:
				return 2
			return get_precision(doctype, fieldname, currency, doc)

		with patch("frappe.get_precision", side_effect=order_precision):
			self.assertEqual(get_sales_order_refund_status(order.name)["refundable_amount"], 29.999)
			self.assertEqual(read_paid_orders([order.name])[order.name].refunded, 1.001)

	def test_a_gateway_reservation_limits_the_staff_refund_before_submit(self):
		order = self.make_paid_order(make_order_totalling(31))
		request = self.make_refund_request(order, refunded=3)
		frappe.get_doc(
			{
				"doctype": "Gateway Refund",
				"name": frappe.generate_hash(length=12),
				"payment_request": request.name,
				"status": "Pending",
				"amount": 10,
			}
		).db_insert()

		self.assertEqual(get_sales_order_refund_status(order.name)["refundable_amount"], 18)
		with self.assertRaisesRegex(frappe.ValidationError, "refund is pending"):
			cancel_shopper_order(order.name)
		self.assertEqual(order.reload().docstatus, 1)
		# //// Neoffice — a refund never answered stops Refund, where upstream takes up to what is left (18).
		with self.assertRaisesRegex(frappe.ValidationError, "no clear answer"):
			create_refund_payment_entry(order.name, 18)
		self.assertEqual(self.refunds_for(order), [])

	def make_refund_request(self, order, refunded, amount=None):
		request = frappe.get_doc(
			{
				"doctype": "Gateway Payment Request",
				"name": frappe.generate_hash(length=12),
				"ref_doctype": "Sales Order",
				"ref_docname": order.name,
				"order_ref": self.gateway_reference,
				"gateway": GATEWAY,
				"amount": order.grand_total if amount is None else amount,
				"refund_amount": refunded,
			}
		)
		request.db_insert()
		return request

	def test_gateway_settlement_allows_cancellation_without_another_refund(self):
		order = self.make_paid_order(make_order_totalling(31))
		self.make_refund_request(order, refunded=31)

		status = get_sales_order_refund_status(order.name)
		self.assertFalse(status["can_refund"])
		self.assertEqual(status["amount_refunded"], 31)
		rows = get_orders(conditions=[["customer", "=", order.customer]])["orders"]
		row = next(row for row in rows if row["name"] == order.name)
		self.assertEqual(
			(row["payment_state"]["key"], get_order(order.name)["payment_state"]["key"]),
			("refunded", "refunded"),
		)
		cancel_shopper_order(order.name)
		# //// Neoffice — an invoiced order is closed by a credit note, never cancelled: upstream cancels its invoice.
		self.assertEqual(
			frappe.db.get_value("Sales Order", order.name, ["docstatus", "status"]), (1, "Closed")
		)
		self.assertEqual(self.refunds_for(order), [])

	def test_mixed_payments_cancel_once_one_receipt_covers_the_balance(self):
		order = make_order_totalling(100)
		order.db_set("custom_ecommerce_payment_mode", GATEWAY, update_modified=False)
		self.gateway_reference = f"zz_session_{frappe.generate_hash(length=10)}"
		invoice = create_sales_invoice(order, GATEWAY, 60, self.gateway_reference)
		create_payment_entry(invoice, "Cash", 40, f"manual-{self.gateway_reference}")
		request = self.make_refund_request(order, refunded=0, amount=60)

		# //// Neoffice — upstream refuses this cancel when no single receipt covers the balance. Here the provider gives
		# back its share and the rest, which the cash receipt covers, stays the order's money for the merchant to give back.
		request.db_set("refund_amount", 60)
		# //// Neoffice — the order is closed by a credit note, and the merchant gives the cash back.
		self.cancel_and_give_back(order)
		self.assertEqual(
			frappe.db.get_value("Sales Order", order.name, ["docstatus", "status"]), (1, "Closed")
		)
		self.assertEqual([flt(refund.paid_amount) for refund in self.refunds_for(order)], [40])

	def test_an_offline_refund_of_a_gateway_payment_limits_the_gateway_refund(self):
		order = self.make_paid_order(make_order_totalling(100))
		self.make_refund_request(order, refunded=0)
		# //// Neoffice — a part of the money goes back against a credit note
		refund = refund_part(order, 60)
		frappe.db.set_value("Payment Entry", refund, "mode_of_payment", "Wire Transfer")

		self.assertEqual(get_sales_order_refund_status(order.name)["refundable_amount"], 40)

	def test_a_migrated_gateway_refund_is_not_counted_again_as_offline(self):
		order = self.make_paid_order(make_order_totalling(100))
		request = self.make_refund_request(order, refunded=0)
		# //// Neoffice — a part of the money goes back against a credit note
		refund = refund_part(order, 60)
		request.db_set({"refund_amount": 60, "refund_payment_entries": refund})
		frappe.get_doc(
			{
				"doctype": "Gateway Refund",
				"name": frappe.generate_hash(length=12),
				"payment_request": request.name,
				"status": "Processed",
				"amount": 60,
			}
		).db_insert()
		self.assertEqual(get_sales_order_refund_status(order.name)["refundable_amount"], 40)

		# An amended payout still resolves to the entry the request recorded.
		original = frappe.get_doc("Payment Entry", refund)
		original.cancel()
		amended = frappe.copy_doc(original)
		amended.update({"amended_from": original.name, "docstatus": 0})
		amended.insert(ignore_permissions=True)
		amended.submit()
		self.assertEqual(get_sales_order_refund_status(order.name)["refundable_amount"], 40)

	def test_a_twice_amended_refund_resolves_to_its_original_and_the_lists_load(self):
		order = self.make_paid_order(make_order_totalling(100))
		self.make_refund_request(order, refunded=0)
		original = refund_part(order, 60)  # //// Neoffice — a part goes back against a credit note
		payout = frappe.get_doc("Payment Entry", original)
		for _attempt in range(2):
			payout.cancel()
			amendment = frappe.copy_doc(payout)
			amendment.update({"amended_from": payout.name, "docstatus": 0})
			amendment.insert(ignore_permissions=True)
			amendment.submit()
			payout = amendment

		payment = frappe.qb.DocType("Payment Entry")
		resolved = (
			frappe.qb.from_(payment)
			.select(OriginalPaymentEntry(payment))
			.where(payment.name == payout.name)
			.run(pluck=True)
		)
		self.assertEqual(resolved, [original])

		orders = {row["name"]: row for row in get_orders(search=order.name)["orders"]}
		self.assertIn(order.name, orders)
		customers = {row["id"]: row for row in get_customers(search=order.customer)["customers"]}
		self.assertIn(order.customer, customers)
		self.assertTrue(get_revenue_report(days=7))
		self.assertEqual(read_paid_orders([order.name])[order.name].refunded, 60)

	def test_the_order_list_leaves_out_a_gateway_refund_the_user_cannot_read(self):
		order = self.make_paid_order(make_order_totalling(100))
		request = self.make_refund_request(order, refunded=0)
		# //// Neoffice — a part of the money goes back against a credit note
		refund = refund_part(order, 60)
		request.db_set("refund_amount", 60)
		frappe.get_doc(
			{
				"doctype": "Gateway Refund",
				"name": frappe.generate_hash(length=12),
				"payment_request": request.name,
				"payment_entry": refund,
				"status": "Processed",
				"amount": 60,
			}
		).db_insert()
		receipt = get_order_payments(order.name)[0]
		user = make_staff_user(COMMERA_ADMIN)
		frappe.get_doc(
			{"doctype": "User Permission", "user": user, "allow": "Payment Entry", "for_value": receipt.name}
		).insert(ignore_permissions=True)
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user(user)
		detail = get_order(order.name)
		rows = get_orders(conditions=[["customer", "=", order.customer]])["orders"]
		listed = next(row for row in rows if row["name"] == order.name)
		self.assertEqual(detail["refunded_amount"], 0)
		self.assertEqual(detail["payment_state"]["key"], "paid")
		self.assertEqual(listed["payment_state"]["key"], "paid")
		self.assertEqual(get_sales_order_refund_status(order.name)["amount_refunded"], 0)

	def test_an_unmarked_payout_is_shared_across_receipts_with_the_same_reference(self):
		customer, item = make_customer(), make_item()
		orders = [
			make_webshop_order(customer, item, rate=100, submit=True, payment_mode="Cash") for _ in range(2)
		]
		reference = frappe.generate_hash(length=12)
		for order in orders:
			create_sales_invoice(order, "Cash", 100, reference)
		payout = create_refund_payment_entry(orders[0].name, 100)
		frappe.db.set_value("Payment Entry", payout, "remarks", "Offline payout")
		# //// Neoffice — the first one closed once refunded: a closed order offers what its credit notes owe, nothing here
		for order, refundable in zip(orders, (0, 50), strict=True):
			status = get_sales_order_refund_status(order.name)
			self.assertEqual((status["amount_refunded"], status["refundable_amount"]), (50, refundable))
			self.assertEqual(get_order(order.name)["refunded_amount"], 50)
		self.assertEqual(get_customer_summary(customer)["spent"], 100)
		self.assertEqual(get_customer_summary(customer)["refunded_orders"], 0)
		frappe.db.set_value("Payment Entry", payout, "remarks", f"Refund for Sales Order {orders[0].name}")
		self.assertEqual(get_order(orders[0].name)["refunded_amount"], 100)
		self.assertEqual(get_order(orders[1].name)["refunded_amount"], 0)
		self.assertEqual(get_customer_summary(customer)["refunded_orders"], 1)
		frappe.db.set_value("Payment Entry", payout, "remarks", "Offline payout")
		frappe.get_doc("Sales Order", orders[0].name).update_status("Draft")
		cancel_shopper_order(orders[0].name)
		# //// Neoffice — a cancel gives back what the order's credit notes owe: its note is paid already, so the
		# 50 that the shared payout left on this order is not paid out a second time.
		self.assertCountEqual([row.paid_amount for row in self.refunds_for(orders[0])], [100])

	def test_cancellation_reverses_the_receipt_currency_amount(self):
		frappe.db.set_single_value(
			"Accounts Settings", "allow_multi_currency_invoices_against_single_party_account", 1
		)
		order = make_test_sales_order(order_type="Shopping Cart", submit=False)
		order.currency = "USD"
		order.conversion_rate = 0.8
		order.items[0].update({"qty": 1, "rate": 100})
		order.save()
		order.submit()
		self.make_paid_order(order)
		request = self.make_refund_request(order, refunded=0)
		request.db_set({"status": "Paid", "currency_code": order.currency})
		self.assertEqual(get_sales_order_refund_status(order.name)["refundable_amount"], 100)
		# //// Neoffice — the provider is asked first, in the order's currency; the books then pay out their own.
		refund_call = "bwh_payments_core.engine.payment_request.GatewayPaymentRequestMixin.create_refund"
		with patch(refund_call, return_value=Mock(status="Processed")) as asked:
			cancel_shopper_order(order.name)
		# //// Neoffice — the provider is asked first, for the whole 100; the order ends Closed (a credit note, never a
		# cancel) and the payout is booked at once, where upstream booked it first and mirrored it to the provider.
		self.assertEqual(asked.call_args.args, (100,))
		self.assertEqual(
			frappe.db.get_value("Sales Order", order.name, ["docstatus", "status"]), (1, "Closed")
		)
		# The provider paid, so the payout is booked at once, in the books' currency.
		self.assertEqual([row.paid_amount for row in self.refunds_for(order)], [80])

	def make_foreign_currency_capture(self):
		order = self.make_paid_order(make_order_totalling(100))
		receipt = frappe.get_doc("Payment Entry", get_order_payments(order.name)[0].name)
		invoice = frappe.get_doc("Sales Invoice", receipt.references[0].reference_name)
		# Keep the fixture's ledger in INR and model a USD order and capture booked at different rates.
		order.db_set({"currency": "USD", "conversion_rate": 1.2})
		invoice.db_set({"currency": "USD", "party_account_currency": "USD", "conversion_rate": 1.2})
		receipt.db_set(
			{
				"paid_from_account_currency": "USD",
				"paid_to_account_currency": "USD",
				"source_exchange_rate": 1.1,
				"target_exchange_rate": 1.1,
				"base_paid_amount": 110,
			}
		)
		request = self.make_refund_request(order, refunded=0)
		request.db_set({"status": "Paid", "currency_code": "USD"})
		return order, receipt, request

	def test_cancel_can_refund_the_full_native_receipt_after_an_exchange_rate_change(self):
		order, receipt, _ = self.make_foreign_currency_capture()
		self.assertEqual(get_sales_order_refund_status(order.name)["refundable_amount"], 100)
		# The synthetic currency metadata sits over an INR ledger, so verify the planned payout.
		# //// Neoffice — the provider's answer and the credit note are stood in for: the plan is what is under test.
		with (
			patch("commera.refunds.ask_the_provider", return_value=Mock(status="Processed")),
			patch("commera.refunds.credit_the_rest"),
			patch("commera.orders.refunds.submit_refund_payment_entry") as submit,
		):
			cancel_shopper_order(order.name)
		name, capture, amount = submit.call_args.args
		self.assertEqual((name, capture.name, amount), (order.name, receipt.name, 100))

	def test_processed_gateway_refund_uses_its_native_amount_to_dedupe_a_payout(self):
		order, receipt, request = self.make_foreign_currency_capture()
		# At capture the gateway USD rate was 1.20. The independently booked payout used 1.10.
		receipt.db_set({"base_paid_amount": 120, "source_exchange_rate": 1.2, "target_exchange_rate": 1.2})
		order.db_set("conversion_rate", 1.3)
		# //// Neoffice — a payout as the desk books it: no credit note, and the provider's answer is its own.
		payout = self.bare_payout(order, receipt, 50)
		frappe.db.set_value(
			"Payment Entry",
			payout,
			{"paid_from_account_currency": "USD", "source_exchange_rate": 1.1, "base_paid_amount": 55},
		)
		request.db_set("refund_amount", 50)
		frappe.get_doc(
			{
				"doctype": "Gateway Refund",
				"payment_request": request.name,
				"payment_entry": payout,
				"amount": 50,
				"status": "Processed",
			}
		).db_insert()
		self.assertEqual(get_sales_order_refund_status(order.name)["amount_refunded"], 50)
		self.assertEqual(get_order(order.name)["refunded_amount"], 50)
		self.assertEqual(get_customer_summary(order.customer)["spent"], 65)

		request.db_set("refund_amount", 60)
		self.assertEqual(get_sales_order_refund_status(order.name)["amount_refunded"], 60)
		self.assertEqual(get_order(order.name)["refunded_amount"], 60)
		self.assertEqual(get_customer_summary(order.customer)["spent"], 53)

	def test_order_detail_uses_the_same_receipt_scope_for_the_timeline_badge_and_balance(self):
		order, receipt, _ = self.make_foreign_currency_capture()
		visible_order = self.make_paid_order(make_order_totalling(100))
		visible_receipt = get_order_payments(visible_order.name)[0]
		user = make_staff_user(COMMERA_ADMIN)
		frappe.get_doc(
			{
				"doctype": "User Permission",
				"user": user,
				"allow": "Payment Entry",
				"for_value": visible_receipt.name,
			}
		).insert(ignore_permissions=True)
		log_fulfilment_event(order.name, "100 received · private method", "lucide-banknote", tone="green")
		self.assertEqual(get_order(order.name)["payments"][0]["id"], receipt.name)
		with self.set_user(user):
			detail = get_order(order.name)
		self.assertEqual(detail["payments"], [])
		self.assertEqual(detail["payment_state"]["key"], "pending")
		self.assertEqual((detail["paid_amount"], detail["amount_due"]), (0, 100))
		self.assertFalse(any(event.get("icon") == "lucide-banknote" for event in detail["fulfilment_events"]))

	def test_gateway_dashboard_refund_uses_the_matching_mode_in_a_shared_reference(self):
		order = make_order_totalling(100)
		self.gateway_reference = frappe.generate_hash(length=12)
		invoice = create_sales_invoice(order, "Cash", 40, self.gateway_reference)
		gateway_receipt = create_payment_entry(invoice, GATEWAY, 60, self.gateway_reference)
		self.make_refund_request(order, refunded=60, amount=60)
		status = get_sales_order_refund_status(order.name)
		self.assertEqual((status["amount_refunded"], status["refundable_amount"]), (60, 40))
		self.assertEqual(get_order(order.name)["refunded_amount"], 60)
		self.assertEqual(get_customer_summary(order.customer)["spent"], 40)
		gateway_receipt.db_set("creation", frappe.utils.add_days(gateway_receipt.posting_date, -1))
		payout = create_refund_payment_entry(order.name)
		self.assertEqual(frappe.db.get_value("Payment Entry", payout, "mode_of_payment"), "Cash")

	def test_refund_retries_if_a_receipt_was_missing_from_gateway_discovery(self):
		order, sibling, receipt = self.make_shared_receipt()
		request = self.make_refund_request(sibling, refunded=0, amount=1000)
		frappe.get_doc(
			{
				"doctype": "Gateway Refund",
				"name": frappe.generate_hash(length=12),
				"payment_request": request.name,
				"status": "Failed",  # //// Neoffice — a pending one stops this order before the race is met
				"amount": 975,
			}
		).db_insert()
		if frappe.db.db_type == "mariadb":
			setting = frappe.db.sql("SHOW SESSION VARIABLES LIKE 'innodb_snapshot_isolation'")
			if setting and setting[0][1] == "OFF":
				frappe.db.sql("SET SESSION innodb_snapshot_isolation = ON")
				self.addCleanup(frappe.db.sql, "SET SESSION innodb_snapshot_isolation = OFF")
		with (
			patch("commera.orders.refunds.get_order_payments", return_value=[]),
			self.assertRaisesRegex(frappe.ValidationError, "Payments changed"),
		):
			create_refund_payment_entry(order.name, 10)
		self.assertEqual(get_order_payments(order.name)[0].name, receipt.name)
		self.assertEqual(self.refunds_for(order), [])
		self.assertTrue(frappe.db.exists("Gateway Payment Request", request.name))

	def test_customer_figures_ignore_a_failed_gateway_payout(self):
		from commera.api.admin.analytics import get_refund_totals_by_order

		order = self.make_paid_order(make_order_totalling(100))
		request = self.make_refund_request(order, refunded=0)
		before = get_customer_summary(order.customer)
		refund = create_refund_payment_entry(order.name, 100)
		frappe.get_doc(
			{
				"doctype": "Gateway Refund",
				"name": frappe.generate_hash(length=12),
				"payment_request": request.name,
				"payment_entry": refund,
				"status": "Failed",
				"amount": 100,
			}
		).db_insert()

		self.assertEqual(get_customer_summary(order.customer), before)
		self.assertEqual(get_refund_totals_by_order([order.name]).get(order.name, 0), 0)
		self.assertEqual(read_paid_orders([order.name])[order.name].refunded, 0)

	def test_a_failed_payout_re_recorded_as_a_bank_transfer_counts_as_paid(self):
		order = self.make_paid_order(make_order_totalling(100))
		request = self.make_refund_request(order, refunded=0)
		# //// Neoffice — one credit note for both parts, which are paid out of it one after the other.
		credit_part_of(order, flt(order.grand_total))
		failed = frappe.get_doc("Payment Entry", create_refund_payment_entry(order.name, 60))
		frappe.get_doc(
			{
				"doctype": "Gateway Refund",
				"name": frappe.generate_hash(length=12),
				"payment_request": request.name,
				"payment_entry": failed.name,
				"status": "Failed",
				"amount": 60,
			}
		).db_insert()
		failed.cancel()
		transfer = frappe.copy_doc(failed)
		transfer.update({"amended_from": failed.name, "docstatus": 0, "mode_of_payment": "Wire Transfer"})
		transfer.insert(ignore_permissions=True)
		transfer.submit()

		self.assertEqual(get_sales_order_refund_status(order.name)["refundable_amount"], 40)
		create_refund_payment_entry(order.name, 40)
		self.assertEqual(frappe.db.get_value("Payment Entry", transfer.name, "docstatus"), 1)

	def test_receipts_sharing_a_reference_refund_as_one_balance(self):
		order = make_order_totalling(100)
		reference = f"manual-{frappe.generate_hash(length=10)}"
		invoice = create_sales_invoice(order, "Cash", 60, reference)
		create_payment_entry(invoice, "Cash", 40, reference)
		# //// Neoffice — a part of the money goes back against a credit note
		refund = refund_part(order, 60)
		# A refund paid back by another mode still counts against the same receipts.
		frappe.db.set_value("Payment Entry", refund, "mode_of_payment", "Wire Transfer")

		self.assertEqual(get_sales_order_refund_status(order.name)["refundable_amount"], 40)
		# //// Neoffice — a price given back on the only unit leaves no quantity to credit the rest with: the cancel is
		# refused and the shop finishes the credit (refunds.require_whole_credit), where upstream cancels the invoice.
		with self.assertRaisesRegex(frappe.ValidationError, "take back its quantities"):
			cancel_shopper_order(order.name)
		self.assertEqual(frappe.db.get_value("Sales Order", order.name, "docstatus"), 1)

	# //// Neoffice — upstream's test_cancellation_refuses_a_shared_invoice_before_touching_payments is gone: a shared one
	# is credited for its own share, see test_an_invoice_for_two_orders_credits_only_the_cancelled_one.

	def test_a_refund_reports_it(self):
		sales_order = self.make_paid_order()
		with patch("commera.orders.refunds.telemetry.capture") as capture:
			create_refund_payment_entry(sales_order.name)

		capture.assert_called_once_with("refund_issued")

	def test_a_refused_refund_reports_nothing(self):
		sales_order = self.make_paid_order()
		with (
			patch("commera.orders.refunds.telemetry.capture") as capture,
			self.assertRaises(frappe.ValidationError),
		):
			create_refund_payment_entry(sales_order.name, amount=flt(sales_order.grand_total) + 0.01)

		capture.assert_not_called()

	def test_refunding_more_than_was_paid_is_refused(self):
		sales_order = self.make_paid_order()

		with self.assertRaises(frappe.ValidationError):
			create_refund_payment_entry(sales_order.name, amount=flt(sales_order.grand_total) + 0.01)

	# //// Neoffice — goods whose money went back in full do not leave the shop.
	def test_an_order_refunded_in_full_is_not_shipped(self):
		sales_order = self.make_paid_order()
		self.act_as(COMMERA_ADMIN)
		create_refund_payment_entry(sales_order.name)

		with self.assertRaisesRegex(frappe.ValidationError, "refunded in full"):
			fulfil_items(sales_order.name)

	# //// Neoffice — a refund made at the desk carries the bank's reference, and counts all the same.
	def test_an_order_refunded_at_the_desk_is_not_shipped(self):
		sales_order = self.make_paid_order()
		note = make_sales_return(invoice_of(sales_order))
		note.insert(ignore_permissions=True)
		note.submit()
		self.refund_at_the_desk(note.name)
		self.act_as(COMMERA_ADMIN)

		with self.assertRaisesRegex(frappe.ValidationError, "refunded in full"):
			fulfil_items(sales_order.name)

	# //// Neoffice — the other order of a shared transfer gave its own money back, not this one's.
	def test_the_other_order_of_a_shared_transfer_is_still_shipped(self):
		first = make_test_sales_order()
		second = self.second_order_of(first)
		for order in (first, second):
			order.db_set("custom_ecommerce_payment_mode", "Transfer Before Shipping", update_modified=False)
		self.pay_orders_by_bank([first, second])
		self.act_as_shopper_of(second)
		cancel_shopper_order(second.name)
		self.act_as(COMMERA_ADMIN)

		self.assertTrue(fulfil_items(first.name)["delivery_note"])

	# //// Neoffice — one invoice bills two orders: the other one's lines say nothing about this one.
	def test_an_order_refunded_in_full_out_of_a_shared_invoice_is_not_shipped(self):
		first = make_test_sales_order()
		second = self.second_order_of(first)
		invoice = make_sales_invoice(first.name, ignore_permissions=True)
		invoice = make_sales_invoice(second.name, target_doc=invoice, ignore_permissions=True)
		invoice.insert(ignore_permissions=True)
		invoice.submit()
		self.pay_by_bank([invoice])
		first.db_set("custom_ecommerce_payment_mode", "Transfer Before Shipping", update_modified=False)
		self.act_as(COMMERA_ADMIN)
		create_refund_payment_entry(first.name)

		with self.assertRaisesRegex(frappe.ValidationError, "refunded in full"):
			fulfil_items(first.name)

	def test_a_foreign_order_refunded_in_full_is_not_shipped(self):
		frappe.db.set_single_value(
			"Accounts Settings", "allow_multi_currency_invoices_against_single_party_account", 1
		)
		sales_order = make_test_sales_order(submit=False)
		sales_order.currency, sales_order.conversion_rate = "EUR", 0.9
		sales_order.save(ignore_permissions=True)
		sales_order.submit()
		sales_order = self.make_paid_order(sales_order)
		self.act_as(COMMERA_ADMIN)
		create_refund_payment_entry(sales_order.name)

		with self.assertRaisesRegex(frappe.ValidationError, "refunded in full"):
			fulfil_items(sales_order.name)

	def test_a_second_refund_after_a_full_refund_is_refused(self):
		sales_order = self.make_paid_order()
		create_refund_payment_entry(sales_order.name)

		status = get_sales_order_refund_status(sales_order.name)
		self.assertFalse(status["can_refund"])
		self.assertIn("already", status["reason"].lower())

		with self.assertRaises(frappe.ValidationError):
			create_refund_payment_entry(sales_order.name)

	# //// Neoffice — a part of the money goes back against the merchant's credit note, never on its own.
	def test_a_partial_refund_pays_the_credit_note_and_leaves_the_balance(self):
		sales_order = self.make_paid_order()
		grand_total = flt(sales_order.grand_total)
		# //// Neoffice — the merchant's credit note first, then the merchant's refund.
		note = credit_part_of(sales_order, grand_total / 2)
		self.act_as(COMMERA_ADMIN)

		# //// Neoffice
		entry = frappe.get_doc(
			"Payment Entry", create_refund_payment_entry(sales_order.name, amount=grand_total / 2)
		)

		# //// Neoffice — it pays that note and nothing else.
		self.assertEqual([row.reference_name for row in entry.references], [note])
		self.assertEqual(frappe.db.get_value("Sales Invoice", note, "outstanding_amount"), 0)
		status = get_sales_order_refund_status(sales_order.name)
		self.assertTrue(status["can_refund"])
		self.assertAlmostEqual(status["refundable_amount"], grand_total / 2)
		self.assertAlmostEqual(status["amount_refunded"], grand_total / 2)

	# //// Neoffice
	def test_a_partial_refund_needs_the_credit_note_first(self):
		sales_order = self.make_paid_order()
		self.act_as(COMMERA_ADMIN)

		with self.assertRaisesRegex(frappe.ValidationError, "credit note"):
			create_refund_payment_entry(sales_order.name, amount=flt(sales_order.grand_total) / 2)

		self.assertEqual(self.refunds_for(sales_order), [])

	# //// Neoffice
	def test_a_full_refund_makes_the_credit_note_itself(self):
		sales_order = self.make_paid_order()
		invoice = invoice_of(sales_order)
		self.act_as(COMMERA_ADMIN)

		entry = frappe.get_doc("Payment Entry", create_refund_payment_entry(sales_order.name))

		notes = self.credit_notes_of(invoice)
		self.assertEqual(len(notes), 1)
		self.assertAlmostEqual(flt(notes[0].grand_total), -flt(sales_order.grand_total))
		self.assertEqual([row.reference_name for row in entry.references], [notes[0].name])
		self.assertEqual(flt(notes[0].outstanding_amount), 0)
		self.assertEqual(flt(frappe.db.get_value("Sales Invoice", invoice, "outstanding_amount")), 0)

	# //// Neoffice — what came in bounds what may go back, whatever the order is worth.
	def test_the_money_received_bounds_the_refund(self):
		sales_order = make_test_sales_order()
		sales_order.db_set("custom_ecommerce_payment_mode", GATEWAY, update_modified=False)
		half = flt(sales_order.grand_total) / 2
		create_sales_invoice(sales_order, GATEWAY, half, f"zz_part_{frappe.generate_hash(length=10)}")
		self.act_as(COMMERA_ADMIN)

		status = get_sales_order_refund_status(sales_order.name)

		self.assertAlmostEqual(status["refundable_amount"], half)
		with self.assertRaisesRegex(frappe.ValidationError, "must be between"):
			create_refund_payment_entry(sales_order.name, amount=half + 1)

	def credit_notes_of(self, invoice: str) -> list:  # //// Neoffice
		return frappe.get_all(
			"Sales Invoice",
			filters={"return_against": invoice, "docstatus": 1},
			fields=["name", "grand_total", "outstanding_amount"],
		)

	def make_gateway_order(self, sales_order=None):  # //// Neoffice
		"""Paid through a gateway that answers: its request is what the money goes back through."""
		self.ensure_mode_of_payment(testing.TEST_GATEWAY)
		testing.configure_test_gateway()
		testing.reset()
		sales_order = sales_order or make_test_sales_order()  # //// Neoffice
		reference = frappe.get_doc({"doctype": "ToDo", "description": "refund test"}).insert()
		request = frappe.get_doc(
			{
				"doctype": "Gateway Payment Request",
				"gateway": testing.TEST_GATEWAY,
				"amount": flt(sales_order.grand_total),
				"currency_code": sales_order.currency,
				"ref_doctype": "ToDo",
				"ref_docname": reference.name,
			}
		).insert(ignore_permissions=True)
		testing.pay(request.name)
		# //// Neoffice — as checkout leaves it once the order is placed: the request names it (doc_events/payment_request.py).
		request.reload().db_set(
			{"ref_doctype": "Sales Order", "ref_docname": sales_order.name}, update_modified=False
		)
		sales_order.db_set("custom_ecommerce_payment_mode", testing.TEST_GATEWAY, update_modified=False)
		create_sales_invoice(
			sales_order, testing.TEST_GATEWAY, flt(sales_order.grand_total), request.order_ref
		)
		return sales_order.reload(), request

	def gateway_refunds(self, request) -> list:  # //// Neoffice
		return frappe.get_all(
			"Gateway Refund",
			filters={"payment_request": request.name},
			fields=["amount", "status", "payment_entry"],
		)

	# //// Neoffice — the provider is asked before anything is written: a refusal leaves the books alone.
	def test_a_provider_that_refuses_leaves_nothing_in_the_erp(self):
		with testing.without_commits():
			sales_order, _request = self.make_gateway_order()
			testing.set_next_refund_status("Failed")
			self.act_as_shopper_of(sales_order)

			with self.assertRaisesRegex(frappe.ValidationError, "Refund failed with status"):
				cancel_shopper_order(sales_order.name)

			self.assertEqual(self.refunds_for(sales_order), [])
			self.assertEqual(self.credit_notes_of(invoice_of(sales_order)), [])
			self.assertNotEqual(frappe.db.get_value("Sales Order", sales_order.name, "status"), "Closed")

	# //// Neoffice
	def test_a_refund_asks_the_provider_once(self):
		with testing.without_commits():
			sales_order, request = self.make_gateway_order()
			self.act_as(COMMERA_ADMIN)

			entry = create_refund_payment_entry(sales_order.name)

		refunds = self.gateway_refunds(request)
		self.assertEqual(
			[(flt(row.amount), row.payment_entry) for row in refunds], [(flt(sales_order.grand_total), entry)]
		)

	# //// Neoffice — the same rule for a Payment Entry the accountant writes in the ERP.
	def test_a_refund_entry_refused_by_the_provider_stays_a_draft(self):
		with testing.without_commits():
			sales_order, request = self.make_gateway_order()
			credit_part_of(sales_order, flt(sales_order.grand_total))
			capture = get_order_payments(sales_order.name)[0]
			testing.set_next_refund_status("Failed")
			self.act_as("Accounts User")
			entry = self.manual_refund(sales_order, capture)

			with self.assertRaisesRegex(frappe.ValidationError, "Refund failed with status"):
				entry.submit()

		self.assertEqual(frappe.db.get_value("Payment Entry", entry.name, "docstatus"), 0)

	def manual_refund(self, sales_order, capture):  # //// Neoffice
		account = frappe.db.get_value("Payment Entry", capture.name, ["paid_from", "paid_to"], as_dict=True)
		entry = frappe.get_doc(
			{
				"doctype": "Payment Entry",
				"payment_type": "Pay",
				"mode_of_payment": capture.mode_of_payment,
				"party_type": capture.party_type,
				"party": capture.party,
				"company": capture.company,
				"paid_from": account.paid_to,
				"paid_to": account.paid_from,
				"paid_amount": flt(sales_order.grand_total),
				"received_amount": flt(sales_order.grand_total),
				"reference_no": capture.reference_no,
				"reference_date": frappe.utils.nowdate(),
			}
		)
		entry.insert()
		return entry

	# //// Neoffice — a payout booked as the desk does: no credit note is made, and the provider is not asked.
	def bare_payout(self, sales_order, capture, amount: float) -> str:
		entry = frappe.get_doc(
			{
				"doctype": "Payment Entry",
				"payment_type": "Pay",
				"mode_of_payment": capture.mode_of_payment,
				"party_type": capture.party_type,
				"party": capture.party,
				"company": capture.company,
				"paid_from": capture.paid_to,
				"paid_to": capture.paid_from,
				"paid_amount": amount,
				"received_amount": amount,
				"reference_no": capture.reference_no,
				"reference_date": frappe.utils.nowdate(),
				"custom_remarks": 1,
				"remarks": f"Refund for Sales Order {sales_order.name}",
			}
		)
		entry.set(SALES_ORDER_FIELD, sales_order.name)
		entry.insert(ignore_permissions=True)
		with patch("commera.refunds.ask_the_provider", return_value=Mock(status="Processed")):
			entry.submit()
		return entry.name

	def test_part_refunds_that_add_up_to_the_total_refund_the_order_in_full(self):
		sales_order = self.make_paid_order(make_order_totalling(31))
		# //// Neoffice — one credit note for the whole, which the parts are paid out of one after the other.
		credit_part_of(sales_order, flt(sales_order.grand_total))
		for amount in SPLIT_OF_31:
			create_refund_payment_entry(sales_order.name, amount=amount)

		status = get_sales_order_refund_status(sales_order.name)
		self.assertFalse(status["can_refund"])
		self.assertEqual(get_order(sales_order.name)["payment_state"]["key"], "refunded")

	def test_a_refund_reads_earlier_refunds_as_committed_under_the_order_row_lock(self):
		"""A plain read keeps the snapshot from before the lock wait and misses a refund committed meanwhile."""
		sales_order = self.make_paid_order()
		credit_part_of(sales_order, 1)  # //// Neoffice — a part of the money goes back against a credit note
		self.make_refund_request(sales_order, refunded=0)

		queries = record_queries(lambda: create_refund_payment_entry(sales_order.name, amount=1))

		locks = locking_reads_before_insert(queries, "Payment Entry")
		# Gateway locks precede order locks, which in turn precede the accounting reads.
		gateway_lock = next(
			i for i, query in enumerate(locks) if 'from "tabgateway payment request"' in query
		)
		order_lock = next(
			i for i, query in enumerate(locks) if query.startswith('select "name" from "tabsales order"')
		)
		payment_lock = next(i for i, query in enumerate(locks) if 'from "tabpayment entry"' in query)
		self.assertLess(gateway_lock, order_lock)
		self.assertLess(order_lock, payment_lock)

	def test_staff_refunds_and_cancels_run_again_only_while_nothing_is_committed(self):
		def commit_then_fail(*args, **kwargs):
			frappe.db.after_commit.run()
			raise frappe.QueryDeadlockError

		deadlock, timeout = frappe.QueryDeadlockError, frappe.QueryTimeoutError
		for path, action in (
			("commera.api.admin.refunds.refund_order", create_order_refund),
			("commera.api.admin.orders.cancel_order_and_refund", cancel_order),
		):
			order = self.make_paid_order()
			for side_effect, error, calls in (
				([deadlock, {}], None, 2),
				([deadlock] * 3, "still being saved", 3),
				([timeout], "still being saved", 1),
				(commit_then_fail, deadlock, 1),
			):
				with (
					self.subTest(action=action.__name__, error=error, calls=calls),
					patch(path, side_effect=side_effect) as run,
					patch("commera.platform.db.time.sleep"),
					patch.object(frappe.db, "rollback", side_effect=frappe.db.after_commit.reset),
				):
					if error is None:
						action(order.name)
					elif isinstance(error, str):
						self.assertRaisesRegex(frappe.ValidationError, error, action, order.name)
					else:
						self.assertRaises(error, action, order.name)
					self.assertEqual(run.call_count, calls)

	def make_paid_order_with_charges(self):
		return self.make_paid_order(make_order(shipping_and_cod=True, tax=True, discount=20))

	def test_a_returned_item_sets_the_suggested_refund_from_its_credit_note(self):
		order = self.make_paid_order_with_charges()
		order_total = get_rounded_or_grand_total(order)
		self.assertEqual(get_sales_order_refund_status(order.name)["returned_refundable"], 0)

		delivery_note = ship(order)
		return_items(delivery_note, 1)

		invoice_name = read_order_invoices(order.name)[0]
		[credit_note] = get_credit_notes(frappe._dict(name=invoice_name))
		credited = abs(get_rounded_or_grand_total(credit_note))
		status = get_sales_order_refund_status(order.name)
		self.assertEqual(credited, (ITEM_RATE - 10) * (1 + TAX_RATE / 100))
		self.assertEqual(status["returned_refundable"], credited)
		self.assertEqual(status["refundable_amount"], order_total)

		create_refund_payment_entry(order.name, credited)
		status = get_sales_order_refund_status(order.name)
		self.assertEqual(status["returned_refundable"], 0)
		self.assertEqual(status["refundable_amount"], flt(order_total - credited, 2))

		return_items(delivery_note, 1)
		status = get_sales_order_refund_status(order.name)
		self.assertEqual(status["returned_refundable"], credited)
		self.assertEqual(
			flt(status["refundable_amount"] - status["returned_refundable"], 2), SHIPPING + COD_CHARGE
		)

	def test_an_earlier_or_pending_refund_lowers_the_suggested_refund(self):
		order = self.make_paid_order(make_order())
		return_items(ship(order), 1)
		create_refund_payment_entry(order.name, 30)
		self.assertEqual(get_sales_order_refund_status(order.name)["returned_refundable"], ITEM_RATE - 30)

		request = self.make_refund_request(order, refunded=0)
		frappe.get_doc(
			{
				"doctype": "Gateway Refund",
				"name": frappe.generate_hash(length=12),
				"payment_request": request.name,
				"status": "Pending",
				"amount": 10,
			}
		).db_insert()
		self.assertEqual(get_sales_order_refund_status(order.name)["returned_refundable"], ITEM_RATE - 40)

	def test_a_draft_return_does_not_change_the_suggested_refund(self):
		order = self.make_paid_order(make_order())
		make_delivery_return(ship(order).name).insert()
		self.assertEqual(get_sales_order_refund_status(order.name)["returned_refundable"], 0)

	def test_partial_refunds_in_a_row_never_pass_what_was_paid(self):
		order = self.make_paid_order(make_order_totalling(100))
		credit_part_of(order, 100)  # //// Neoffice — the parts are paid out of one credit note
		for amount in (40, 35):
			create_refund_payment_entry(order.name, amount)
		for amount in (25.01, 0, -5, 0.001):
			with self.subTest(amount=amount), self.assertRaises(frappe.ValidationError):
				create_refund_payment_entry(order.name, amount)
		create_refund_payment_entry(order.name, 25)
		with self.assertRaises(frappe.ValidationError):
			create_refund_payment_entry(order.name, 1)
		self.assertEqual(sum(flt(refund.paid_amount) for refund in self.refunds_for(order)), 100)

	def test_a_refund_on_another_order_is_not_counted(self):
		"""Two orders paid through the same gateway carry different sessions; matching on the mode of
		payment alone would let one order's payout make another look refunded."""
		refunded_order = self.make_paid_order()
		create_refund_payment_entry(refunded_order.name)
		other_order = self.make_paid_order()

		status = get_sales_order_refund_status(other_order.name)

		self.assertTrue(status["can_refund"])
		self.assertEqual(status["amount_refunded"], 0.0)

	def make_shared_receipt(self):
		customer, item_code = make_customer(), make_item()
		order = make_webshop_order(customer, item_code, rate=100, submit=True, payment_mode=GATEWAY)
		other_order = make_webshop_order(customer, item_code, rate=960, submit=True)
		invoices = [create_sales_invoice(row, GATEWAY, 0, None) for row in (order, other_order)]
		receipt = get_payment_entry("Sales Invoice", invoices[0].name, bank_account=CASH_ACCOUNT)
		receipt.references[0].allocated_amount = 40
		receipt.append(
			"references",
			{
				"reference_doctype": "Sales Invoice",
				"reference_name": invoices[1].name,
				"allocated_amount": 960,
			},
		)
		receipt.paid_amount = receipt.received_amount = 1000
		self.gateway_reference = f"zz_shared_{frappe.generate_hash(length=10)}"
		receipt.update(
			{
				"reference_no": self.gateway_reference,
				"mode_of_payment": GATEWAY,
				"reference_date": frappe.utils.getdate(),
			}
		)
		receipt.insert().submit()
		return order, other_order, receipt

	def test_a_refund_on_an_order_sharing_the_receipt_is_not_counted(self):
		order, other_order, _receipt = self.make_shared_receipt()
		refund_part(other_order, 100)  # //// Neoffice — a part of the money goes back against a credit note

		status = get_sales_order_refund_status(order.name)
		self.assertEqual((status["amount_refunded"], status["refundable_amount"]), (0, 40))
		with self.assertRaises(frappe.ValidationError):
			create_refund_payment_entry(order.name, 100)

		# //// Neoffice — the order is closed by a credit note, and the merchant gives its 40 back.
		self.cancel_and_give_back(order)
		self.assertEqual(
			frappe.db.get_value("Sales Order", order.name, ["docstatus", "status"]), (1, "Closed")
		)
		self.assertCountEqual([flt(row.paid_amount) for row in self.refunds_for(order)], [100, 40])

	def test_sibling_gateway_payout_status_caps_the_shared_receipt(self):
		order, sibling, _receipt = self.make_shared_receipt()
		payout = refund_part(
			sibling, 100
		)  # //// Neoffice — a part of the money goes back against a credit note
		frappe.db.set_value("Payment Entry", payout, {"paid_amount": 975, "base_paid_amount": 975})
		request = self.make_refund_request(sibling, refunded=0, amount=1000)
		row = frappe.get_doc(
			{
				"doctype": "Gateway Refund",
				"name": frappe.generate_hash(length=12),
				"payment_request": request.name,
				"payment_entry": payout,
				"status": "Pending",
				"amount": 975,
			}
		)
		row.db_insert()

		for state, amount in (("Pending", 25), ("Failed", 40), ("Processed", 20)):
			with self.subTest(state=state):
				row.db_set("status", state)
				if state == "Processed":
					frappe.db.set_value("Payment Entry", payout, "docstatus", 2)
					row.db_set({"payment_entry": None, "amount": 980})
					request.db_set("refund_amount", 980)
				status = get_sales_order_refund_status(order.name)
				self.assertEqual((status["amount_refunded"], status["refundable_amount"]), (0, amount))
		# //// Neoffice — the sibling's money is written on the sibling, whose name the page and Refund say.
		self.assertIn(sibling.name, status["doubt"])
		with self.assertRaisesRegex(frappe.ValidationError, sibling.name):
			create_refund_payment_entry(order.name, 20)

	# //// Neoffice — a payment can have paid several orders: a refund written by hand is for the one it names.
	def test_a_refund_by_hand_is_for_its_own_order(self):  # role-check: ok only an unsaved entry is read
		order, sibling, _receipt = self.make_shared_receipt()
		self.make_refund_request(sibling, refunded=0, amount=1000).db_set("status", "Paid")
		values = {"payment_type": "Pay", "reference_no": self.gateway_reference, "mode_of_payment": GATEWAY}
		for one in (order, sibling):
			with (
				self.subTest(one.name),
				patch("commera.refunds.ask_the_provider", return_value=None) as asked,
			):
				entry = frappe.new_doc("Payment Entry", name="zz-not-saved", paid_amount=10, **values)
				credit_note = self.return_one_unit(one)
				entry.append(
					"references", {"reference_doctype": "Sales Invoice", "reference_name": credit_note}
				)
				refunds.refund_for_entry(entry)
				self.assertEqual(asked.call_args.args[0], one.name)

	def test_desk_hides_unreadable_payouts_but_uses_them_for_the_refund_limit(self):
		order, _sibling, receipt = self.make_shared_receipt()
		payout = refund_part(order, 20)  # //// Neoffice — a part of the money goes back against a credit note
		foreign_order = make_webshop_order(make_customer(), make_item())
		user = make_staff_user(COMMERA_ADMIN)
		frappe.get_doc(
			{"doctype": "User Permission", "user": user, "allow": "Payment Entry", "for_value": receipt.name}
		).insert(ignore_permissions=True)
		self.addCleanup(frappe.set_user, "Administrator")
		for remarks in ("Legacy refund", f"Refund for Sales Order {foreign_order.name}"):
			with self.subTest(remarks=remarks):
				frappe.set_user("Administrator")
				frappe.db.set_value("Payment Entry", payout, "remarks", remarks)
				frappe.set_user(user)
				status = get_sales_order_refund_status(order.name)
				self.assertEqual(status["amount_refunded"], 0)
				self.assertEqual(status["refundable_amount"], 39.2)

	def refunds_for(self, sales_order):
		return frappe.get_all(
			"Payment Entry",
			filters={"payment_type": "Pay", "party": sales_order.customer, "docstatus": 1},
			fields=["name", "paid_amount", "reference_no"],
		)

	# //// Neoffice — cancelled by a credit note, the order still reads as cancelled to the shop.
	def test_an_invoiced_order_cancelled_unpaid_reads_cancelled_to_the_shop(self):
		sales_order = self.make_cod_order()
		create_sales_invoice(sales_order, "COD", 0, None)
		self.act_as_shopper_of(sales_order)

		cancel_shopper_order(sales_order.name)

		self.act_as(COMMERA_ADMIN)
		detail = get_order(sales_order.name)
		self.assertEqual(
			(detail["state"]["key"], describe_payment_state(read_order(sales_order.name), {})["key"]),
			("cancelled", "not_charged"),
		)
		self.assertFalse(detail["can_fulfil"])
		with self.assertRaisesRegex(frappe.ValidationError, "cancelled order"):
			record_payment(sales_order.name, flt(sales_order.grand_total), GATEWAY)

	# //// Neoffice — the provider takes seconds and its call releases the order's row: nobody else may refund then.
	def test_a_cancel_keeps_other_refunds_out_while_the_provider_answers(self):
		with testing.without_commits():  # //// Neoffice — the provider's call commits
			self.assert_a_cancel_holds_the_order()

	def assert_a_cancel_holds_the_order(self):  # //// Neoffice
		orders = [self.make_paid_order(), self.make_gateway_order()[0]]
		self.act_as_shopper_of(*orders)
		for sales_order in orders:
			held = []

			# //// Neoffice — `whole`: the order's gift cards are held (refunds.ask_the_provider)
			def spy(*args, order=sales_order.name, ask=refunds.ask_the_provider, seen=held, **asked):
				seen.append(refunds.is_held(order))  # //// Neoffice — the order's money lock
				return ask(*args, **asked)

			with patch("commera.refunds.ask_the_provider", side_effect=spy):
				cancel_shopper_order(sales_order.name)

			self.assertEqual(held, [True])  # //// Neoffice

	def test_a_refund_still_unanswered_is_not_booked_as_given_back(self):
		sales_order, request = self.make_gateway_order()
		frappe.get_doc(
			{
				"doctype": "Gateway Refund",
				"payment_request": request.name,
				"amount": flt(sales_order.grand_total),
				"status": "Pending",
			}
		).insert(ignore_permissions=True)
		self.act_as(COMMERA_ADMIN)

		# //// Neoffice — the pending refund already holds the money: the order says so before the provider is asked.
		with self.assertRaisesRegex(frappe.ValidationError, "no clear answer"):
			create_refund_payment_entry(sales_order.name, amount=flt(sales_order.grand_total))

		self.assertEqual(self.refunds_for(sales_order), [])

	# //// Neoffice — the provider's yes outlives whatever the books do next, and the shop hears of it.
	def test_the_providers_yes_is_kept_when_the_books_fail(self):
		with testing.without_commits():
			sales_order, request = self.make_gateway_order()
			self.act_as_shopper_of(sales_order)
			kept = []

			def remember(*args, **kwargs):
				kept.append(
					frappe.db.get_value("Gateway Refund", {"payment_request": request.name}, "status")
				)

			with (
				patch.object(frappe.db, "commit", side_effect=remember),
				patch("commera.refunds.credit_the_rest", side_effect=RuntimeError("books")),
				patch("frappe.enqueue") as enqueue,
			):
				# //// Neoffice — only what the cancel registers runs below: a callback left pending by the setup (or by a
				# test before this one) would run with the real queue.
				frappe.db.after_rollback.reset()
				clear_realtime_log()  # what emptied it is gone: it would grow, and slow every save, until the end of the suite
				with self.assertRaises(RuntimeError):
					cancel_shopper_order(sales_order.name)
				frappe.db.after_rollback.run()

		self.assertEqual(kept[-1:], ["Processed"])
		self.assertIn(
			"commera.refunds.report_unbooked", [call.args[0] for call in enqueue.call_args_list if call.args]
		)

	def test_a_refund_entry_refused_once_can_be_submitted_again(self):
		with testing.without_commits():
			sales_order, request = self.make_gateway_order()
			credit_part_of(sales_order, flt(sales_order.grand_total))
			capture = get_order_payments(sales_order.name)[0]
			testing.set_next_refund_status("Failed")
			self.act_as("Accounts User")
			entry = self.manual_refund(sales_order, capture)
			with self.assertRaisesRegex(frappe.ValidationError, "Refund failed with status"):
				entry.submit()
			entry.reload()
			testing.set_next_refund_status("Processed")

			entry.submit()

		self.assertEqual(frappe.db.get_value("Payment Entry", entry.name, "docstatus"), 1)

	def second_order_of(self, sales_order):
		second = frappe.copy_doc(sales_order)
		second.insert(ignore_permissions=True)
		second.submit()
		return second

	def pay_by_bank(self, invoices: list):
		entry = get_payment_entry("Sales Invoice", invoices[0].name, bank_account=CASH_ACCOUNT)
		for invoice in invoices[1:]:
			entry.append(
				"references",
				{
					"reference_doctype": "Sales Invoice",
					"reference_name": invoice.name,
					"total_amount": invoice.grand_total,
					"outstanding_amount": invoice.outstanding_amount,
					"allocated_amount": invoice.outstanding_amount,
				},
			)
		entry.paid_amount = entry.received_amount = sum(flt(i.outstanding_amount) for i in invoices)
		entry.reference_no = f"zz_bank_{frappe.generate_hash(length=10)}"
		entry.reference_date = frappe.utils.nowdate()
		entry.insert(ignore_permissions=True)
		entry.submit()

	def test_a_payment_for_several_orders_gives_each_its_own_share(self):
		first = make_test_sales_order()
		second = self.second_order_of(first)
		self.pay_by_bank([create_sales_invoice(order, "COD", 0, None) for order in (first, second)])
		self.act_as_shopper_of(first)

		self.cancel_and_give_back(first)  # //// Neoffice

		self.assertEqual([flt(row.paid_amount) for row in self.refunds_for(first)], [flt(first.grand_total)])
		self.act_as(COMMERA_ADMIN)
		status = get_sales_order_refund_status(second.name)
		self.assertAlmostEqual(status["refundable_amount"], flt(second.grand_total))

	def test_an_invoice_for_two_orders_credits_only_the_cancelled_one(self):
		first = make_test_sales_order()
		second = self.second_order_of(first)
		invoice = make_sales_invoice(first.name, ignore_permissions=True)
		invoice = make_sales_invoice(second.name, target_doc=invoice, ignore_permissions=True)
		invoice.insert(ignore_permissions=True)
		invoice.submit()
		self.pay_by_bank([invoice])
		self.act_as_shopper_of(first)

		self.cancel_and_give_back(first)  # //// Neoffice

		notes = self.credit_notes_of(invoice.name)
		self.assertEqual([flt(note.grand_total) for note in notes], [-flt(first.grand_total)])
		self.assertEqual([flt(row.paid_amount) for row in self.refunds_for(first)], [flt(first.grand_total)])

	# //// Neoffice — the journal entry that pays the credit back is the scenery; the shopper's cancel is the act.
	def test_a_credit_note_already_paid_back_is_not_paid_again(self):  # role-check: ok the entry is scenery
		sales_order = self.make_paid_order()
		note = credit_part_of(sales_order, flt(sales_order.grand_total))
		account = frappe.db.get_value("Sales Invoice", note, "debit_to")
		frappe.get_doc(
			{
				"doctype": "Journal Entry",
				"company": COMPANY,
				"posting_date": frappe.utils.nowdate(),
				"accounts": [
					{
						"account": account,
						"party_type": "Customer",
						"party": sales_order.customer,
						"debit_in_account_currency": flt(sales_order.grand_total),
						"reference_type": "Sales Invoice",
						"reference_name": note,
					},
					{"account": CASH_ACCOUNT, "credit_in_account_currency": flt(sales_order.grand_total)},
				],
			}
		).insert(ignore_permissions=True).submit()
		self.act_as_shopper_of(sales_order)

		cancel_shopper_order(sales_order.name)

		self.assertEqual(self.refunds_for(sales_order), [])

	def test_the_provider_is_asked_in_the_orders_currency(self):
		frappe.db.set_single_value(
			"Accounts Settings", "allow_multi_currency_invoices_against_single_party_account", 1
		)
		sales_order = make_test_sales_order(submit=False)
		sales_order.currency, sales_order.conversion_rate = "EUR", 1.1
		sales_order.save(ignore_permissions=True)
		sales_order.submit()
		with testing.without_commits():
			sales_order, request = self.make_gateway_order(sales_order)
			self.act_as_shopper_of(sales_order)

			cancel_shopper_order(sales_order.name)

		self.assertEqual(
			[flt(row.amount) for row in self.gateway_refunds(request)], [flt(sales_order.grand_total)]
		)

	# //// Neoffice — the books hold a foreign order in their own currency: everything is compared in that one.
	def test_a_full_refund_of_a_foreign_order_makes_its_own_credit_note(self):
		frappe.db.set_single_value(
			"Accounts Settings", "allow_multi_currency_invoices_against_single_party_account", 1
		)
		sales_order = make_test_sales_order(submit=False)
		sales_order.currency, sales_order.conversion_rate = "EUR", 0.9
		sales_order.save(ignore_permissions=True)
		sales_order.submit()
		# //// Neoffice — the credit-note rule counts in the order's currency: the books' currency is not read here.
		sales_order = self.make_paid_order(sales_order)
		self.act_as(COMMERA_ADMIN)

		status = get_sales_order_refund_status(sales_order.name)
		create_refund_payment_entry(sales_order.name)

		# //// Neoffice — the status counts in the order's currency (upstream's); the money booked is the books'.
		self.assertEqual(status["currency"], "EUR")
		self.assertAlmostEqual(status["refundable_amount"], flt(sales_order.grand_total))
		self.assertEqual(len(self.credit_notes_of(invoice_of(sales_order))), 1)
		self.assertEqual(
			[flt(row.paid_amount) for row in self.refunds_for(sales_order)],
			[flt(sales_order.base_grand_total)],
		)

	def test_owning_a_desk_order_is_not_the_right_to_refund_it(self):
		sales_order = self.make_paid_order()
		desk_user = create_user("zz-refund-desk@example.com", "Sales User").name
		sales_order.db_set("owner", desk_user, update_modified=False)
		frappe.set_user(desk_user)
		self.addCleanup(frappe.set_user, "Administrator")

		with self.assertRaises(frappe.PermissionError):
			cancel_shopper_order(sales_order.name)

		self.assertEqual(self.credit_notes_of(invoice_of(sales_order)), [])

	# //// Neoffice — a refund that names no order belongs to the one it was booked for, not to every order of
	# //// the transfer.
	def pay_orders_by_bank(self, orders: list):  # //// Neoffice — one transfer, orders not invoiced yet
		entry = get_payment_entry("Sales Order", orders[0].name, bank_account=CASH_ACCOUNT)
		for order in orders[1:]:
			entry.append(
				"references",
				{
					"reference_doctype": "Sales Order",
					"reference_name": order.name,
					"total_amount": order.grand_total,
					"outstanding_amount": order.grand_total,
					"allocated_amount": order.grand_total,
				},
			)
		entry.paid_amount = entry.received_amount = sum(flt(order.grand_total) for order in orders)
		entry.reference_no = f"zz_bank_{frappe.generate_hash(length=10)}"
		entry.reference_date = frappe.utils.nowdate()
		entry.insert(ignore_permissions=True)
		entry.submit()

	def test_a_refund_of_one_order_leaves_the_others_of_the_same_transfer(self):
		first = make_test_sales_order()
		second = self.second_order_of(first)
		self.pay_orders_by_bank([first, second])
		self.act_as(COMMERA_ADMIN)
		create_refund_payment_entry(first.name)

		status = get_sales_order_refund_status(second.name)
		frappe.set_user("Administrator")
		self.act_as_shopper_of(second)
		self.cancel_and_give_back(second)  # //// Neoffice

		self.assertAlmostEqual(status["refundable_amount"], flt(second.grand_total))
		self.assertEqual(
			sorted(flt(row.paid_amount) for row in self.refunds_for(second)),
			sorted([flt(first.grand_total), flt(second.grand_total)]),
		)

	# //// Neoffice — ERPNext detaches a cancelled order's line from the transfer: what it paid is then nobody's.
	def test_a_cancelled_order_of_a_transfer_leaves_the_other_only_its_share(self):
		first = make_test_sales_order()
		second = self.second_order_of(first)
		self.pay_orders_by_bank([first, second])
		self.act_as_shopper_of(first, second)

		self.cancel_and_give_back(first)  # //// Neoffice
		self.cancel_and_give_back(second)  # //// Neoffice

		self.assertEqual(
			sorted(flt(row.paid_amount) for row in self.refunds_for(first)),
			sorted([flt(first.grand_total), flt(second.grand_total)]),
		)

	def test_a_refunded_order_of_a_transfer_gets_nothing_more_when_cancelled(self):
		first = make_test_sales_order()
		second = self.second_order_of(first)
		self.pay_orders_by_bank([first, second])
		self.act_as(COMMERA_ADMIN)
		create_refund_payment_entry(first.name)
		frappe.set_user("Administrator")
		self.act_as_shopper_of(first, second)

		self.cancel_and_give_back(second)  # //// Neoffice
		# //// Neoffice — refunded whole before it was sent, it closed by itself: there is nothing left to cancel
		with self.assertRaisesRegex(frappe.ValidationError, "Order already closed"):
			cancel_shopper_order(first.name)

		self.assertEqual(
			sorted(flt(row.paid_amount) for row in self.refunds_for(first)),
			sorted([flt(first.grand_total), flt(second.grand_total)]),
		)

	# //// Neoffice — what a desk gesture detaches or leaves aside stays the order's money.
	def pay_advance(self, order, amount: float):  # //// Neoffice
		with acting_as("accountant"):
			entry = get_payment_entry("Sales Order", order.name, bank_account=CASH_ACCOUNT)
			entry.references[0].allocated_amount = amount
			entry.paid_amount = entry.received_amount = amount
			entry.reference_no = f"zz_advance_{frappe.generate_hash(length=10)}"
			entry.reference_date = frappe.utils.nowdate()
			entry.insert()
			entry.submit()

	def pay_advance_by_journal(self, order, amount: float) -> str:  # //// Neoffice
		"""A payment entered at the desk as a journal entry on the customer, set against the order."""
		with acting_as("accountant"):
			entry = frappe.get_doc(
				{
					"doctype": "Journal Entry",
					"company": COMPANY,
					"posting_date": frappe.utils.nowdate(),
					"accounts": [
						{
							"account": get_party_account("Customer", order.customer, COMPANY),
							"party_type": "Customer",
							"party": order.customer,
							"credit_in_account_currency": amount,
							"reference_type": "Sales Order",
							"reference_name": order.name,
							"is_advance": "Yes",
						},
						{"account": CASH_ACCOUNT, "debit_in_account_currency": amount},
					],
				}
			)
			entry.insert()
			entry.submit()
		return entry.name

	def test_an_advance_entered_as_a_journal_entry_refuses_the_cancel_and_says_where_it_is(self):
		sales_order = make_test_sales_order()
		journal = self.pay_advance_by_journal(sales_order, flt(sales_order.grand_total) * 0.4)
		self.act_as(COMMERA_ADMIN)

		with self.assertRaises(frappe.ValidationError) as caught:
			refunds.require_no_loose_money(frappe.get_doc("Sales Order", sales_order.name))

		self.assertIn(journal, str(caught.exception))

	def test_the_shopper_is_not_shown_the_journal_entry_of_an_advance(self):
		sales_order = make_test_sales_order()
		journal = self.pay_advance_by_journal(sales_order, flt(sales_order.grand_total) * 0.4)
		self.act_as_shopper_of(sales_order)

		with self.assertRaises(frappe.ValidationError) as caught:
			cancel_shopper_order(sales_order.name)

		self.assertNotIn(journal, str(caught.exception))
		self.assertEqual(frappe.db.get_value("Sales Order", sales_order.name, "docstatus"), 1)

	def test_an_order_with_no_advance_by_journal_is_cancelled_as_before(self):
		sales_order = make_test_sales_order()
		self.act_as_shopper_of(sales_order)

		cancel_shopper_order(sales_order.name)

		self.assertEqual(frappe.db.get_value("Sales Order", sales_order.name, "docstatus"), 2)

	def bill_at_the_desk(self, sales_order):  # //// Neoffice
		with acting_as("accountant"):
			invoice = make_sales_invoice(sales_order.name)
			invoice.insert()
			invoice.submit()
		return invoice

	def amend(self, doctype: str, name: str):  # //// Neoffice — cancel and amend, as at the desk
		with acting_as("head_accountant"):  # cancelling a voucher is the accounts manager's
			doc = frappe.get_doc(doctype, name)
			doc.cancel()
			amended = frappe.copy_doc(doc)
			amended.amended_from, amended.docstatus = doc.name, 0  # copy_doc keeps the status in tests
			amended.insert()
			amended.submit()
		return amended

	def amounts_given_back(self, sales_order) -> list:  # //// Neoffice
		return sorted(flt(row.paid_amount) for row in self.refunds_for(sales_order))

	def test_a_cancelled_refund_entry_is_not_sent_back_twice(self):
		with testing.without_commits():
			sales_order, request = self.make_gateway_order()
			half = flt(sales_order.grand_total) / 2
			credit_part_of(sales_order, half)
			self.act_as(COMMERA_ADMIN)
			first = create_refund_payment_entry(sales_order.name, amount=half)
			with acting_as("head_accountant"):
				frappe.get_doc("Payment Entry", first).cancel()

			second = create_refund_payment_entry(sales_order.name, amount=half)

		self.assertEqual([row.payment_entry for row in self.gateway_refunds(request)], [second])

	def test_an_amended_refund_entry_keeps_its_provider_refund(self):
		with testing.without_commits():
			sales_order, request = self.make_gateway_order()
			half = flt(sales_order.grand_total) / 2
			credit_part_of(sales_order, half)
			self.act_as(COMMERA_ADMIN)
			first = create_refund_payment_entry(sales_order.name, amount=half)
			frappe.set_user("Administrator")

			amended = self.amend("Payment Entry", first)

		self.assertEqual([row.payment_entry for row in self.gateway_refunds(request)], [amended.name])

	def test_an_advance_the_invoice_never_took_is_given_back_with_the_rest(self):
		sales_order = make_test_sales_order()
		total = flt(sales_order.grand_total)
		self.pay_advance(sales_order, total * 0.4)
		self.act_as(COMMERA_ADMIN)
		record_payment(sales_order.name, total * 0.6)
		frappe.set_user("Administrator")
		self.act_as_shopper_of(sales_order)

		self.cancel_and_give_back(sales_order)  # //// Neoffice

		self.assertEqual(sum(self.amounts_given_back(sales_order)), total)

	def test_an_order_paid_in_advance_and_invoiced_at_the_desk_is_given_back(self):
		sales_order = make_test_sales_order()
		self.pay_advance(sales_order, flt(sales_order.grand_total))
		invoice = self.bill_at_the_desk(sales_order)
		self.act_as_shopper_of(sales_order)

		self.cancel_and_give_back(sales_order)  # //// Neoffice

		self.assertEqual(self.amounts_given_back(sales_order), [flt(sales_order.grand_total)])
		self.assertEqual(flt(frappe.db.get_value("Sales Invoice", invoice.name, "outstanding_amount")), 0)

	def test_a_receipt_an_amended_invoice_lost_is_still_given_back(self):
		with testing.without_commits():
			sales_order, request = self.make_gateway_order()
			self.amend("Sales Invoice", invoice_of(sales_order))
			self.act_as_shopper_of(sales_order)

			cancel_shopper_order(sales_order.name)

		self.assertEqual(
			[flt(row.amount) for row in self.gateway_refunds(request)], [flt(sales_order.grand_total)]
		)

	def test_a_recorded_payment_an_amended_invoice_lost_is_still_given_back(self):
		sales_order = make_test_sales_order()
		self.act_as(COMMERA_ADMIN)
		record_payment(sales_order.name, flt(sales_order.grand_total))
		frappe.set_user("Administrator")
		self.amend("Sales Invoice", invoice_of(sales_order))
		self.act_as_shopper_of(sales_order)

		self.cancel_and_give_back(sales_order)  # //// Neoffice

		self.assertEqual(self.amounts_given_back(sales_order), [flt(sales_order.grand_total)])

	def test_a_desk_refund_still_counts_once_its_credit_note_is_amended(self):
		sales_order = self.make_paid_order()
		half = flt(sales_order.grand_total) / 2
		returned = make_sales_return(invoice_of(sales_order))  # one of the two units, so the rest can follow
		returned.items[0].qty = -1
		returned.insert(ignore_permissions=True)
		returned.submit()
		note = returned.name
		with acting_as("accountant"):
			entry = get_payment_entry("Sales Invoice", note, bank_account=CASH_ACCOUNT)
			entry.reference_no = f"zz_desk_{frappe.generate_hash(length=10)}"
			entry.reference_date = frappe.utils.nowdate()
			entry.insert()
			entry.submit()
		self.amend("Sales Invoice", note)
		self.act_as(COMMERA_ADMIN)

		status = get_sales_order_refund_status(sales_order.name)

		self.assertAlmostEqual(status["amount_refunded"], half)
		# The note owes it again in the books: it was given back all the same, and is not given twice.
		with self.assertRaisesRegex(frappe.ValidationError, "credit note"):
			create_refund_payment_entry(sales_order.name, amount=half / 2)  # a part: not the whole rest

		frappe.set_user("Administrator")
		self.act_as_shopper_of(sales_order)
		self.cancel_and_give_back(sales_order)  # //// Neoffice — the rest, and only the rest, goes back

		self.assertEqual(sum(self.amounts_given_back(sales_order)), flt(sales_order.grand_total))

	def test_a_part_refund_follows_an_advance_the_invoice_took(self):
		sales_order = make_test_sales_order()
		sales_order.db_set("order_type", STORE_ORDER_TYPE, update_modified=False)
		total = flt(sales_order.grand_total)
		self.pay_advance(sales_order, total * 0.4)
		self.act_as(COMMERA_ADMIN)
		record_payment(sales_order.name, total * 0.6)
		frappe.set_user("Administrator")
		credit_part_of(sales_order, total * 0.3)
		self.act_as(COMMERA_ADMIN)

		create_refund_payment_entry(sales_order.name, amount=total * 0.3)

		self.assertEqual(self.amounts_given_back(sales_order), [flt(total * 0.3, 2)])

	def test_a_refund_entry_amended_with_another_amount_is_refused(self):
		with testing.without_commits():
			sales_order, request = self.make_gateway_order()
			half = flt(sales_order.grand_total) / 2
			credit_part_of(sales_order, half)
			self.act_as(COMMERA_ADMIN)
			first = create_refund_payment_entry(sales_order.name, amount=half)
			with acting_as("head_accountant"):
				doc = frappe.get_doc("Payment Entry", first)
				doc.cancel()
				amended = frappe.copy_doc(doc)
				amended.amended_from, amended.docstatus = doc.name, 0
				amended.paid_amount = amended.received_amount = half - 10
				amended.references[0].allocated_amount = -(half - 10)
				amended.insert()

				with self.assertRaisesRegex(frappe.ValidationError, "keep that amount"):
					amended.submit()

		self.assertEqual([row.payment_entry for row in self.gateway_refunds(request)], [first])

	def test_an_advance_beside_a_shared_invoice_is_left_to_the_desk(self):
		first = make_test_sales_order()
		second = self.second_order_of(first)
		self.pay_advance(first, flt(first.grand_total) * 0.4)
		self.invoice_for_both(first, second)
		self.act_as_shopper_of(first)

		with self.assertRaisesRegex(frappe.ValidationError, "shared with another order"):
			cancel_shopper_order(first.name)

	def test_a_payment_booked_by_hand_an_amended_invoice_lost_is_still_given_back(self):
		sales_order = make_test_sales_order()
		invoice = self.bill_at_the_desk(sales_order)
		self.pay_by_bank([invoice])  # its reference is the bank's, not the order's
		self.amend("Sales Invoice", invoice.name)
		self.act_as_shopper_of(sales_order)

		self.cancel_and_give_back(sales_order)  # //// Neoffice

		self.assertEqual(self.amounts_given_back(sales_order), [flt(sales_order.grand_total)])

	def test_an_advance_booked_on_its_own_account_is_given_back_too(self):
		parent = frappe.db.get_value(
			"Account", {"company": COMPANY, "root_type": "Liability", "is_group": 1}, "name"
		)
		values = {
			"doctype": "Account",
			"account_name": "ZZ Advances",
			"parent_account": parent,
			"company": COMPANY,
			"account_type": "Receivable",
		}
		account = frappe.get_doc(values).insert(ignore_permissions=True)
		settings = {
			"book_advance_payments_in_separate_party_account": 1,
			"default_advance_received_account": account.name,
		}
		before = frappe.db.get_value("Company", COMPANY, list(settings), as_dict=True)
		self.addCleanup(frappe.clear_document_cache, "Company", COMPANY)
		self.addCleanup(frappe.db.set_value, "Company", COMPANY, dict(before), update_modified=False)
		frappe.db.set_value("Company", COMPANY, settings, update_modified=False)
		frappe.clear_document_cache("Company", COMPANY)
		sales_order = make_test_sales_order()
		self.pay_advance(sales_order, flt(sales_order.grand_total))
		self.bill_at_the_desk(sales_order)
		self.act_as_shopper_of(sales_order)

		self.cancel_and_give_back(sales_order)  # //// Neoffice

		self.assertEqual(self.amounts_given_back(sales_order), [flt(sales_order.grand_total)])

	def test_a_shared_invoice_refund_keeps_its_order(self):  # role-check: ok only an unsaved entry is read
		first = make_test_sales_order()
		second = self.second_order_of(first)
		invoice = self.invoice_for_both(first, second)
		entry = frappe.new_doc("Payment Entry")
		entry.update({"party_type": "Customer", refunds.SALES_ORDER_FIELD: first.name})
		entry.append("references", {"reference_doctype": "Sales Invoice", "reference_name": invoice.name})

		entry.payment_type = "Pay"
		refunds.note_sales_order(entry)
		self.assertEqual(entry.get(refunds.SALES_ORDER_FIELD), first.name)

		entry.payment_type = "Receive"  # a transfer for both is neither's
		refunds.note_sales_order(entry)
		self.assertIsNone(entry.get(refunds.SALES_ORDER_FIELD))

	# //// Neoffice — the provider is asked for what the books can take back, never more.
	def invoice_for_both(self, first, second):
		invoice = make_sales_invoice(first.name, ignore_permissions=True)
		invoice = make_sales_invoice(second.name, target_doc=invoice, ignore_permissions=True)
		invoice.insert(ignore_permissions=True)
		invoice.submit()
		return invoice

	def pay_on_invoice(self, invoice, amount: float):  # //// Neoffice
		entry = get_payment_entry(
			"Sales Invoice", invoice.name, party_amount=amount, bank_account=CASH_ACCOUNT
		)
		entry.reference_no = f"zz_bank_{frappe.generate_hash(length=10)}"
		entry.reference_date = frappe.utils.nowdate()
		entry.insert(ignore_permissions=True)
		entry.submit()

	def amounts_asked_to_the_provider(self):  # //// Neoffice
		asked = []

		# //// Neoffice — `whole`: the order's gift cards are held (refunds.ask_the_provider)
		def spy(order_id, capture, amount, ask=refunds.ask_the_provider, **whole):
			asked.append(flt(amount, 2))
			return ask(order_id, capture, amount, **whole)

		patcher = patch("commera.refunds.ask_the_provider", side_effect=spy)
		patcher.start()
		self.addCleanup(patcher.stop)
		return asked

	def test_a_shared_invoice_gives_back_only_what_its_note_leaves_open(self):
		first = make_test_sales_order()
		second = self.second_order_of(first)
		invoice = self.invoice_for_both(first, second)
		self.pay_on_invoice(invoice, flt(first.grand_total))
		self.pay_on_invoice(invoice, flt(second.grand_total) / 2)
		asked = self.amounts_asked_to_the_provider()
		self.act_as_shopper_of(first)

		self.cancel_and_give_back(first)  # //// Neoffice

		# //// Neoffice — asked at the cancel and again at the merchant's refund (no provider holds this money).
		self.assertEqual(set(asked), {flt(second.grand_total) / 2})
		self.assertEqual(
			[flt(row.paid_amount) for row in self.refunds_for(first)], [flt(second.grand_total) / 2]
		)

	# //// Neoffice — the screens offer what the credit notes owe, the same number the refund pays.
	def test_a_shared_invoice_offers_only_what_its_note_leaves_open(self):
		first = make_test_sales_order()
		second = self.second_order_of(first)
		invoice = self.invoice_for_both(first, second)
		self.pay_on_invoice(invoice, flt(first.grand_total))
		self.pay_on_invoice(invoice, flt(second.grand_total) / 2)
		self.act_as_shopper_of(first)
		cancel_shopper_order(first.name)
		frappe.set_user("Administrator")
		self.act_as(COMMERA_ADMIN)

		owed = flt(second.grand_total) / 2
		self.assertAlmostEqual(get_sales_order_refund_status(first.name)["refundable_amount"], owed)
		with self.assertRaisesRegex(frappe.ValidationError, "between 0 and"):
			create_refund_payment_entry(first.name, amount=owed + 1)
		create_refund_payment_entry(first.name, amount=owed)
		release_document_locks()

		self.assertFalse(get_sales_order_refund_status(first.name)["can_refund"])

	# //// Neoffice — a cancel detaches a shared transfer from the order: what it holds goes back at once.
	def pay_split_by_bank(self, shares: dict):
		(first, first_amount), *others = shares.items()
		entry = get_payment_entry("Sales Order", first.name, bank_account=CASH_ACCOUNT)
		entry.references[0].allocated_amount = first_amount
		for order, amount in others:
			entry.append(
				"references",
				{
					"reference_doctype": "Sales Order",
					"reference_name": order.name,
					"total_amount": order.grand_total,
					"outstanding_amount": order.grand_total,
					"allocated_amount": amount,
				},
			)
		entry.paid_amount = entry.received_amount = sum(shares.values())
		entry.reference_no = f"zz_bank_{frappe.generate_hash(length=10)}"
		entry.reference_date = frappe.utils.nowdate()
		entry.insert(ignore_permissions=True)
		entry.submit()

	def test_money_a_cancel_detaches_from_the_order_is_not_left_out_of_reach(self):
		first = make_test_sales_order()
		second = self.second_order_of(first)
		total = flt(first.grand_total)
		part = flt(total * 0.6, 2)
		self.pay_advance(first, part)  # booked for this order alone
		self.pay_split_by_bank({first: flt(total - part, 2), second: flt(second.grand_total)})
		self.act_as_shopper_of(first)

		cancel_shopper_order(first.name)
		frappe.set_user("Administrator")

		status = get_refund_status(first.name)
		left = status["refundable_amount"] if status["can_refund"] else 0
		given = sum(flt(row.paid_amount) for row in self.refunds_for(first))
		# //// Neoffice — the whole of the money, back or still refundable
		self.assertAlmostEqual(given + left, total)

	# //// Neoffice — a cancelled order that holds the shopper's money is seen as paid, not as never charged.
	def test_the_list_sees_the_money_a_cancelled_unbilled_order_holds(self):
		sales_order = make_test_sales_order()
		self.pay_advance(sales_order, flt(sales_order.grand_total))
		self.act_as_shopper_of(sales_order)
		cancel_shopper_order(sales_order.name)
		frappe.set_user("Administrator")

		held = read_paid_orders([sales_order.name]).get(sales_order.name)

		self.assertTrue(held)
		self.assertAlmostEqual(held.received, flt(sales_order.grand_total))
		self.assertAlmostEqual(held.refunded, 0)
		self.act_as(COMMERA_ADMIN)
		create_refund_payment_entry(sales_order.name)
		frappe.set_user("Administrator")
		given = read_paid_orders([sales_order.name])[sales_order.name]
		self.assertAlmostEqual(given.refunded, flt(sales_order.grand_total))

	def reopen(self, order_name: str):
		"""//// Neoffice — the merchant reopens it, and the job that follows reads its stage again."""
		frappe.get_doc("Sales Order", order_name).update_status("Draft")
		update_sales_order_ecommerce_status(order_name)

	# //// Neoffice — a credit note that owes the whole order keeps its goods in the shop, reopened or not.
	def test_a_cancelled_order_credited_in_full_is_not_shipped_when_reopened(self):
		sales_order = self.make_paid_order()
		self.act_as_shopper_of(sales_order)
		cancel_shopper_order(sales_order.name)
		frappe.set_user("Administrator")
		self.reopen(sales_order.name)  # //// Neoffice
		self.act_as(COMMERA_ADMIN)

		with self.assertRaisesRegex(frappe.ValidationError, "refunded in full"):
			fulfil_items(sales_order.name)

	# //// Neoffice — reopened, an order of a shared invoice credited in full is not shipped, whatever it was paid.
	def test_a_reopened_order_of_a_shared_invoice_credited_in_full_is_not_shipped(self):
		first = make_test_sales_order()
		second = self.second_order_of(first)
		invoice = self.invoice_for_both(first, second)
		first.db_set("custom_ecommerce_payment_mode", "Transfer Before Shipping", update_modified=False)
		self.pay_on_invoice(invoice, flt(first.grand_total))
		self.pay_on_invoice(invoice, flt(second.grand_total) / 2)
		self.act_as_shopper_of(first)
		cancel_shopper_order(first.name)
		frappe.set_user("Administrator")
		self.reopen(first.name)  # //// Neoffice
		self.act_as(COMMERA_ADMIN)

		with self.assertRaisesRegex(frappe.ValidationError, "refunded in full"):
			fulfil_items(first.name)

	def test_a_shared_invoice_still_owed_in_full_takes_the_money_of_the_cancelled_order(self):
		first = make_test_sales_order()
		second = self.second_order_of(first)
		invoice = self.invoice_for_both(first, second)
		self.pay_on_invoice(invoice, flt(first.grand_total))
		self.act_as_shopper_of(first)

		cancel_shopper_order(first.name)

		self.assertEqual(self.refunds_for(first), [])
		self.assertEqual(flt(frappe.db.get_value("Sales Invoice", invoice.name, "outstanding_amount")), 0)

	def test_the_provider_gets_back_no_more_than_the_credit_notes_owe(self):
		sales_order = self.make_paid_order()
		asked = self.amounts_asked_to_the_provider()
		self.act_as(COMMERA_ADMIN)

		def a_few_cents_short(*args, give=refunds.get_credit_to_give):
			return flt(give(*args) - 0.03, 2)

		with patch("commera.refunds.get_credit_to_give", side_effect=a_few_cents_short):
			create_refund_payment_entry(sales_order.name)

		self.assertEqual(asked, [flt(sales_order.grand_total - 0.03, 2)])

	# //// Neoffice — the shop's type on a desk order does not give its author the right to pay money out.
	def test_a_desk_author_cannot_cancel_a_paid_shop_order_without_the_right_to_pay(self):
		sales_order = self.make_paid_order()
		desk_user = create_user("zz-refund-desk@example.com", "Sales User").name
		values = {"owner": desk_user, "order_type": STORE_ORDER_TYPE}
		sales_order.db_set(values, update_modified=False)
		frappe.set_user(desk_user)
		self.addCleanup(frappe.set_user, "Administrator")

		with self.assertRaises(frappe.PermissionError):
			cancel_shopper_order(sales_order.name)

		self.assertEqual(self.credit_notes_of(invoice_of(sales_order)), [])

	def test_a_refund_the_provider_has_not_confirmed_is_not_booked(self):
		with testing.without_commits():
			sales_order, request = self.make_gateway_order()
			self.act_as_shopper_of(sales_order)
			testing.set_next_refund_status("Pending")

			cancel_shopper_order(sales_order.name)

			self.assertEqual(self.refunds_for(sales_order), [])
			self.assertEqual(len(self.credit_notes_of(invoice_of(sales_order))), 1)
			self.act_as(COMMERA_ADMIN)
			with self.assertRaisesRegex(frappe.ValidationError, "not confirmed"):
				create_refund_payment_entry(sales_order.name)

			refund = frappe.db.get_value("Gateway Refund", {"payment_request": request.name})
			frappe.set_user("Administrator")
			with patch("frappe.enqueue", side_effect=frappe.enqueue) as enqueue:
				testing.send_refund_webhook(refund, "Processed")
			self.assertIn(
				"commera.refunds.report_unbooked",
				[call.args[0] for call in enqueue.call_args_list if call.args],
			)
			self.act_as(COMMERA_ADMIN)
			entry = create_refund_payment_entry(sales_order.name)

		self.assertEqual([row.payment_entry for row in self.gateway_refunds(request)], [entry])

	def held_by_someone_else(self, sales_order):
		refunds.release_order(sales_order.name)
		other = FileLock(refunds.get_lock_path(sales_order.name))
		other.acquire(timeout=0)
		self.addCleanup(other.release)

	# //// Neoffice — one money gesture at a time on an order: a second one would pay the same note twice.
	def test_a_second_gesture_on_an_order_is_refused_while_one_runs(self):
		sales_order = self.make_paid_order()
		self.held_by_someone_else(sales_order)
		self.act_as(COMMERA_ADMIN)

		with self.assertRaisesRegex(frappe.ValidationError, "Another operation"):
			create_refund_payment_entry(sales_order.name)
		with self.assertRaisesRegex(frappe.ValidationError, "Another operation"):
			mark_processing(sales_order.name)
		self.act_as_shopper_of(sales_order)
		with self.assertRaisesRegex(frappe.ValidationError, "Another operation"):
			cancel_shopper_order(sales_order.name)

	def test_a_closed_order_is_not_cancelled_by_the_shopper(self):
		sales_order = self.make_paid_order()
		sales_order.update_status("Closed")
		self.act_as_shopper_of(sales_order)

		with self.assertRaisesRegex(frappe.ValidationError, "closed"):
			cancel_shopper_order(sales_order.name)

		self.assertEqual(self.credit_notes_of(invoice_of(sales_order)), [])

	def test_a_cancel_leaves_no_note_open_beside_an_unpaid_invoice(self):
		sales_order = self.make_cod_order()
		create_sales_invoice(sales_order, "COD", 0, None)
		note = make_sales_return(invoice_of(sales_order))
		note.items[0].qty = -1
		note.update_outstanding_for_self = 1
		note.insert(ignore_permissions=True)
		note.submit()
		self.act_as_shopper_of(sales_order)

		cancel_shopper_order(sales_order.name)

		open_amounts = frappe.get_all(
			"Sales Invoice",
			filters={"customer": sales_order.customer, "docstatus": 1},
			pluck="outstanding_amount",
		)
		self.assertEqual([flt(amount) for amount in open_amounts if flt(amount)], [])

	# //// Neoffice — a price given back on every unit leaves no quantity to credit the rest with.
	def test_a_cancel_the_credit_notes_cannot_finish_is_refused_before_money_moves(self):
		sales_order = self.make_paid_order()
		credit_part_of(sales_order, flt(sales_order.grand_total) / 4)
		self.act_as_shopper_of(sales_order)

		with self.assertRaisesRegex(frappe.ValidationError, "finish the credit"):
			cancel_shopper_order(sales_order.name)

		self.assertEqual(self.refunds_for(sales_order), [])
		self.assertEqual(frappe.db.get_value("Sales Order", sales_order.name, "docstatus"), 1)

	def test_a_paid_order_can_be_cancelled_and_is_refunded(self):
		sales_order = self.make_paid_order()
		invoice_name = frappe.get_all(
			"Sales Invoice Item", filters={"sales_order": sales_order.name}, pluck="parent", limit=1
		)[0]
		capture_name = get_order_payments(sales_order.name)[0].name

		failed_entry = create_refund_payment_entry(sales_order.name)
		request = self.make_refund_request(sales_order, refunded=0)
		frappe.get_doc(
			{
				"doctype": "Gateway Refund",
				"name": frappe.generate_hash(length=12),
				"payment_request": request.name,
				"payment_entry": failed_entry,
				"status": "Failed",
				"amount": sales_order.grand_total,
			}
		).db_insert()
		self.assertEqual(
			get_sales_order_refund_status(sales_order.name)["refundable_amount"], flt(sales_order.grand_total)
		)

		self.cancel_and_give_back(sales_order)  # //// Neoffice

		# //// Neoffice — the invoice stays, a credit note undoes it, and ERPNext closes the order.
		order_row = frappe.db.get_value(
			"Sales Order",
			sales_order.name,
			["docstatus", "status", "custom_ecommerce_status"],
			as_dict=True,
		)
		self.assertEqual(
			(order_row.docstatus, order_row.status, order_row.custom_ecommerce_status),
			(1, "Closed", "Cancelled"),
		)
		self.assertEqual(frappe.db.get_value("Sales Invoice", invoice_name, "docstatus"), 1)
		self.assertEqual(len(self.credit_notes_of(invoice_name)), 1)
		self.assertEqual(flt(frappe.db.get_value("Sales Invoice", invoice_name, "outstanding_amount")), 0)
		self.assertTrue(
			frappe.db.exists(
				"Payment Entry Reference", {"parent": capture_name, "reference_name": invoice_name}
			),
			"the capture stays on its invoice",
		)
		self.assertEqual(frappe.db.get_value("Payment Entry", capture_name, "docstatus"), 1)
		self.assertEqual(frappe.db.get_value("Payment Entry", failed_entry, "docstatus"), 2)
		refunds = self.refunds_for(sales_order)
		self.assertEqual(len(refunds), 1)
		self.assertAlmostEqual(flt(refunds[0].paid_amount), flt(sales_order.grand_total))
		self.assertEqual(refunds[0].reference_no, self.gateway_reference)

	def test_booked_capture_is_recovered_by_name_even_with_a_duplicate_reference(self):
		order = make_order_totalling(100)
		self.gateway_reference = f"zz_session_{frappe.generate_hash(length=10)}"
		request = self.make_refund_request(order, refunded=0)
		invoice = create_sales_invoice(order, GATEWAY, 100, self.gateway_reference, gateway_request=request)
		capture = get_order_payments(order.name)[0].name
		self.assertEqual(request.reload().capture_payment_entry, capture)

		unlink_ref_doc_from_payment_entries(invoice)
		duplicate = frappe.copy_doc(frappe.get_doc("Payment Entry", capture))
		# //// Neoffice — the capture is booked for its order; a duplicate carrying that booking would be the order's too.
		duplicate.update({"name": frappe.generate_hash(length=12), "docstatus": 1, SALES_ORDER_FIELD: None})
		duplicate.db_insert()
		self.assertEqual([entry.name for entry in get_order_payments(order.name)], [capture])

	def test_legacy_recovery_refuses_a_receipt_allocated_to_another_order(self):
		order = make_order_totalling(100)
		other_order = make_order_totalling(100)
		other_order.db_set("customer", order.customer)
		self.gateway_reference = f"zz_session_{frappe.generate_hash(length=10)}"
		self.make_refund_request(order, refunded=0)
		create_sales_invoice(other_order, GATEWAY, 100, self.gateway_reference)
		order.cancel()

		status = get_sales_order_refund_status(order.name)
		self.assertFalse(status["can_refund"])
		self.assertIn("gateway receipt", status["reason"])

	def test_legacy_recovery_refuses_ambiguous_unallocated_receipts(self):
		order = self.make_paid_order(make_order_totalling(100))
		capture = self.cancel_the_legacy_way(order)  # //// Neoffice
		request = self.make_refund_request(order, refunded=0)
		self.record_failed_payout(request, self.refunds_for(order)[0].name)

		duplicate = frappe.copy_doc(capture)
		duplicate.update(
			{"name": frappe.generate_hash(length=12), "docstatus": 1, "creation": capture.creation}
		)
		duplicate.db_insert()
		self.assertEqual(get_order_payments(order.name), [])
		# //// Neoffice — money tied to no order is refused first (refunds.require_no_loose_money), whatever receipt it is.
		with self.assertRaisesRegex(frappe.ValidationError, "gateway receipt|tied to no order"):
			create_refund_payment_entry(order.name)

	def test_legacy_recovery_refuses_a_replacement_with_the_same_reference(self):
		order = self.make_paid_order(make_order_totalling(100))
		capture = self.cancel_the_legacy_way(order)  # //// Neoffice
		request = self.make_refund_request(order, refunded=0)
		self.record_failed_payout(request, self.refunds_for(order)[0].name)
		capture.reload().cancel()

		unrelated = frappe.copy_doc(capture)
		unrelated.update(
			{"name": frappe.generate_hash(length=12), "docstatus": 1, "creation": capture.creation}
		)
		unrelated.db_insert()

		with self.assertRaisesRegex(frappe.ValidationError, "gateway receipt"):
			create_refund_payment_entry(order.name)

	def test_a_cancelled_recorded_capture_can_be_retried_through_its_amendment(self):
		order = self.make_paid_order(make_order_totalling(100))
		capture = self.cancel_the_legacy_way(order)  # //// Neoffice
		request = self.make_refund_request(order, refunded=0)
		request.db_set("capture_payment_entry", capture.name)
		self.record_failed_payout(request, self.refunds_for(order)[0].name)
		capture.reload().cancel()

		# //// Neoffice — money tied to no order is refused first (refunds.require_no_loose_money), whatever receipt it is.
		with self.assertRaisesRegex(
			frappe.ValidationError, "no verified submitted replacement|tied to no order"
		):
			create_refund_payment_entry(order.name)

		amendment = frappe.copy_doc(capture)
		amendment.docstatus = 0
		amendment.amended_from = capture.name
		amendment.insert()
		amendment.submit()

		self.assertEqual(
			[row.name for row in get_order_payments(order.name, for_update=True)], [amendment.name]
		)
		self.assertTrue(get_sales_order_refund_status(order.name)["can_refund"])
		# //// Neoffice — as upstream: the amendment is the order's money and goes back.
		self.assertTrue(create_refund_payment_entry(order.name))

	def test_a_recorded_capture_does_not_hide_a_second_legacy_capture(self):
		order = self.make_paid_order(make_order_totalling(100))
		capture = self.cancel_the_legacy_way(order)  # //// Neoffice
		legacy_request = self.make_refund_request(order, refunded=0)
		self.record_failed_payout(legacy_request, self.refunds_for(order)[0].name)

		recorded_capture = frappe.copy_doc(capture.reload())
		self.gateway_reference = f"zz_session_{frappe.generate_hash(length=10)}"
		recorded_capture.update(
			{"name": frappe.generate_hash(length=12), "docstatus": 1, "reference_no": self.gateway_reference}
		)
		recorded_capture.db_insert()
		request = self.make_refund_request(order, refunded=0)
		request.db_set("capture_payment_entry", recorded_capture.name)

		self.assertCountEqual(
			[row.name for row in get_order_payments(order.name, for_update=True)],
			[capture.name, recorded_capture.name],
		)

	# //// Neoffice — an order cancelled before invoices were credited, as upstream cancelled it and as older orders
	# still stand: its invoice cancelled and unlinked, its money paid out bare. A cancel now credits the invoice.
	def cancel_the_legacy_way(self, order):
		capture = frappe.get_doc("Payment Entry", get_order_payments(order.name)[0].name)
		invoice = frappe.get_doc("Sales Invoice", invoice_of(order))
		unlink_ref_doc_from_payment_entries(invoice)
		invoice.cancel()
		order.reload().cancel()
		submit_refund_payment_entry(order.name, capture, flt(order.grand_total))
		# Such entries were booked before the order was kept on them: the order no longer finds its receipt.
		self.forget_the_order_of_its_entries(order)
		return capture.reload()

	def record_failed_payout(self, request, payment_entry):
		frappe.get_doc(
			{
				"doctype": "Gateway Refund",
				"name": frappe.generate_hash(length=12),
				"payment_request": request.name,
				"payment_entry": payment_entry,
				"status": "Failed",
				"amount": request.amount,
			}
		).db_insert()

	def test_retry_cleanup_sees_a_failed_payout_committed_after_its_snapshot(self):
		# //// Neoffice — callbacks a test before this one left pending (its transaction control was off) are not run
		# here: they would reach the real queue with that test's stand-ins.
		frappe.db.after_rollback.reset()
		clear_realtime_log()  # what emptied it is gone: it would grow, and slow every save, until the end of the suite
		frappe.db.rollback()
		if frappe.db.db_type != "mariadb" or not frappe.db.sql(
			"SHOW SESSION VARIABLES LIKE 'innodb_snapshot_isolation'"
		):
			self.skipTest("MariaDB snapshot isolation is unavailable")
		frappe.db.sql("SET SESSION innodb_snapshot_isolation = ON")
		self.addCleanup(frappe.db.sql, "SET SESSION innodb_snapshot_isolation = DEFAULT")
		entry_name, refund_name = (frappe.generate_hash(length=12) for _ in range(2))
		capture = frappe._dict(
			reference_no=entry_name,
			mode_of_payment=GATEWAY,
			party_type="Customer",
			party=entry_name,
			company=COMPANY,
		)
		request = frappe._dict(name=refund_name, order_ref=entry_name, gateway=GATEWAY)
		frappe.db.get_value("Payment Entry", entry_name)
		try:
			commit_on_other_connection(
				"""insert into `tabPayment Entry`
				(name, docstatus, payment_type, reference_no, mode_of_payment, party_type, party, company)
				values (%s, 1, 'Pay', %s, %s, 'Customer', %s, %s)""",
				entry_name,
				capture.reference_no,
				capture.mode_of_payment,
				capture.party,
				capture.company,
			)
			commit_on_other_connection(
				"""insert into `tabGateway Refund` (name, status, payment_entry, payment_request)
				values (%s, 'Failed', %s, %s)""",
				refund_name,
				entry_name,
				request.name,
			)
			payout = Mock()
			with patch.object(frappe, "get_doc", return_value=payout) as get_doc:
				cancel_failed_refund_entries(capture, [request])
			get_doc.assert_called_once_with("Payment Entry", entry_name, for_update=True)
			payout.cancel.assert_called_once_with()
		finally:
			frappe.db.rollback()
			commit_on_other_connection("delete from `tabGateway Refund` where name = %s", refund_name)
			commit_on_other_connection("delete from `tabPayment Entry` where name = %s", entry_name)

	def test_a_payout_that_fails_during_cancellation_can_be_retried_once(self):
		order = self.make_paid_order(make_order_totalling(100))
		request = self.make_refund_request(order, refunded=0)
		request.db_set({"status": "Paid", "currency_code": order.currency})
		gateway = Mock()
		# //// Neoffice — a refusal: any other error leaves the money in doubt (lost_refunds.py), where upstream asks again.
		gateway.refund_payment.side_effect = frappe.ValidationError("gateway down")
		with (
			patch.object(GatewayPaymentRequest, "get_gateway_settings", return_value=gateway),
			# The gateway engine commits around the payout; the test transaction stands in for that.
			patch.object(frappe.db, "commit"),
		):
			with self.assertRaisesRegex(frappe.ValidationError, "gateway down"):  # //// Neoffice
				cancel_shopper_order(order.name)
			# //// Neoffice — the provider is asked before the order is touched: its refusal leaves the order as it
			# was, and nothing is booked (upstream cancels the order and books the payout first).
			self.assertEqual(frappe.db.get_value("Sales Order", order.name, ["docstatus", "status"])[0], 1)
			self.assertEqual(self.credit_notes_of(invoice_of(order)), [])
			self.assertEqual(self.refunds_for(order), [])
			self.assertEqual(self.gateway_refund_statuses(request), ["Failed"])

			status = get_sales_order_refund_status(order.name)
			self.assertTrue(status["can_refund"])
			self.assertEqual(status["refundable_amount"], 100)

			gateway.refund_payment.side_effect = None
			# //// Neoffice — the provider's yes is booked on the request, which saves with its gateway's profile found.
			# //// Not M-Pesa's: its refunds are made by hand (is_manual_refund_gateway), and this profile outlives the test.
			if not frappe.db.exists("Payment Gateway Profile", GATEWAY):
				frappe.get_doc(
					{
						"doctype": "Payment Gateway Profile",
						"name": GATEWAY,
						"gateway_settings": "Stripe Gateway Settings",  # //// Neoffice — not M-Pesa's, see above
					}
				).db_insert()
			# //// Neoffice — a refund is booked once the provider confirms it.
			gateway.refund_payment.return_value = {
				"refund_id": f"re_zz_{frappe.generate_hash(length=10)}",
				"status": "processed",
			}
			create_refund_payment_entry(order.name)
			with self.assertRaisesRegex(frappe.ValidationError, "cannot be refunded"):
				create_refund_payment_entry(order.name)

			# //// Neoffice — confirmed, so nothing is awaited (upstream books a refund the provider still holds), and the
			# //// refund is announced once however often the provider says it again.
			self.assertFalse(get_sales_order_refund_status(order.name)["pending"])
			refund = frappe.get_last_doc("Gateway Refund", filters={"payment_request": request.name})
			for _ in range(2):
				order.run_method("on_refund_update", refund)
			self.assertEqual(
				frappe.db.count("Commera Event", {"reference_name": order.name, "event": "order_refunded"}), 1
			)
			request.db_set({"refund_amount": 100, "status": "Refunded"})
			with self.assertRaisesRegex(frappe.ValidationError, "cannot be refunded"):
				create_refund_payment_entry(order.name)

		self.assertEqual(gateway.refund_payment.call_count, 2)
		self.assertEqual(sorted(self.gateway_refund_statuses(request)), ["Failed", "Processed"])
		self.assertEqual([flt(refund.paid_amount) for refund in self.refunds_for(order)], [100])

	def gateway_refund_statuses(self, request):
		return frappe.get_all("Gateway Refund", filters={"payment_request": request.name}, pluck="status")

	def test_the_customer_owes_nothing_after_a_cancelled_paid_order(self):
		sales_order = self.make_paid_order()

		# //// Neoffice — the books of the customer, read twice: after the cancel, then after the merchant's refund.
		def owed_by_the_customer() -> float:
			ledger = frappe.get_all(
				"GL Entry",
				filters={"party_type": "Customer", "party": sales_order.customer, "is_cancelled": 0},
				fields=["debit", "credit"],
			)
			self.assertTrue(ledger)
			return sum(flt(row.debit) - flt(row.credit) for row in ledger)

		cancel_shopper_order(sales_order.name)

		# //// Neoffice — the money nobody has sent back is the shop's debt, in the customer's account, until it is.
		self.assertAlmostEqual(owed_by_the_customer(), -flt(sales_order.grand_total))
		self.act_as(COMMERA_ADMIN)
		create_refund_payment_entry(sales_order.name)
		self.assertAlmostEqual(owed_by_the_customer(), 0)

	def test_an_order_being_packed_is_refused_before_any_refund(self):
		sales_order = self.make_paid_order()
		delivery_note = make_delivery_note(sales_order.name)
		delivery_note.flags.ignore_permissions = True
		delivery_note.insert()

		with self.assertRaises(frappe.ValidationError):
			cancel_shopper_order(sales_order.name)
		self.assertEqual(self.refunds_for(sales_order), [])
		self.assertEqual(frappe.db.get_value("Sales Order", sales_order.name, "docstatus"), 1)

	def test_a_cod_order_is_cancelled_without_a_refund(self):
		sales_order = self.make_cod_order()

		cancel_shopper_order(sales_order.name)

		self.assertEqual(frappe.db.get_value("Sales Order", sales_order.name, "docstatus"), 2)
		self.assertEqual(self.refunds_for(sales_order), [])

	def test_a_cancelled_order_reads_cancelled_straight_away(self):
		sales_order = self.make_cod_order()

		cancel_shopper_order(sales_order.name)

		self.assertEqual(
			frappe.db.get_value("Sales Order", sales_order.name, "custom_ecommerce_status"), "Cancelled"
		)

	# //// Neoffice — money nothing ties to an order (an older entry, a transfer for several orders, a journal
	# //// entry) may be this order's: nothing is given back or cancelled until it is tied in ERPNext.
	def forget_the_order_of_its_entries(self, sales_order):
		"""As an entry booked before the order was kept on it."""
		frappe.db.set_value("Payment Entry", {SALES_ORDER_FIELD: sales_order.name}, SALES_ORDER_FIELD, None)

	def return_one_unit(self, sales_order) -> str:
		returned = make_sales_return(invoice_of(sales_order))
		returned.items[0].qty = -1
		returned.insert(ignore_permissions=True)
		returned.submit()
		return returned.name

	def refund_at_the_desk(self, note: str):
		with acting_as("accountant"):
			entry = get_payment_entry("Sales Invoice", note, bank_account=CASH_ACCOUNT)
			entry.reference_no = f"zz_desk_{frappe.generate_hash(length=10)}"
			entry.reference_date = frappe.utils.nowdate()
			entry.insert()
			entry.submit()

	def refund_by_journal(self, note: str, amount: float):
		customer, receivable = frappe.db.get_value("Sales Invoice", note, ["customer", "debit_to"])
		party = {"account": receivable, "party_type": "Customer", "party": customer}
		against = {"reference_type": "Sales Invoice", "reference_name": note}
		with acting_as("accountant"):
			journal = frappe.get_doc(
				{
					"doctype": "Journal Entry",
					"voucher_type": "Bank Entry",
					"company": COMPANY,
					"posting_date": frappe.utils.nowdate(),
					"cheque_no": f"zz_journal_{frappe.generate_hash(length=10)}",
					"cheque_date": frappe.utils.nowdate(),
					"accounts": [
						{**party, **against, "debit_in_account_currency": amount},
						{"account": CASH_ACCOUNT, "credit_in_account_currency": amount},
					],
				}
			)
			journal.insert()
			journal.submit()

	def receive_on_account(self, sales_order, amount: float, posting_date=None) -> str:
		"""Money of the customer booked against no document, as a bank import does."""
		unbilled = frappe.copy_doc(sales_order, ignore_no_copy=False)  # its customer's: party and accounts
		unbilled.delivery_date = frappe.utils.add_days(unbilled.transaction_date, 7)
		for row in unbilled.items:
			row.delivery_date = unbilled.delivery_date
		unbilled.insert(ignore_permissions=True)
		unbilled.submit()
		with acting_as("accountant"):
			entry = get_payment_entry("Sales Order", unbilled.name, bank_account=CASH_ACCOUNT)
			entry.references = []
			entry.posting_date = posting_date or frappe.utils.nowdate()
			entry.paid_amount = entry.received_amount = amount
			entry.reference_no = f"zz_account_{frappe.generate_hash(length=10)}"
			entry.reference_date = entry.posting_date
			entry.insert()
			entry.submit()
		return entry.name

	def test_a_receipt_tied_to_nothing_holds_the_cancel(self):
		with testing.without_commits():
			sales_order, request = self.make_gateway_order()
			self.forget_the_order_of_its_entries(sales_order)
			self.amend("Sales Invoice", invoice_of(sales_order))
			self.act_as_shopper_of(sales_order)

			with self.assertRaisesRegex(frappe.ValidationError, "contact the shop"):
				cancel_shopper_order(sales_order.name)

		self.assertEqual(self.gateway_refunds(request), [])
		self.assertEqual(frappe.db.get_value("Sales Order", sales_order.name, "docstatus"), 1)

	def test_a_refund_tied_to_nothing_is_not_paid_again(self):
		sales_order = self.make_paid_order()
		note = self.return_one_unit(sales_order)
		self.refund_at_the_desk(note)
		self.forget_the_order_of_its_entries(sales_order)
		self.amend("Sales Invoice", note)
		self.act_as(COMMERA_ADMIN)

		with self.assertRaisesRegex(frappe.ValidationError, "tied to no order"):
			create_refund_payment_entry(sales_order.name, amount=flt(sales_order.grand_total) / 2)

	def test_a_transfer_for_two_orders_left_loose_holds_the_cancel(self):
		first = make_test_sales_order()
		second = self.second_order_of(first)
		invoices = [self.bill_at_the_desk(order) for order in (first, second)]
		self.pay_by_bank(invoices)
		self.amend("Sales Invoice", invoices[0].name)
		self.act_as_shopper_of(first)

		with self.assertRaisesRegex(frappe.ValidationError, "contact the shop"):
			cancel_shopper_order(first.name)

		self.assertEqual(frappe.db.get_value("Sales Order", first.name, "docstatus"), 1)

	def test_a_journal_refund_that_lost_its_note_is_not_paid_again(self):
		sales_order = self.make_paid_order()
		half = flt(sales_order.grand_total) / 2
		note = self.return_one_unit(sales_order)
		self.refund_by_journal(note, half)
		self.amend("Sales Invoice", note)
		self.act_as(COMMERA_ADMIN)

		with self.assertRaisesRegex(frappe.ValidationError, "tied to no order"):
			create_refund_payment_entry(sales_order.name, amount=half)

	def test_money_on_account_holds_the_cancel_until_it_is_tied(self):
		sales_order = make_test_sales_order()
		invoice = self.bill_at_the_desk(sales_order)
		entry = self.receive_on_account(sales_order, flt(sales_order.grand_total))
		self.act_as_shopper_of(sales_order)
		with self.assertRaisesRegex(frappe.ValidationError, "contact the shop"):
			cancel_shopper_order(sales_order.name)

		with acting_as("head_accountant"):  # the merchant ties it to its invoice
			refunds.set_against(invoice.name, entry)
		self.act_as_shopper_of(sales_order)
		self.cancel_and_give_back(sales_order)  # //// Neoffice

		self.assertEqual(self.amounts_given_back(sales_order), [flt(sales_order.grand_total)])

	def test_what_was_given_back_for_a_cancelled_order_explains_no_other_money(self):
		first = make_test_sales_order()
		second = self.second_order_of(first)
		self.pay_orders_by_bank([first])
		self.act_as_shopper_of(first)
		cancel_shopper_order(first.name)
		frappe.set_user("Administrator")
		self.receive_on_account(second, flt(second.grand_total))
		self.act_as_shopper_of(second)

		with self.assertRaisesRegex(frappe.ValidationError, "contact the shop"):
			cancel_shopper_order(second.name)

	def test_an_earlier_payment_detached_from_the_order_still_holds_the_cancel(self):
		sales_order = make_test_sales_order()
		invoice = self.bill_at_the_desk(sales_order)
		yesterday = frappe.utils.add_days(sales_order.transaction_date, -1)
		entry = self.receive_on_account(sales_order, flt(sales_order.grand_total), posting_date=yesterday)
		with acting_as("head_accountant"):
			refunds.set_against(invoice.name, entry)
		self.amend("Sales Invoice", invoice.name)
		self.act_as_shopper_of(sales_order)

		with self.assertRaisesRegex(frappe.ValidationError, "contact the shop"):
			cancel_shopper_order(sales_order.name)

	# //// Neoffice — what a cancel frees from a shared transfer stays that order's, never an allowance.
	def cancel_one_order_of_a_shared_transfer(self) -> tuple:
		"""One transfer for two orders, one of them cancelled by its shopper: its part is freed and given back."""
		first = make_test_sales_order()
		second = self.second_order_of(first)
		later = self.second_order_of(first)
		self.pay_orders_by_bank([first, second])
		transfer = frappe.db.get_value("Payment Entry Reference", {"reference_name": first.name}, "parent")
		self.act_as_shopper_of(first)
		cancel_shopper_order(first.name)
		frappe.set_user("Administrator")
		return later, transfer

	def test_money_freed_by_a_cancel_covers_no_untied_refund(self):
		later, _transfer = self.cancel_one_order_of_a_shared_transfer()
		sales_order = self.make_paid_order(later)
		half = flt(sales_order.grand_total) / 2
		note = self.return_one_unit(sales_order)
		self.refund_by_journal(note, half)
		self.amend("Sales Invoice", note)
		self.act_as(COMMERA_ADMIN)

		with self.assertRaisesRegex(frappe.ValidationError, "tied to no order"):
			create_refund_payment_entry(sales_order.name, amount=half)

	def test_money_freed_by_a_cancel_explains_no_later_receipt(self):
		later, transfer = self.cancel_one_order_of_a_shared_transfer()
		yesterday = frappe.utils.add_days(later.transaction_date, -1)
		old = {"posting_date": yesterday, "modified": yesterday}  # as a transfer of long ago
		frappe.db.set_value("Payment Entry", transfer, old, update_modified=False)
		self.bill_at_the_desk(later)
		self.receive_on_account(later, flt(later.grand_total))
		self.act_as_shopper_of(later)

		with self.assertRaisesRegex(frappe.ValidationError, "contact the shop"):
			cancel_shopper_order(later.name)

	def test_money_on_account_from_before_the_order_holds_nothing(self):
		sales_order = self.make_paid_order()
		yesterday = frappe.utils.add_days(sales_order.transaction_date, -1)
		credit = self.receive_on_account(sales_order, 7, posting_date=yesterday)
		frappe.db.set_value(
			"Payment Entry", credit, "modified", yesterday, update_modified=False
		)  # untouched
		self.act_as_shopper_of(sales_order)

		self.cancel_and_give_back(sales_order)  # //// Neoffice

		self.assertEqual(self.amounts_given_back(sales_order), [flt(sales_order.grand_total)])


# //// Neoffice
def invoice_of(sales_order) -> str:
	filters = {"sales_order": sales_order.name, "docstatus": 1}
	billed = frappe.get_all("Sales Invoice Item", filters=filters, pluck="parent")
	return frappe.get_all("Sales Invoice", filters={"name": ["in", billed], "is_return": 0}, pluck="name")[0]


def credit_part_of(sales_order, amount: float) -> str:
	"""The merchant's own credit note on the invoice: a price given back, no goods."""
	# //// Neoffice — the merchant's credit note is made by the system, whoever the test acts as (a staff user may
	# not read the invoice).
	user = frappe.session.user
	frappe.set_user("Administrator")
	try:
		note = make_sales_return(invoice_of(sales_order))
	finally:
		frappe.set_user(user)
	# //// Neoffice — a credit above the first line's worth runs on to the next ones, none above its own rate.
	left, given_lines = flt(amount), []
	for item in note.items:
		quantity = abs(flt(item.qty))
		given = min(left, quantity * flt(item.rate))
		if given <= 0:
			break
		item.rate = item.price_list_rate = given / quantity
		given_lines.append(item)
		left -= given
	note.set("items", given_lines)
	note.set("taxes", [])
	# //// Neoffice — saved and submitted by the system too: the party's account is not the staff user's to read.
	frappe.set_user("Administrator")
	try:
		note.insert(ignore_permissions=True)
		note.submit()
	finally:
		frappe.set_user(user)
	return note.name


# //// Neoffice — a part of the money goes back against the merchant's credit note (a full refund makes its own),
# //// so a test of a part refund gives the note first.
def refund_part(sales_order, amount: float) -> str:
	credit_part_of(sales_order, amount)
	return create_refund_payment_entry(sales_order.name, amount)
