# //// Neoffice — added file (no upstream equivalent). The money of a shop order, booked the ERP's way.
"""A Payment Entry when the money arrives, a credit note when it goes back, on the accounts of their channel."""

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils.data import flt

from commera.api.admin.fulfilment import record_payment
from commera.core import COD_PAYMENT_MODE
from commera.migrate import add_payment_mode
from commera.orders.invoicing import get_order_due, invoice_cod_order  # //// Neoffice — moved by upstream
from commera.sdk import STORE_ORDER_TYPE  # //// Neoffice — commera.utils no longer imports it (status moved)
from commera.tests.test_admin_orders import COMPANY, acting_as, make_test_sales_order
from commera.tests.test_swiss_payments import ensure_bank_account


def get_mode_account(mode_of_payment: str) -> str | None:
	return frappe.db.get_value(
		"Mode of Payment Account", {"parent": mode_of_payment, "company": COMPANY}, "default_account"
	)


def get_account_type(account: str) -> str | None:
	return frappe.db.get_value("Account", account, "account_type")


def make_cod_order():
	order = make_test_sales_order(submit=False, order_type=STORE_ORDER_TYPE)
	order.custom_ecommerce_payment_mode = COD_PAYMENT_MODE
	order.submit()
	return order


def get_receipts(order) -> list:
	invoices = frappe.get_all("Sales Invoice Item", filters={"sales_order": order.name}, pluck="parent")
	return frappe.get_all(
		"Payment Entry Reference",
		filters={"reference_name": ("in", [order.name, *invoices]), "docstatus": 1},
		pluck="parent",
	)


class TestMoneyAccounts(IntegrationTestCase):
	def setUp(self):
		ensure_bank_account()
		self.cash = frappe.get_cached_value("Company", COMPANY, "default_cash_account")

	def test_an_online_gateway_never_books_to_the_cash_drawer(self):
		add_payment_mode("ZZ Online Gateway", "Bank")

		account = get_mode_account("ZZ Online Gateway")
		self.assertNotEqual(account, self.cash)
		self.assertEqual(get_account_type(account), "Bank")

	def test_a_gateway_left_on_the_cash_drawer_is_moved(self):
		frappe.get_doc(
			{
				"doctype": "Mode of Payment",
				"mode_of_payment": "ZZ Old Gateway",
				"type": "Bank",
				"accounts": [{"company": COMPANY, "default_account": self.cash}],
			}
		).insert(ignore_permissions=True)

		add_payment_mode("ZZ Old Gateway", "Bank")

		self.assertEqual(get_account_type(get_mode_account("ZZ Old Gateway")), "Bank")

	def test_a_bank_transfer_is_never_booked_to_the_cash_drawer(self):
		order = make_test_sales_order()

		with acting_as("client_admin"):
			entry = record_payment(order.name, 1, "Bank transfer")["payment_entry"]

		paid_to = frappe.db.get_value("Payment Entry", entry, "paid_to")
		self.assertEqual(get_account_type(paid_to), "Bank")


class TestCashOnDelivery(IntegrationTestCase):
	def test_delivery_bills_the_order_and_books_no_money(self):
		order = make_cod_order()

		with acting_as("warehouse"):
			invoice_cod_order(order.name)

		self.assertTrue(frappe.db.exists("Sales Invoice Item", {"sales_order": order.name, "docstatus": 1}))
		self.assertEqual(get_receipts(order), [])
		self.assertEqual(flt(get_order_due(order)), flt(order.grand_total))

	def test_the_money_is_booked_when_the_shop_records_it(self):
		order = make_cod_order()
		invoice_cod_order(order.name)

		with acting_as("client_admin"):
			record_payment(order.name, flt(order.grand_total), "Cash")

		self.assertEqual(len(get_receipts(order)), 1)
		self.assertEqual(flt(get_order_due(order)), 0)
