# //// Neoffice — added file (no upstream equivalent)
"""Terms such as « 2 % at 10 days »: the bank gets what the merchant wrote down, and the amount less the discount settles the order."""

from unittest.mock import patch

import frappe
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, flt, formatdate, getdate

from commera.api.admin.customer_payments import (
	build_paid_order_count_term,
	build_refunded_order_count_term,
	build_spent_term,
)
from commera.api.admin.fulfilment import mark_package_delivered, record_payment
from commera.api.admin.orders import get_order
from commera.api.admin.refunds import get_sales_order_refund_status
from commera.api.storefront import orders
from commera.checkout.cod import COD_PAYMENT_MODE
from commera.commera_b2b import offline
from commera.commera_loyalty import points
from commera.emails.notifications import get_order_facts
from commera.events.order_events import get_refunded_orders
from commera.invoice_payments import describe_invoice
from commera.localization.formatter import Formatter
from commera.orders import early_discount
from commera.orders.access import set_order_access_key
from commera.orders.fulfilment_actions import fulfil_order_items
from commera.orders.invoicing import ensure_sales_invoice, get_order_due
from commera.orders.packages import build_label_order_context, compute_package_cod_amount
from commera.orders.return_requests import read_money
from commera.orders.shopper_view.order_detail import build_order_detail_view
from commera.platform.compat import make_sales_invoice, make_sales_return
from commera.tests.refund_support import create_refund_payment_entry
from commera.tests.test_account_menu import render_starter_page, use_request
from commera.tests.test_admin_orders import COMPANY, CURRENCY, acting_as, make_test_sales_order
from commera.tests.test_loyalty_points import SETTINGS, ensure_program, give_points
from commera.tests.test_order_access import make_website_user
from commera.tests.test_swiss_payments import ensure_bank_account


def credit_one(order):
	"""One of the two pieces comes back: the accountant's credit note of 150.00."""
	invoice = frappe.db.get_value(
		"Sales Invoice Item", {"sales_order": order.name, "qty": (">", 0)}, "parent"
	)
	with acting_as("accountant"):
		note = make_sales_return(invoice)
		note.items[0].qty = -1
		note.insert()
		note.submit()


class DiscountCase(IntegrationTestCase):
	"""An order of 300.00, « 2 % at 10 days, net 30 »: 294.00 settle it in time."""

	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		ensure_bank_account()
		self.account, self.other_account = frappe.get_all(
			"Account",
			{"company": COMPANY, "root_type": "Expense", "account_type": "", "is_group": 0, "disabled": 0},
			pluck="name",
			order_by="name",
			limit=2,
		)
		frappe.db.set_value("Company", COMPANY, "default_discount_account", self.account)
		frappe.db.set_single_value("Accounts Settings", "book_tax_discount_loss", 0)
		self.order = self.make_order()

	def make_order(self, submit: bool = True, by_term: int = 0, **term):
		term = {"invoice_portion": 100, "discount_type": "Percentage", "discount": 2, **term}
		term |= {"credit_days": 30, "due_date_based_on": "Day(s) after invoice date"}
		term |= {"discount_validity": 10, "discount_validity_based_on": "Day(s) after invoice date"}
		name = f"ZZ {frappe.generate_hash(length=6)}"
		if by_term:
			term["payment_term"] = name
			frappe.get_doc({"doctype": "Payment Term", "payment_term_name": name, **term}).insert(
				ignore_permissions=True
			)
		template = {"doctype": "Payment Terms Template", "template_name": name, "terms": [term]}
		template["allocate_payment_based_on_payment_terms"] = by_term
		frappe.get_doc(template).insert(ignore_permissions=True)
		frappe.db.set_value("Company", COMPANY, "payment_terms", name)
		return make_test_sales_order(order_type="Shopping Cart", submit=submit)

	def make_tax_account(self) -> str:
		parent = frappe.db.get_value("Account", {"company": COMPANY, "root_type": "Liability", "is_group": 1})
		account = {
			"account_name": f"ZZ VAT {frappe.generate_hash(length=5)}",
			"parent_account": parent,
			"company": COMPANY,
			"account_type": "Tax",
		}
		return frappe.get_doc({"doctype": "Account", **account}).insert(ignore_permissions=True).name

	def record(self, amount: float, method: str = "Bank transfer"):
		with acting_as("client_admin"):
			name = record_payment(self.order.name, amount, method)["payment_entry"]
		return frappe.get_doc("Payment Entry", name)

	def assert_booked(self, entry, bank: float, discount: float, due: float) -> None:
		lines = frappe.get_all("GL Entry", {"voucher_no": entry.name}, ["account", "debit", "credit"])
		in_the_bank = sum(flt(line.debit) for line in lines if line.account == entry.paid_to)
		given = sum(flt(row.amount) for row in entry.deductions)
		self.assertEqual((in_the_bank, given, get_order_due(self.order)), (bank, discount, due))
		self.assertAlmostEqual(sum(flt(line.debit) - flt(line.credit) for line in lines), 0)

	def read_offer(self) -> dict | None:
		with acting_as("client_admin"):
			return get_order(self.order.name)["early_discount"]

	def invoice(self, days_left: int | None = None):
		with acting_as("client_admin"):
			(invoice,) = ensure_sales_invoice(self.order, 1)
		if days_left is not None:
			until = add_days(getdate(), days_left)
			frappe.db.set_value("Payment Schedule", {"parent": invoice.name}, "discount_date", until)
		return invoice

	def assert_nothing_left_in_the_books(self):
		"""The buyer owes nothing and is owed nothing, and the shop gave no discount on what it did not sell."""
		for account in (
			{"party": self.order.customer},
			{"account": self.account, "party": ("is", "not set")},
		):
			lines = frappe.get_all(
				"GL Entry", {**account, "creation": (">=", self.order.creation)}, ["debit", "credit"]
			)
			self.assertAlmostEqual(sum(flt(line.debit) - flt(line.credit) for line in lines), 0, msg=account)


