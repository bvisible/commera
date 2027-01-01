# //// Neoffice — added file (no upstream equivalent). The money of a shop order, booked the ERP's way.
"""A Payment Entry when the money arrives, a credit note when it goes back, on the accounts of their channel."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils.data import add_to_date, flt

from commera.api.admin.fulfilment import record_payment
from commera.checkout.cod import COD_PAYMENT_MODE
from commera.commera_b2b import offline
from commera.commera_payment_gateways.payment_modes import add_payment_mode
from commera.orders.invoicing import (  # //// Neoffice — moved by upstream
	ensure_sales_invoice,
	get_order_due,
	invoice_cod_order,
	submit_order_payment_entry,
)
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


class TestTheModeOfAPayment(IntegrationTestCase):
	"""The transfers of a French shop were booked with no mode of payment, though it had its « Virement »."""

	def setUp(self):
		ensure_bank_account()
		banks = {"company": COMPANY, "account_type": "Bank", "is_group": 0, "disabled": 0}
		self.bank = frappe.db.get_value("Account", banks | {"account_name": ("!=", "ZZ Second Bank")})
		frappe.db.set_value("Company", COMPANY, "payment_terms", None)
		self.order = make_test_sales_order()

	def make_mode(self, name: str, account: str | None = None) -> str:
		if not frappe.db.exists("Mode of Payment", name):
			frappe.get_doc({"doctype": "Mode of Payment", "mode_of_payment": name, "type": "Bank"}).insert(
				ignore_permissions=True
			)
		frappe.db.delete("Mode of Payment Account", {"parent": name, "company": COMPANY})
		mode = frappe.get_doc("Mode of Payment", name)
		mode.enabled = 1
		mode.append("accounts", {"company": COMPANY, "default_account": account or self.bank})
		mode.save(ignore_permissions=True)
		return name

	def make_second_bank(self) -> str:
		number = frappe.generate_hash(length=8)
		account = frappe.copy_doc(frappe.get_doc("Account", self.bank))
		account.update({"account_name": "ZZ Second Bank", "account_number": number})
		return account.insert(ignore_permissions=True).name

	def book(self, method: str) -> tuple[str, str]:
		with acting_as("client_admin"):
			entry = record_payment(self.order.name, 1, method)["payment_entry"]
		return frappe.db.get_value("Payment Entry", entry, ["mode_of_payment", "paid_to"])

	def forget(self, *names: str) -> None:
		frappe.db.delete("Mode of Payment Account", {"parent": ("in", names)})

	def make_other_mode(self) -> tuple[str, str]:
		account = self.make_second_bank()
		return self.make_mode(f"ZZ {frappe.generate_hash(length=6)}", account), account

	def choose(self, mode: str, enabled: int = 1):
		"""The mode the shop's settings name for its transfers, today."""
		settings = frappe._dict(mode_of_payment=mode, enabled=enabled)
		return patch.object(offline, "get_method_settings", return_value=settings)

	def test_a_transfer_arrives_on_the_account_the_shop_chose(self):
		self.make_mode("Bank Transfer")
		chosen, account = self.make_other_mode()
		with self.choose(chosen):
			self.assertEqual(self.book("Bank transfer"), (chosen, account))

	def test_a_shop_that_stopped_taking_transfers_chose_nothing(self):
		"""The bank it named then is an old choice: a transfer that comes all the same goes to « Bank Transfer »."""
		self.make_mode("Bank Transfer")
		with self.choose(self.make_other_mode()[0], enabled=0):
			self.assertEqual(self.book("Bank transfer"), ("Bank Transfer", self.bank))

	def test_a_mode_switched_off_is_left_for_another_one(self):
		"""ERPNext refuses an entry on it: the money could not be written down."""
		self.make_mode("Bank Transfer")
		self.make_mode("Wire Transfer")
		chosen, _account = self.make_other_mode()
		for off, taken in ((chosen, "Bank Transfer"), ("Bank Transfer", "Wire Transfer")):
			frappe.db.set_value("Mode of Payment", off, "enabled", 0)
			with self.choose(chosen):
				self.assertEqual(self.book("Bank transfer"), (taken, self.bank))

	def test_the_bill_sent_names_the_account_though_the_shop_changed_its_bank_since(self):
		billed, account = self.make_other_mode()
		with patch.object(offline, "get_qr_mode", return_value=billed):
			offline.raise_payment_request(self.order)
		with self.choose(self.make_mode("Bank Transfer")):
			self.assertEqual(self.book("Bank transfer"), (billed, account))

			frappe.db.set_value("Mode of Payment", billed, "enabled", 0)
			self.assertEqual(self.book("Bank transfer"), (None, account))

			frappe.db.set_value(
				"Account", account, "disabled", 1
			)  # ERPNext books nothing on a closed account
			self.assertEqual(self.book("Bank transfer"), ("Bank Transfer", self.bank))

	def test_a_later_request_that_names_no_account_hides_no_earlier_one(self):
		billed, account = self.make_other_mode()
		with patch.object(offline, "get_qr_mode", return_value=billed):
			offline.raise_payment_request(self.order)
		later = frappe.copy_doc(frappe.get_last_doc("Payment Request", {"reference_name": self.order.name}))
		later.update(
			{"name": f"ZZ-{frappe.generate_hash(length=10)}", "mode_of_payment": None, "docstatus": 1}
		)
		later.db_insert()
		frappe.db.set_value("Payment Request", later.name, "creation", add_to_date(None, days=1))
		with self.choose(self.make_mode("Bank Transfer")):
			self.assertEqual(self.book("Bank transfer"), (billed, account))

	def test_one_transfer_for_two_invoices_goes_whole_to_one_account(self):
		"""The entry took the account of the first invoice and the mode of the last."""
		first, account = self.make_other_mode()
		second, _account = self.make_other_mode()
		other = frappe.copy_doc(self.order)
		other.insert(ignore_permissions=True).submit()
		self.order.db_set("custom_ecommerce_payment_mode", offline.ACCOUNT)
		with acting_as("client_admin"):
			invoices = [
				invoice for order in (self.order, other) for invoice in ensure_sales_invoice(order, 1)
			]
			for invoice, billed in zip(invoices, (first, second), strict=True):
				frappe.db.set_value("Payment Schedule", {"parent": invoice.name}, "mode_of_payment", billed)
			due = sum(invoice.outstanding_amount for invoice in invoices)
			entry = submit_order_payment_entry(self.order, invoices, due, "Bank transfer")
		self.assertEqual((entry.mode_of_payment, entry.paid_to), (first, account))
		self.assertEqual(entry.paid_amount, due)

	def test_the_default_terms_of_the_company_ask_nobody_for_a_transfer(self):
		"""Those of a Swiss company name a QR bill: the invoice drawn as the first part is written down carries that mode, and
		the customer paid on the account the shop gave."""
		printed, _account = self.make_other_mode()
		chosen, account = self.make_other_mode()
		for asked in (False, True):
			self.order = self.make_order_on_terms(printed)
			if asked:
				with patch.object(offline, "get_qr_mode", return_value=None):
					offline.raise_payment_request(self.order)
			for part in ("first", "rest"):
				with self.subTest(asked=asked, part=part), self.choose(chosen):
					self.assertEqual(self.book("Bank transfer"), (chosen, account))
			self.assertTrue(
				frappe.db.exists(
					"Payment Schedule", {"parenttype": "Sales Invoice", "mode_of_payment": printed}
				),
				"the invoice carries the terms",
			)

	def make_order_on_terms(self, mode: str):
		term = {"invoice_portion": 100, "credit_days": 30, "mode_of_payment": mode}
		term["due_date_based_on"] = "Day(s) after invoice date"
		name = f"ZZ {frappe.generate_hash(length=6)}"
		frappe.get_doc({"doctype": "Payment Terms Template", "template_name": name, "terms": [term]}).insert(
			ignore_permissions=True
		)
		frappe.db.set_value("Company", COMPANY, "payment_terms", name)
		return make_test_sales_order()

	def test_an_order_on_account_is_paid_on_the_account_its_invoice_named(self):
		billed, account = self.make_other_mode()
		self.order.db_set("custom_ecommerce_payment_mode", offline.ACCOUNT)
		with acting_as("client_admin"):
			(invoice,) = ensure_sales_invoice(self.order, 1)
		frappe.db.set_value("Payment Schedule", {"parent": invoice.name}, "mode_of_payment", billed)
		with self.choose(self.make_mode("Bank Transfer")):
			self.assertEqual(self.book("Bank transfer"), (billed, account))

	def test_a_mode_named_at_the_counter_is_never_read_as_a_transfer(self):
		"""In Italian, « Bonifico bancario » is the word for a transfer and the name of a mode of payment."""
		named, account = self.make_other_mode()
		chosen = self.make_mode("Bank Transfer")

		def say(text, **_kwargs):
			return named if text == "Bank transfer" else text

		with acting_as("client_admin"):
			invoices = ensure_sales_invoice(self.order, 1)
			with self.choose(chosen), patch("commera.orders.payment_modes._", side_effect=say):
				entry = submit_order_payment_entry(self.order, invoices, 1, "Card", mode_of_payment=named)
		self.assertEqual((entry.mode_of_payment, entry.paid_to), (named, account))

	def test_a_french_site_finds_its_own_words(self):
		self.make_mode("Virement")
		cash = frappe.get_cached_value("Company", COMPANY, "default_cash_account")
		self.make_mode("Espèces", cash)
		self.make_mode(COD_PAYMENT_MODE, cash)
		self.forget("Bank Transfer", "Wire Transfer", "Bank Draft", "Cash")
		with (
			patch.object(offline, "get_method_settings", return_value=None),
			patch.object(frappe.db, "get_default", side_effect=self.speak_french(frappe.db.get_default)),
		):
			self.assertEqual(self.book("Bank transfer"), ("Virement", self.bank))
			self.assertEqual(self.book("Cash"), ("Espèces", cash))

	def speak_french(self, read):
		return lambda key, *args, **kwargs: "fr" if key == "lang" else read(key, *args, **kwargs)


class TestCashOnDelivery(IntegrationTestCase):
	def test_delivery_bills_the_order_and_books_no_money(self):
		order = make_cod_order()

		with acting_as("warehouse"):
			invoice_cod_order(order.name)

		self.assertTrue(frappe.db.exists("Sales Invoice Item", {"sales_order": order.name, "docstatus": 1}))
		self.assertEqual(get_receipts(order), [])
		self.assertEqual(flt(get_order_due(order)), flt(order.rounded_total or order.grand_total))

	def test_the_money_is_booked_when_the_shop_records_it(self):
		order = make_cod_order()
		invoice_cod_order(order.name)

		with acting_as("client_admin"):
			record_payment(order.name, flt(order.rounded_total or order.grand_total), "Cash")

		self.assertEqual(len(get_receipts(order)), 1)
		self.assertEqual(flt(get_order_due(order)), 0)
