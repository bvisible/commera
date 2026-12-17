# Copyright (c) 2026, company@bwhstudios.com and Contributors
# Refunds are the money path: these run the real capture chain (Sales Order -> Sales Invoice ->
# Payment Entry) rather than hand-building a Payment Entry, because the bug under test was that the
# refund lookup never matched what that chain actually writes.

from unittest.mock import patch

import frappe
from bwh_payments_core import testing  # //// Neoffice — a gateway that answers, for the provider's side
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry  # //// Neoffice
from filelock import FileLock  # //// Neoffice
from frappe.core.doctype.user_permission.test_user_permission import create_user  # //// Neoffice
from frappe.tests import IntegrationTestCase
from frappe.utils.data import flt
from frappe.utils.file_lock import release_document_locks

from commera import refunds  # //// Neoffice
from commera.api.admin.fulfilment import (  # //// Neoffice
	fulfil_items,  # //// Neoffice
	mark_processing,
	record_payment,
)
from commera.api.admin.orders import (  # //// Neoffice
	describe_payment_state,
	get_order,
	read_order,
	read_paid_orders,
)
from commera.api.orders import (
	cancel_order,
	create_refund_payment_entry,
	get_order_payments,
	get_refund_status,  # //// Neoffice
	get_sales_order_refund_status,
)
from commera.api.payments import create_sales_invoice
from commera.commera_b2b.customizations import SALES_ORDER_FIELD  # //// Neoffice
from commera.compat import make_sales_invoice, make_sales_return  # //// Neoffice
from commera.roles import COMMERA_ADMIN  # //// Neoffice
from commera.sdk import STORE_ORDER_TYPE  # //// Neoffice
from commera.tests.test_admin_orders import COMPANY, acting_as, make_test_sales_order
from commera.utils import get_rounded_or_grand_total

try:
	from erpnext.selling.doctype.sales_order.mapper import make_delivery_note
except ImportError:
	from erpnext.selling.doctype.sales_order.sales_order import make_delivery_note