class TestEarlyDiscount(DiscountCase):
	def test_the_whole_amount_arrives_whole(self):
		"""The merchant received 300.00: 294.00 were booked, and 6.00 lost."""
		self.assert_booked(self.record(300), bank=300, discount=0, due=0)

	def test_the_amount_less_the_discount_settles_the_order(self):
		"""The buyer took their 2 %: 288.00 were booked, and 6.00 stayed due."""
		entry = self.record(294)
		self.assert_booked(entry, bank=294, discount=6, due=0)
		self.assertEqual({row.account for row in entry.deductions}, {self.account})
		self.assertEqual(
			frappe.db.get_value("Sales Invoice", entry.references[0].reference_name, "outstanding_amount"), 0
		)

	def test_any_other_amount_is_a_part_and_earns_no_discount(self):
		for amount in (297, 293.99, 100):
			with self.subTest(amount=amount):
				self.order = self.make_order()
				self.assert_booked(self.record(amount), bank=amount, discount=0, due=flt(300 - amount, 2))

	def test_the_last_part_in_time_settles_it(self):
		self.record(100)
		self.assertEqual(self.read_offer()["amount"], 194)
		self.assert_booked(self.record(194), bank=194, discount=6, due=0)

	def test_after_the_last_day_the_whole_amount_is_due(self):
		self.invoice(days_left=-1)
		self.assertIsNone(self.read_offer())
		self.assert_booked(self.record(294), bank=294, discount=0, due=6)

	def test_the_last_day_still_counts(self):
		self.invoice(days_left=0)
		self.assert_booked(self.record(294), bank=294, discount=6, due=0)

	def test_an_order_not_invoiced_counts_its_own_days(self):
		"""The invoice drawn as the money is written down starts its ten days again."""
		frappe.db.set_value(
			"Payment Schedule", {"parent": self.order.name}, "discount_date", add_days(getdate(), -1)
		)
		self.assertIsNone(self.read_offer())
		self.assert_booked(self.record(294), bank=294, discount=0, due=6)

	def test_the_page_offers_the_two_amounts_until_the_last_day(self):
		until = add_days(getdate(), 10)
		offer = {"amount": 294, "discount": 6, "percent": 2, "until": until, "refused": None}
		self.assertEqual(self.read_offer(), offer)
		self.record(294)
		self.assertIsNone(self.read_offer())

	def test_a_company_without_an_account_for_its_discounts(self):
		frappe.db.set_value("Company", COMPANY, "default_discount_account", None)
		label = frappe.get_meta("Company").get_translated_label("default_discount_account")
		# Said before the amount is picked, in the windows of the shop and of the desk
		self.assertIn(label, self.read_offer()["refused"])
		with self.assertRaisesRegex(frappe.ValidationError, label):
			self.record(294)
		self.assertFalse(frappe.db.exists("Sales Invoice Item", {"sales_order": self.order.name}))
		self.assert_booked(self.record(300), bank=300, discount=0, due=0)

	def test_the_part_of_the_tax_follows_the_setting_of_the_erp(self):
		tax = self.make_tax_account()
		for split, wanted in ((0, {self.account: 6.6}), (1, {self.account: 6, tax: 0.6})):
			with self.subTest(split=split):
				frappe.db.set_single_value("Accounts Settings", "book_tax_discount_loss", split)
				self.order = self.make_order(submit=False)
				row = {"charge_type": "On Net Total", "account_head": tax, "rate": 10, "description": "ZZ"}
				self.order.append("taxes", row)
				self.order.save(ignore_permissions=True).submit()
				entry = self.record(323.4)
				self.assert_booked(entry, bank=323.4, discount=6.6, due=0)
				self.assertEqual({line.account: line.amount for line in entry.deductions}, wanted)

	def test_an_amount_off_and_a_payment_set_against_each_term(self):
		"""ERPNext also writes the discount on the terms of the invoice, and refuses more than they ask."""
		self.order = self.make_order(by_term=1, discount_type="Amount", discount=4.55)
		self.assertEqual(self.read_offer()["percent"], None)
		self.assert_booked(self.record(295.45), bank=295.45, discount=4.55, due=0)

	def test_a_discount_that_does_not_fall_on_a_centime(self):
		"""3.345: how it is rounded is a setting of the site."""
		self.order = self.make_order(discount=1.115)
		offer = self.read_offer()
		self.assertIn(offer["discount"], (3.34, 3.35))
		self.assertEqual(flt(offer["amount"] + offer["discount"], 2), 300)
		self.assert_booked(self.record(offer["amount"]), offer["amount"], offer["discount"], due=0)

	def test_two_invoices_settled_by_one_payment(self):
		with acting_as("accountant"):
			for _half in range(2):
				invoice = make_sales_invoice(self.order.name)
				invoice.items[0].qty = 1
				invoice.insert()
				invoice.submit()
		self.assertEqual(self.read_offer()["amount"], 294)
		self.assert_booked(self.record(294), bank=294, discount=6, due=0)

	def test_payment_received_on_the_request_of_a_transfer(self):
		"""The desk's button on the request of an order that waits for its transfer: the same rule."""
		for amount, bank, discount in ((None, 300, 0), (300, 300, 0), (294, 294, 6)):
			with self.subTest(amount=amount):
				self.order = self.make_order()
				self.order.db_set("custom_ecommerce_payment_mode", offline.TRANSFER)
				offline.hold_for_payment(self.order)
				request = offline.get_open_request(self.order.name)
				with acting_as("accountant"):
					self.assertEqual(offline.read_request(request)["early_discount"]["amount"], 294)
					self.assertEqual(offline.settle(request, amount)["status"], "Paid")
				entry = frappe.get_last_doc("Payment Entry", {"party": self.order.customer})
				self.assert_booked(entry, bank=bank, discount=discount, due=0)
				self.order.reload()
				self.assertNotEqual(self.order.status, "On Hold")
				self.assertEqual(self.order.per_billed, 100)

	def test_the_terms_of_a_transfer_order_hold_on_its_invoice(self):
		"""ERPNext gives an invoice the terms of the customer or of the company, unless a setting says otherwise."""
		self.order.db_set("custom_ecommerce_payment_mode", offline.TRANSFER)
		frappe.db.set_single_value("Accounts Settings", "automatically_fetch_payment_terms", 0)
		frappe.db.set_value("Company", COMPANY, "payment_terms", None)
		self.assert_booked(self.record(294), bank=294, discount=6, due=0)

	def test_what_goes_back_is_what_came_in(self):
		"""300.00 were given back to a buyer who had paid 294.00."""
		shopper = make_website_user()
		self.order.db_set({"owner": shopper, "custom_ecommerce_payment_mode": offline.TRANSFER})
		self.record(294)
		frappe.set_user(shopper)
		orders.cancel_order(self.order.name)
		frappe.set_user("Administrator")

		with acting_as("client_admin"):
			told = get_sales_order_refund_status(self.order.name)
			self.assertEqual((told["refundable_amount"], told["to_give_back"]), (294, 294))
			create_refund_payment_entry(self.order.name)
			told = get_sales_order_refund_status(self.order.name)
			self.assertEqual((told["can_refund"], told.get("to_give_back", 0)), (False, 0))
			self.assertEqual(get_order(self.order.name)["payment_state"]["key"], "refunded")
		self.assert_nothing_left_in_the_books()

	def test_the_merchant_gives_the_whole_back(self):
		"""Refund alone, no credit note made before: it was refused as a part of the money."""
		self.record(294)
		with acting_as("client_admin"):
			create_refund_payment_entry(self.order.name)
			self.assertEqual(get_order(self.order.name)["refunded_amount"], 294)
		self.assert_nothing_left_in_the_books()

	def test_half_given_back_then_the_rest(self):
		"""The last refund takes the discount back with it, whatever went before."""
		self.record(294)
		with acting_as("client_admin"):
			credit_one(self.order)
			create_refund_payment_entry(self.order.name, 147)
			credit_one(self.order)
			create_refund_payment_entry(self.order.name)
			self.assertEqual(get_order(self.order.name)["refunded_amount"], 294)
		self.assert_nothing_left_in_the_books()

	def test_an_order_settled_with_its_discount_reads_paid(self):
		self.record(294)
		with acting_as("client_admin"):
			told = get_order(self.order.name)
		self.assertEqual(
			(told["payment_state"]["key"], told["paid_amount"], told["amount_due"]), ("paid", 294, 0)
		)
		self.assertEqual([line["amount"] for line in told["payments"]], [294, 6])

	def test_the_buyer_reads_what_they_sent_on_their_invoice(self):
		"""« Already paid 300.00 » for the 294.00 they had sent."""
		entry = self.record(294)
		with patch("commera.invoice_payments.require_own_paper"):
			page = describe_invoice(entry.references[0].reference_name)
		self.assertEqual((page["total"], page["paid"], page["discount"], page["due"]), (300, 294, 6, 0))


class TestDiscountOnOtherPapers(DiscountCase):
	"""The same rule on the other ways the money comes in, and in what the accountant writes in the ERP."""

	def hold(self, order, asked: float | None = None) -> str:
		"""The order waits for its transfer; its request asks for all that is due, or for `asked`."""
		order.db_set("custom_ecommerce_payment_mode", offline.TRANSFER)
		offline.hold_for_payment(order)
		request = offline.get_open_request(order.name)
		if asked:
			figures = {"grand_total": asked, "outstanding_amount": asked}
			frappe.db.set_value("Payment Request", request, figures)
		return request

	def write_in_the_erp(self, order, *others, also: float = 0, doctype: str = "Sales Invoice"):
		"""The accountant's receipt, on the invoice or on the order, and on the invoices of `others`, `also` off each."""

		def bill(order):
			with acting_as("client_admin"):
				return ensure_sales_invoice(order, 1)[0]

		paper = order if doctype == "Sales Order" else bill(order)
		others = [bill(other) for other in others]
		with acting_as("accountant"):
			entry = get_payment_entry(doctype, paper.name, reference_date=getdate())
			for other in others:
				row = {"reference_doctype": "Sales Invoice", "reference_name": other.name}
				entry.append("references", {**row, "allocated_amount": other.outstanding_amount})
				entry.paid_amount += other.outstanding_amount - also
				entry.received_amount = entry.paid_amount
				entry.deductions[0].amount += also
			entry.update({"reference_no": "ZZ-BANK", "reference_date": getdate()})
			entry.insert()
			entry.submit()
		return entry

	def pay_back(self, order) -> dict:
		with acting_as("client_admin"):
			create_refund_payment_entry(order.name)
			return get_order(order.name)

	def read_received(self, order) -> tuple:
		with acting_as("client_admin"):
			told = get_order(order.name)
		return told["paid_amount"], told["amount_due"], told["payment_state"]["key"]

	def test_a_request_for_a_deposit_books_the_deposit(self):
		"""100.00 asked and received: 300.00 were booked, and the order released."""
		request = self.hold(self.order, asked=100)
		with acting_as("accountant"):
			told = offline.read_request(request)
			self.assertEqual((told["due"], told["early_discount"]), (100, None))
			self.assertEqual(offline.settle(request)["status"], "Paid")
		entry = frappe.get_last_doc("Payment Entry", {"party": self.order.customer})
		self.assert_booked(entry, bank=100, discount=0, due=200)
		self.assertEqual(frappe.db.get_value("Sales Order", self.order.name, "status"), "On Hold")

	def test_the_old_shops_button_follows_the_same_rule(self):
		method = "webshop.webshop.shopping_cart.offline_payment.settle"
		ours = frappe.get_attr(frappe.get_hooks("override_whitelisted_methods")[method][-1])
		self.assertIs(ours, offline.settle)

	def test_the_money_taken_at_the_door(self):
		"""The window says « the discount settles the rest »: 6.00 stayed due."""
		self.order.db_set("custom_ecommerce_payment_mode", COD_PAYMENT_MODE)
		with acting_as("client_admin"):
			parcel = fulfil_order_items(self.order.name)["delivery_note"]
			mark_package_delivered(self.order.name, parcel, collected="cash", amount=294)
		entry = frappe.get_last_doc("Payment Entry", {"party": self.order.customer})
		self.assert_booked(entry, bank=294, discount=6, due=0)

	def test_a_parcel_paid_before_it_leaves_asks_nothing_at_the_door(self):
		self.order.db_set("custom_ecommerce_payment_mode", COD_PAYMENT_MODE)
		self.record(294)
		self.order.reload()
		parcels = [{"status": "packed", "lines": []}]
		texts = dict.fromkeys(("company_name", "company_address", "shipping_address", "phone"))
		context = build_label_order_context(self.order, parcels, [], 294, **texts)
		self.assertEqual(compute_package_cod_amount(context, parcels[0]), 0)

	def test_one_receipt_for_the_invoices_of_two_orders(self):
		"""Each order keeps its own 6.00: given back, the first one left 6.00 on its customer."""
		other = self.make_order()
		other.db_set("customer", self.order.customer)
		entry = self.write_in_the_erp(self.order, other, also=6)
		self.assertEqual((entry.paid_amount, entry.deductions[0].amount), (588, 12))
		self.assertEqual(self.read_received(self.order), (294, 0, "paid"))
		self.assertEqual(self.read_received(other), (294, 0, "paid"))
		self.assertEqual(self.pay_back(self.order)["refunded_amount"], 294)
		self.assert_owes_nothing(self.order.customer)
		self.assertEqual(self.read_received(other), (294, 0, "paid"))

	def test_a_discount_goes_to_the_invoice_whose_terms_give_it(self):
		"""594.00 for two orders, the second one too late: each read 297.00."""
		late = self.make_order()
		late.db_set("customer", self.order.customer)
		with acting_as("client_admin"):
			(invoice,) = ensure_sales_invoice(late, 1)
		frappe.db.set_value(
			"Payment Schedule", {"parent": invoice.name}, "discount_date", add_days(getdate(), -1)
		)
		self.write_in_the_erp(self.order, late)
		self.assertEqual(self.read_received(self.order), (294, 0, "paid"))
		self.assertEqual(self.read_received(late), (300, 0, "paid"))

	def assert_owes_nothing(self, customer: str) -> None:
		lines = frappe.get_all("GL Entry", {"party": customer, "is_cancelled": 0}, ["debit", "credit"])
		self.assertAlmostEqual(sum(flt(line.debit) - flt(line.credit) for line in lines), 0)

	def test_the_discount_on_a_shipping_charge(self):
		"""ERPNext books a part of the discount on each charge, whatever the kind of its account."""
		frappe.db.set_single_value("Accounts Settings", "book_tax_discount_loss", 1)
		charge = self.make_tax_account()
		frappe.db.set_value("Account", charge, "account_type", "Chargeable")
		frappe.clear_document_cache("Account", charge)
		self.order = self.make_order(submit=False)
		row = {"charge_type": "Actual", "account_head": charge, "tax_amount": 15, "description": "ZZ"}
		self.order.append("taxes", row)
		self.order.save(ignore_permissions=True).submit()
		entry = self.record(308.7)
		self.assert_booked(entry, bank=308.7, discount=6.3, due=0)
		self.assertEqual(
			{line.account: line.amount for line in entry.deductions}, {self.account: 6, charge: 0.3}
		)
		self.assertEqual(self.read_received(self.order), (308.7, 0, "paid"))
		self.assertEqual(self.pay_back(self.order)["refunded_amount"], 308.7)
		self.assert_nothing_left_in_the_books()

	def test_a_receipt_on_the_order_itself(self):
		"""« Create > Payment » on an order not billed yet: it read « Partly paid », and stayed on hold."""
		self.hold(self.order)
		entry = self.write_in_the_erp(self.order, doctype="Sales Order")
		self.assertEqual((entry.paid_amount, entry.deductions[0].amount), (294, 6))
		self.assertEqual(self.read_received(self.order), (294, 0, "paid"))
		self.assertNotEqual(frappe.db.get_value("Sales Order", self.order.name, "status"), "On Hold")

	def test_the_company_changes_its_discount_account(self):
		self.record(294)
		frappe.db.set_value("Company", COMPANY, "default_discount_account", self.other_account)
		frappe.clear_document_cache("Company", COMPANY)
		self.assertEqual(self.read_received(self.order), (294, 0, "paid"))
		self.assertEqual(self.pay_back(self.order)["refunded_amount"], 294)
		self.assert_nothing_left_in_the_books()

	def test_the_fees_of_the_bank_are_no_discount(self):
		with acting_as("client_admin"):
			(invoice,) = ensure_sales_invoice(self.order, 1)
		with acting_as("accountant"):
			entry = get_payment_entry("Sales Invoice", invoice.name, reference_date=add_days(getdate(), 40))
			entry.paid_amount = entry.received_amount = 298
			center = frappe.get_cached_value("Company", COMPANY, "cost_center")
			entry.append("deductions", {"account": self.other_account, "cost_center": center, "amount": 2})
			entry.update({"reference_no": "ZZ-BANK", "reference_date": getdate()})
			entry.insert()
			entry.submit()
		self.assertEqual(self.read_received(self.order), (300, 0, "paid"))

	def test_whoever_tells_of_the_refund_says_what_left_the_bank(self):
		self.record(294)
		self.pay_back(self.order)
		entry = frappe.get_last_doc("Payment Entry", {"party": self.order.customer, "payment_type": "Pay"})
		self.assertEqual([order.refunded_amount for order in get_refunded_orders(entry)], [294])
		money = read_money(frappe._dict(credit_note=entry.references[0].reference_name, amount=300))
		self.assertEqual((money["refunded"], money["owed"]), (294, 0))

	def test_the_list_of_customers_counts_it_as_given_back(self):
		self.record(294)
		self.pay_back(self.order)
		terms = (build_spent_term, build_paid_order_count_term, build_refunded_order_count_term)
		counted = [flt(frappe.qb.select(term(self.order.customer)).run()[0][0], 2) for term in terms]
		self.assertEqual(counted, [0, 0, 1])

	def test_a_part_paid_late_does_not_start_the_days_again(self):
		"""The invoice is drawn as the first 100.00 are written down, and gives ten days from today."""
		self.order.db_set("custom_ecommerce_payment_mode", offline.TRANSFER)
		late = add_days(getdate(), -1)
		frappe.db.set_value("Payment Schedule", {"parent": self.order.name}, "discount_date", late)
		self.record(100)
		self.assertIsNone(self.read_offer())
		self.assert_booked(self.record(194), bank=194, discount=0, due=6)

	def test_the_last_day_after_a_first_part_is_still_the_orders(self):
		"""The invoice drawn with it starts its ten days again: the window said a day on which 194.00 settle nothing."""
		self.order.db_set("custom_ecommerce_payment_mode", offline.TRANSFER)
		last = add_days(getdate(), 2)
		frappe.db.set_value("Payment Schedule", {"parent": self.order.name}, "discount_date", last)
		self.record(100)
		self.assertEqual(self.read_offer()["until"], last)

	def test_the_last_day_is_the_one_that_still_runs(self):
		invoices = []
		with acting_as("accountant"):
			for _half in range(2):
				invoice = make_sales_invoice(self.order.name)
				invoice.items[0].qty = 1
				invoice.insert()
				invoice.submit()
				invoices.append(invoice.name)
		for name, days in zip(invoices, (-3, 5), strict=True):
			until = add_days(getdate(), days)
			frappe.db.set_value("Payment Schedule", {"parent": name}, "discount_date", until)
		offer = self.read_offer()
		self.assertEqual((offer["amount"], offer["until"]), (297, add_days(getdate(), 5)))

	def test_the_terms_an_accountant_chose_stay(self):
		"""ERPNext has a setting that gives an invoice the terms of its order whatever is chosen: off, it is the shop's choice."""
		frappe.db.set_single_value("Accounts Settings", "automatically_fetch_payment_terms", 0)
		mine = frappe.db.get_value("Company", COMPANY, "payment_terms")
		self.make_order()
		theirs = frappe.db.get_value("Company", COMPANY, "payment_terms")
		self.assertNotEqual(mine, theirs)
		self.assertEqual(self.order.payment_terms_template, mine)
		frappe.db.set_value("Company", COMPANY, "payment_terms", None)
		with acting_as("accountant"):
			invoice = make_sales_invoice(self.order.name)
			invoice.payment_terms_template = theirs
			invoice.set("payment_schedule", [])
			invoice.insert()
			self.assertEqual(invoice.payment_terms_template, theirs)
			usual = make_sales_invoice(self.order.name)
			usual.insert()
			self.assertEqual(usual.payment_terms_template, mine)

	def settle_a_request(self, asked: float | None = None, **typed):
		"""« Payment received » on the request of an order that awaits no transfer: one typed at the desk, or of the old shop."""
		request = offline.raise_payment_request(self.order)
		if asked:
			frappe.db.set_value(
				"Payment Request", request, {"grand_total": asked, "outstanding_amount": asked}
			)
		with acting_as("accountant"):
			self.assertEqual(
				offline.settle(request, **typed)["status"], "Partially Paid" if typed else "Paid"
			)
		return frappe.get_last_doc("Payment Entry", {"party": self.order.customer})

	def test_an_order_that_awaits_no_transfer(self):
		"""ERPNext's own « Set as Paid » took the discount off whatever arrived: 294.00 in the bank for 300.00."""
		self.order.db_set("custom_ecommerce_payment_mode", "")
		self.assert_booked(self.settle_a_request(), bank=300, discount=0, due=0)

	def test_a_deposit_on_an_order_that_awaits_no_transfer(self):
		"""94.00 for the 100.00 that arrived."""
		self.order.db_set({"custom_ecommerce_payment_mode": "", "order_type": "Sales"})
		entry = self.settle_a_request(asked=100)
		self.assertEqual((entry.paid_amount, entry.received_amount, entry.deductions), (100, 100, []))

	def test_a_part_typed_on_an_order_that_awaits_no_transfer(self):
		"""300.00 were booked whatever was typed."""
		self.order.db_set({"custom_ecommerce_payment_mode": "", "order_type": "Sales"})
		request = offline.raise_payment_request(self.order)
		for amount in (0, 301):
			with acting_as("accountant"), self.assertRaises(frappe.ValidationError):
				offline.settle(request, amount=amount)
		frappe.get_doc("Payment Request", request).cancel()  # role-check: ok the decor's own second request
		entry = self.settle_a_request(amount=100)
		self.assertEqual((entry.paid_amount, entry.received_amount, entry.deductions), (100, 100, []))

	def test_the_request_that_was_clicked_is_the_one_paid(self):
		"""A deposit of 100.00 and the rest are asked apart: the money of one marked the other."""
		deposit = self.hold(self.order, asked=100)
		rest = offline.raise_payment_request(self.order)
		frappe.db.set_value("Payment Request", rest, {"grand_total": 200, "outstanding_amount": 200})
		for clicked, other, left in ((deposit, rest, "Requested"), (rest, deposit, "Paid")):
			with acting_as("accountant"):
				self.assertEqual(offline.settle(clicked)["status"], "Paid")
			self.assertEqual(frappe.db.get_value("Payment Request", other, "status"), left)
		self.assertEqual(self.read_received(self.order), (300, 0, "paid"))

	def test_an_order_partly_paid_with_points(self):
		"""The invoice drops the line of the points, and ERPNext counts 2 % of its 300.00: 274.40 was offered, and refused."""
		frappe.get_doc(SETTINGS).update({"enabled": 1, "loyalty_program": ensure_program()}).save()
		self.order = self.make_order(submit=False)
		frappe.db.set_value("Customer", self.order.customer, "loyalty_program", ensure_program())
		give_points(self.order.customer, 400)
		row = {"charge_type": "Actual", "tax_amount": -20, "description": "ZZ", points.MARKER: points.KIND}
		row["account_head"] = frappe.db.get_value("Loyalty Program", ensure_program(), "expense_account")
		self.order.append("taxes", row)
		self.order.update({points.USED: 400, points.VALUE: 20})
		self.order.save(ignore_permissions=True).submit()
		self.assertEqual(get_order_due(self.order), 280)
		self.assertEqual(self.read_offer()["amount"], 274)
		self.assert_booked(self.record(274), bank=274, discount=6, due=0)
		self.assertEqual(self.read_received(self.order), (274, 0, "paid"))

	def draw_invoice(self, **terms):
		"""The accountant's invoice of the order, on the terms they typed."""
		frappe.db.set_single_value("Accounts Settings", "automatically_fetch_payment_terms", 0)
		with acting_as("accountant"):
			invoice = make_sales_invoice(self.order.name)
			invoice.update(terms)
			invoice.insert()
		return invoice

	def test_the_days_an_accountant_typed_stay(self):
		until = add_days(getdate(), 20)
		row = {"due_date": add_days(getdate(), 30), "invoice_portion": 100, "payment_amount": 300}
		row |= {"discount_type": "Percentage", "discount": 2, "discount_date": until}
		invoice = self.draw_invoice(payment_schedule=[row])
		self.assertEqual([getdate(term.discount_date) for term in invoice.payment_schedule], [until])

	def test_terms_an_accountant_cleared_do_not_come_back(self):
		until = add_days(getdate(), 20)
		row = {"due_date": until, "invoice_portion": 100, "payment_amount": 300}
		invoice = self.draw_invoice(payment_terms_template=None, payment_schedule=[row], due_date=until)
		self.assertEqual([flt(term.discount) for term in invoice.payment_schedule], [0])
		self.assertEqual(getdate(invoice.due_date), until)

	def test_a_due_date_an_accountant_typed_alone_stays(self):
		"""No terms are usual here, and the form has no line of terms to change: 60 days became 30, with 2 % on them."""
		frappe.db.set_value("Company", COMPANY, "payment_terms", None)
		until = add_days(getdate(), 60)
		invoice = self.draw_invoice(due_date=until)
		self.assertEqual(getdate(invoice.due_date), until)
		self.assertEqual([flt(term.discount) for term in invoice.payment_schedule], [0])

	def test_what_erpnext_took_off_goes_back_in_each_currency(self):
		"""1000.00 USD for a debt of 800.00: 16 were taken off both sides, as if they were the same money."""
		entry = {
			"doctype": "Payment Entry",
			"payment_type": "Receive",
			"paid_amount": 784,
			"received_amount": 984,
		}
		entry |= {"paid_from_account_currency": CURRENCY, "paid_to_account_currency": "USD"}
		entry |= {"references": [{"allocated_amount": 800}], "deductions": [{"amount": 16}]}
		for figures, rate, whole in (
			({}, 1, (800, 1000)),
			({"paid_to_account_currency": CURRENCY, "received_amount": 784}, 1, (800, 800)),
			({"received_amount": 804, "paid_to_account_currency": "USD"}, 0.8, (800, 816.8)),
			({"paid_amount": 0, "received_amount": 0, "references": [{"allocated_amount": 16}]}, 1, (16, 16)),
		):
			drawn = frappe.get_doc({**entry, **figures})
			early_discount.keep_whole(drawn, rate)
			self.assertEqual((drawn.paid_amount, drawn.received_amount, drawn.deductions), (*whole, []))

	def test_a_receipt_with_more_than_its_invoice(self):
		"""344.00 for 300.00 less 6.00: the page of the invoice said a discount of 3.00, and 297.00 paid."""
		with acting_as("client_admin"):
			(invoice,) = ensure_sales_invoice(self.order, 1)
		with acting_as("accountant"):
			entry = get_payment_entry("Sales Invoice", invoice.name, reference_date=getdate())
			entry.paid_amount = entry.received_amount = 344
			entry.update({"reference_no": "ZZ-BANK", "reference_date": getdate()})
			entry.insert()
			entry.submit()
		self.assertEqual(entry.unallocated_amount, 50)
		self.assertEqual(early_discount.read_taken([invoice.name]), {invoice.name: 6})

	def test_a_refund_written_in_the_erp_counts_once(self):
		"""Its remark names no order: its discount is counted by what it settles, and 306.12 had been given back."""
		self.record(294)
		self.pay_back(self.order)
		entry = frappe.get_last_doc("Payment Entry", {"party": self.order.customer, "payment_type": "Pay"})
		entry.db_set("remarks", "ZZ typed in the ERP")
		spent = frappe.qb.select(build_spent_term(self.order.customer)).run()[0][0]
		self.assertEqual(flt(spent, 2), 0)

	def test_the_only_invoice_is_cancelled(self):
		"""The receipt still holds the 300.00 of its order: 6.00 were due again."""
		frappe.db.set_single_value("Accounts Settings", "unlink_payment_on_cancellation_of_invoice", 1)
		entry = self.record(294)
		with acting_as("head_accountant"):
			frappe.get_doc("Sales Invoice", entry.references[0].reference_name).cancel()
		self.order.reload()
		self.assertEqual(self.read_received(self.order), (294, 0, "paid"))

	def test_the_fee_of_the_bank_on_a_refund_is_not_given_back(self):
		self.record(300)
		self.pay_back(self.order)
		entry = frappe.get_last_doc("Payment Entry", {"party": self.order.customer, "payment_type": "Pay"})
		center = frappe.get_cached_value("Company", COMPANY, "cost_center")
		row = {"parent": entry.name, "parenttype": entry.doctype, "parentfield": "deductions", "amount": 2}
		row |= {"account": self.other_account, "cost_center": center}
		frappe.get_doc({"doctype": "Payment Entry Deduction", **row}).db_insert()
		for remarks in (entry.remarks, "ZZ typed in the ERP"):
			entry.db_set({"remarks": remarks, "paid_amount": 302, "base_paid_amount": 302})
			spent = frappe.qb.select(build_spent_term(self.order.customer)).run()[0][0]
			self.assertEqual(flt(spent, 2), 0, msg=remarks)

	def test_an_invoice_dated_later_by_a_program_keeps_the_terms(self):
		frappe.db.set_value("Company", COMPANY, "payment_terms", None)
		invoice = make_sales_invoice(self.order.name)
		invoice.update(
			{"set_posting_time": 1, "posting_date": add_days(getdate(), -1), "payment_schedule": []}
		)
		with acting_as("accountant"):
			invoice.insert()
		self.assertEqual([flt(term.discount) for term in invoice.payment_schedule], [2])

	def test_one_invoice_for_two_orders_of_different_terms(self):
		"""2 % were promised on the 600.00 of both, where only one order gives them."""
		frappe.db.set_single_value("Accounts Settings", "automatically_fetch_payment_terms", 0)
		mine = self.order.payment_terms_template
		other = self.make_order(discount=0)
		other.db_set("customer", self.order.customer)
		frappe.db.set_value("Company", COMPANY, "payment_terms", None)
		with acting_as("accountant"):
			invoice = make_sales_invoice(other.name, target_doc=make_sales_invoice(self.order.name))
			invoice.insert()
		self.assertEqual({row.sales_order for row in invoice.items}, {self.order.name, other.name})
		self.assertNotEqual(invoice.payment_terms_template, mine)
		self.assertEqual([flt(term.discount) for term in invoice.payment_schedule], [0])

	def test_a_centime_erpnext_takes_back(self):
		"""2.07 on the goods and 0.17 on their VAT, less 0.01: 2.24 was read where the bank got 109.44 of 111.67."""
		frappe.db.set_single_value("Accounts Settings", "book_tax_discount_loss", 1)
		frappe.db.set_value("Company", COMPANY, "round_off_account", self.other_account)
		self.order = self.make_order(submit=False)
		self.order.update({"disable_rounded_total": 1})
		self.order.items[0].rate = 51.65
		row = {"charge_type": "On Net Total", "account_head": self.make_tax_account(), "rate": 8.1}
		self.order.append("taxes", {**row, "description": "ZZ"})
		self.order.save(ignore_permissions=True).submit()
		self.assertEqual(self.order.grand_total, 111.67)
		entry = self.record(109.44)
		self.assertEqual(sorted(line.amount for line in entry.deductions), [-0.01, 0.17, 2.07])
		self.assertEqual(self.read_received(self.order), (109.44, 0, "paid"))
		self.assertEqual(self.pay_back(self.order)["refunded_amount"], 109.44)
		self.assert_owes_nothing(self.order.customer)

	def test_a_receipt_for_two_orders_whose_other_invoice_is_cancelled(self):
		"""ERPNext takes that invoice off the receipt and leaves the 12.00: the order that stays read 288.00."""
		frappe.db.set_single_value("Accounts Settings", "unlink_payment_on_cancellation_of_invoice", 1)
		other = self.make_order()
		other.db_set("customer", self.order.customer)
		entry = self.write_in_the_erp(self.order, other, also=6)
		with acting_as("head_accountant"):  # cancelling a voucher is the accounts manager's
			frappe.get_doc("Sales Invoice", entry.references[1].reference_name).cancel()
		self.assertEqual(self.read_received(self.order), (294, 0, "paid"))

	def test_the_account_changes_after_an_order_paid_in_two_parts(self):
		"""The discount is 2 % of the 300.00, though the terms of the invoice hold only what the first part left."""
		with acting_as("accountant"):
			entry = get_payment_entry(
				"Sales Order", self.order.name, party_amount=100, reference_date=add_days(getdate(), 40)
			)
			entry.update({"reference_no": "ZZ-BANK", "reference_date": getdate()})
			entry.insert()
			entry.submit()
			invoice = make_sales_invoice(self.order.name)
			invoice.allocate_advances_automatically = 1
			invoice.insert()
			invoice.submit()
		self.assertEqual(invoice.outstanding_amount, 200)
		self.assert_booked(self.record(194), bank=194, discount=6, due=0)
		frappe.db.set_value("Company", COMPANY, "default_discount_account", self.other_account)
		frappe.clear_document_cache("Company", COMPANY)
		self.assertEqual(self.read_received(self.order), (294, 0, "paid"))

	def test_a_parcel_handed_over_unpaid_asks_for_no_account(self):
		"""The window still says 294.00 when « Not yet » is chosen: the delivery was refused for want of an account."""
		self.order.db_set("custom_ecommerce_payment_mode", COD_PAYMENT_MODE)
		frappe.db.set_value("Company", COMPANY, "default_discount_account", None)
		frappe.clear_document_cache("Company", COMPANY)
		with acting_as("client_admin"):
			parcel = fulfil_order_items(self.order.name)["delivery_note"]
			mark_package_delivered(self.order.name, parcel, collected="no", amount=294)
		self.assertEqual(get_order_due(self.order), 300)