GATEWAY = "ZZ Refund Gateway"
CASH_ACCOUNT = "Cash - LSD"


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
		frappe.db.commit()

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
		frappe.db.commit()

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

	# //// Neoffice — a cancel pays out only what a provider gave back. Money nobody has sent back (a transfer,
	# //// a payment the merchant recorded) stays the order's under a credit note: the merchant gives it back once
	# //// it is sent, which is what this does for the shopper's cancel.
	def cancel_and_give_back(self, order):
		shopper = frappe.session.user
		cancel_order(order.name)
		frappe.set_user("Administrator")
		self.act_as(COMMERA_ADMIN)
		if get_sales_order_refund_status(order.name)["can_refund"]:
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

	def test_a_refund_reports_it(self):
		sales_order = self.make_paid_order()
		with patch("commera.api.orders.telemetry.capture") as capture:
			create_refund_payment_entry(sales_order.name)

		capture.assert_called_once_with("refund_issued")

	def test_a_refused_refund_reports_nothing(self):
		sales_order = self.make_paid_order()
		with (
			patch("commera.api.orders.telemetry.capture") as capture,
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
		cancel_order(second.name)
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
		# A real second refund arrives in a separate request, whose commit released the first one's
		# lock; this test never commits, so it has to stand in for that.
		release_document_locks()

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
		request.reload()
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
				cancel_order(sales_order.name)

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

	def test_a_refund_on_another_order_is_not_counted(self):
		"""Two orders paid through the same gateway carry different sessions; matching on the mode of
		payment alone would let one order's payout make another look refunded."""
		refunded_order = self.make_paid_order()
		create_refund_payment_entry(refunded_order.name)
		other_order = self.make_paid_order()

		status = get_sales_order_refund_status(other_order.name)

		self.assertTrue(status["can_refund"])
		self.assertEqual(status["amount_refunded"], 0.0)

	def refunds_for(self, sales_order):
		return frappe.get_all(
			"Payment Entry",
			filters={"payment_type": "Pay", "party": sales_order.customer, "docstatus": 1},
			fields=["paid_amount", "reference_no"],
		)

	# //// Neoffice — cancelled by a credit note, the order still reads as cancelled to the shop.
	def test_an_invoiced_order_cancelled_unpaid_reads_cancelled_to_the_shop(self):
		sales_order = self.make_cod_order()
		create_sales_invoice(sales_order, "COD", 0, None)
		self.act_as_shopper_of(sales_order)

		cancel_order(sales_order.name)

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

			def spy(*args, order=sales_order.name, ask=refunds.ask_the_provider, seen=held):
				seen.append(refunds.is_held(order))  # //// Neoffice — the order's money lock
				return ask(*args)

			with patch("commera.refunds.ask_the_provider", side_effect=spy):
				cancel_order(sales_order.name)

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

		# //// Neoffice — the pending refund already holds the money.
		with self.assertRaisesRegex(frappe.ValidationError, "exceeds the remaining"):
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
				with self.assertRaises(RuntimeError):
					cancel_order(sales_order.name)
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

	def test_a_credit_note_already_paid_back_is_not_paid_again(self):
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

		cancel_order(sales_order.name)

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

			cancel_order(sales_order.name)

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
		sales_order = self.make_paid_order(sales_order)
		books = frappe.db.get_value("Company", COMPANY, "default_currency")
		self.act_as(COMMERA_ADMIN)

		status = get_sales_order_refund_status(sales_order.name)
		create_refund_payment_entry(sales_order.name)

		self.assertEqual(status["currency"], books)
		self.assertAlmostEqual(status["refundable_amount"], flt(sales_order.base_grand_total))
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
			cancel_order(sales_order.name)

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
		self.cancel_and_give_back(first)  # //// Neoffice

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

			cancel_order(sales_order.name)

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
			cancel_order(first.name)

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

		def spy(order_id, capture, amount, ask=refunds.ask_the_provider):
			asked.append(flt(amount, 2))
			return ask(order_id, capture, amount)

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
		cancel_order(first.name)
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

		cancel_order(first.name)
		frappe.set_user("Administrator")

		status = get_refund_status(first.name)
		left = status["refundable_amount"] if status["can_refund"] else 0
		given = sum(flt(row.paid_amount) for row in self.refunds_for(first))
		self.assertAlmostEqual(given + left, total)

	# //// Neoffice — a cancelled order that holds the shopper's money is seen as paid, not as never charged.
	def test_the_list_sees_the_money_a_cancelled_unbilled_order_holds(self):
		sales_order = make_test_sales_order()
		self.pay_advance(sales_order, flt(sales_order.grand_total))
		self.act_as_shopper_of(sales_order)
		cancel_order(sales_order.name)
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

	# //// Neoffice — a credit note that owes the whole order keeps its goods in the shop, reopened or not.
	def test_a_cancelled_order_credited_in_full_is_not_shipped_when_reopened(self):
		sales_order = self.make_paid_order()
		self.act_as_shopper_of(sales_order)
		cancel_order(sales_order.name)
		frappe.set_user("Administrator")
		frappe.get_doc("Sales Order", sales_order.name).update_status("Draft")  # the merchant reopens it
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
		cancel_order(first.name)
		frappe.set_user("Administrator")
		frappe.get_doc("Sales Order", first.name).update_status("Draft")  # the merchant reopens it
		self.act_as(COMMERA_ADMIN)

		with self.assertRaisesRegex(frappe.ValidationError, "refunded in full"):
			fulfil_items(first.name)

	def test_a_shared_invoice_still_owed_in_full_takes_the_money_of_the_cancelled_order(self):
		first = make_test_sales_order()
		second = self.second_order_of(first)
		invoice = self.invoice_for_both(first, second)
		self.pay_on_invoice(invoice, flt(first.grand_total))
		self.act_as_shopper_of(first)

		cancel_order(first.name)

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
			cancel_order(sales_order.name)

		self.assertEqual(self.credit_notes_of(invoice_of(sales_order)), [])

	def test_a_refund_the_provider_has_not_confirmed_is_not_booked(self):
		with testing.without_commits():
			sales_order, request = self.make_gateway_order()
			self.act_as_shopper_of(sales_order)
			testing.set_next_refund_status("Pending")

			cancel_order(sales_order.name)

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
			cancel_order(sales_order.name)

	def test_a_closed_order_is_not_cancelled_by_the_shopper(self):
		sales_order = self.make_paid_order()
		sales_order.update_status("Closed")
		self.act_as_shopper_of(sales_order)

		with self.assertRaisesRegex(frappe.ValidationError, "closed"):
			cancel_order(sales_order.name)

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

		cancel_order(sales_order.name)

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
			cancel_order(sales_order.name)

		self.assertEqual(self.refunds_for(sales_order), [])
		self.assertEqual(frappe.db.get_value("Sales Order", sales_order.name, "docstatus"), 1)

	def test_a_paid_order_can_be_cancelled_and_is_refunded(self):
		sales_order = self.make_paid_order()
		invoice_name = frappe.get_all(
			"Sales Invoice Item", filters={"sales_order": sales_order.name}, pluck="parent", limit=1
		)[0]
		capture_name = get_order_payments(sales_order.name)[0].name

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
		refunds = self.refunds_for(sales_order)
		self.assertEqual(len(refunds), 1)
		self.assertAlmostEqual(flt(refunds[0].paid_amount), flt(sales_order.grand_total))
		self.assertEqual(refunds[0].reference_no, self.gateway_reference)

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

		cancel_order(sales_order.name)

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
			cancel_order(sales_order.name)
		self.assertEqual(self.refunds_for(sales_order), [])
		self.assertEqual(frappe.db.get_value("Sales Order", sales_order.name, "docstatus"), 1)

	def test_a_cod_order_is_cancelled_without_a_refund(self):
		sales_order = self.make_cod_order()

		cancel_order(sales_order.name)

		self.assertEqual(frappe.db.get_value("Sales Order", sales_order.name, "docstatus"), 2)
		self.assertEqual(self.refunds_for(sales_order), [])

	def test_a_cancelled_order_reads_cancelled_straight_away(self):
		sales_order = self.make_cod_order()

		cancel_order(sales_order.name)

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
				cancel_order(sales_order.name)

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
			cancel_order(first.name)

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
			cancel_order(sales_order.name)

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
		cancel_order(first.name)
		frappe.set_user("Administrator")
		self.receive_on_account(second, flt(second.grand_total))
		self.act_as_shopper_of(second)

		with self.assertRaisesRegex(frappe.ValidationError, "contact the shop"):
			cancel_order(second.name)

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
			cancel_order(sales_order.name)

	# //// Neoffice — what a cancel frees from a shared transfer stays that order's, never an allowance.
	def cancel_one_order_of_a_shared_transfer(self) -> tuple:
		"""One transfer for two orders, one of them cancelled by its shopper: its part is freed and given back."""
		first = make_test_sales_order()
		second = self.second_order_of(first)
		later = self.second_order_of(first)
		self.pay_orders_by_bank([first, second])
		transfer = frappe.db.get_value("Payment Entry Reference", {"reference_name": first.name}, "parent")
		self.act_as_shopper_of(first)
		cancel_order(first.name)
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
			cancel_order(later.name)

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
	note = make_sales_return(invoice_of(sales_order))
	rate = amount / abs(flt(note.items[0].qty))
	note.items[0].rate = rate
	note.items[0].price_list_rate = rate
	note.set("taxes", [])
	note.insert(ignore_permissions=True)
	note.submit()
	return note.name