class TestTheBuyerReadsTheDiscount(DiscountCase):
	"""« 294.00 until the last day », for a buyer who pays from their bank: they read 300.00 alone, everywhere."""

	def setUp(self):
		super().setUp()
		self.until = add_days(getdate(), 10)
		self.shopper = make_website_user()
		self.pay_by(offline.TRANSFER)

	def pay_by(self, method: str) -> None:
		self.order.db_set({"owner": self.shopper, "custom_ecommerce_payment_mode": method})
		if method == offline.TRANSFER:
			offline.hold_for_payment(self.order)

	def as_the_buyer(self, read, *args):
		frappe.set_user(self.shopper)
		try:
			return read(*args)
		finally:
			frappe.set_user("Administrator")

	def read_page(self, key: str | None = None) -> dict | None:
		view = self.as_the_buyer(build_order_detail_view, self.order.name, key)
		return view["payment_summary"]["early_discount"]

	def read_papers(self) -> list[dict]:
		"""What the print of the order and its e-mail say of the discount, beside the payment and the delivery."""
		self.order.reload()
		return [fact for fact in get_order_facts(self.order, 300) if "2%" in fact["label"]]

	def read_help(self) -> str:
		return offline.get_payment_help(self.order.name, self.order.custom_ecommerce_payment_mode)[
			"payment_instructions"
		]

	def assert_silent(self) -> None:
		self.assertFalse(self.read_page())
		self.assertEqual(self.read_papers(), [])
		self.assertNotIn("%", self.read_help() or "")

	def test_until_the_last_day(self):
		told = self.read_page()
		self.assertEqual(told["label"], "With the discount of 2%")
		self.assertIn("294.00", told["amount"])
		self.assertIn(Formatter.current().date(self.until, "long"), told["until"])

		(fact,) = self.read_papers()
		self.assertIn("294.00", fact["title"])
		self.assertIn(formatdate(self.until), fact["detail"])

		payment, discount = self.read_help().split("\n")
		self.assertEqual(payment, offline.get_payment_detail(offline.TRANSFER))
		for word in told.values():
			self.assertIn(word, discount)

	def test_the_page_is_drawn_with_it(self):
		use_request(self, "/account/orders/detail")
		self.addCleanup(setattr, frappe.local, "form_dict", frappe.local.form_dict)

		def draw() -> str:
			frappe.local.form_dict = frappe._dict(order_id=self.order.name)
			return render_starter_page("account/orders/detail")

		html = self.as_the_buyer(draw)
		self.assertRegex(html, r"(?s)data-early-discount.{0,400}With the discount of 2%.{0,400}294\.00")

	def test_on_the_invoice_of_an_order_on_account(self):
		"""That invoice can be paid online too, where a card pays all of it: the line says the way that settles for less."""
		self.order = self.make_order()
		self.pay_by(offline.ACCOUNT)
		self.invoice(days_left=3)
		last = Formatter.current().date(add_days(getdate(), 3), "long")
		self.assertEqual(self.read_page()["until"], f"By bank transfer, until {last}")
		(fact,) = self.read_papers()
		self.assertIn("By bank transfer", fact["detail"])

	def test_an_amount_off_has_no_rate_to_say(self):
		self.order = self.make_order(discount_type="Amount", discount=4.55)
		self.pay_by(offline.TRANSFER)
		self.assertEqual(self.read_page()["label"], "With the discount")
		self.assertIn("295.45", self.read_page()["amount"])

	def test_what_is_left_after_a_first_part(self):
		self.record(100)
		self.assertIn("194.00", self.read_page()["amount"])
		(fact,) = self.read_papers()
		self.assertIn("194.00", fact["title"])

	def test_who_opens_the_order_by_its_link(self):
		"""The link of the e-mail, which says the discount: its page says it too, unless it hides the amounts."""
		self.shopper, key = "Guest", set_order_access_key(self.order)
		for is_recent in (True, False):
			with (
				self.subTest(is_recent=is_recent),
				patch("commera.orders.access.is_within_link_window", return_value=is_recent),
			):
				self.assertEqual(bool(self.read_page(key)), is_recent)

	def test_not_once_the_days_are_over(self):
		yesterday = add_days(getdate(), -1)
		frappe.db.set_value("Payment Schedule", {"parent": self.order.name}, "discount_date", yesterday)
		self.assert_silent()

	def test_not_what_the_merchant_could_not_book(self):
		"""The merchant's window says why; the buyer would send 294.00 that settle nothing."""
		frappe.db.set_value("Company", COMPANY, "default_discount_account", None)
		frappe.clear_document_cache("Company", COMPANY)
		self.assert_silent()

	def test_not_on_an_order_paid_another_way(self):
		"""Cash at the door, or in the store: the one who hands the order over asks for the whole."""
		for method in (COD_PAYMENT_MODE, offline.PICKUP):
			with self.subTest(method=method):
				self.order = self.make_order()
				self.pay_by(method)
				self.assert_silent()

	def test_not_once_it_is_closed(self):
		"""Closed at the desk, it waits for nothing: no payment can be written down on it."""
		self.order.reload().update_status("Closed")
		self.assertFalse(self.read_page())
		self.assertEqual(self.read_papers(), [])

	def test_not_once_it_is_paid_or_cancelled(self):
		self.record(294)
		self.assert_silent()
		self.order = self.make_order()
		self.pay_by(offline.TRANSFER)
		self.as_the_buyer(orders.cancel_order, self.order.name)
		self.assert_silent()
