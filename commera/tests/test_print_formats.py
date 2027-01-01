# Copyright (c) 2026, company@bwhstudios.com and Contributors

import frappe
from frappe import _  # //// Neoffice
from frappe.tests import IntegrationTestCase
from frappe.utils import flt  # //// Neoffice

from commera.account_papers import read_refunded_notes  # //// Neoffice
from commera.checkout.cod import COD_PAYMENT_MODE
from commera.emails.notifications import INVOICE_PRINT_FORMAT, seed_customer_emails, send_order_email
from commera.localization.formatter import email_money
from commera.orders.print_views import (
	ORDER_PRINT_FORMAT,
	PACKING_SLIP_PRINT_FORMAT,
	get_credit_note_view,  # //// Neoffice
	get_invoice_view,  # //// Neoffice
)
from commera.patches import set_commera_invoice_print_format
from commera.platform.compat import make_sales_return  # //// Neoffice
from commera.tests.test_account_papers import pay  # //// Neoffice
from commera.tests.test_admin_orders import (
	COMPANY,
	acting_as,  # //// Neoffice
	credit_note_against_invoice,
	draft_delivery_note,
	get_company_account,  # //// Neoffice
	invoice_against_order,
	make_shipping_rule,
	make_test_sales_order,
)

TAX_RATE = 6
SHIPPING_CHARGE = 49.0


def get_tax_account(label: str) -> str:
	abbr = frappe.get_cached_value("Company", COMPANY, "abbr")
	name = f"{label} - {abbr}"
	if not frappe.db.exists("Account", name):
		frappe.get_doc(
			{
				"doctype": "Account",
				"account_name": label,
				"company": COMPANY,
				"parent_account": f"Current Liabilities - {abbr}",
				"account_type": "Tax",
			}
		).insert(ignore_permissions=True)
	return name


def make_taxed_order(payment_mode="ZZ Prepaid"):
	sales_order = make_test_sales_order(
		order_type="Shopping Cart", submit=False, shipping_rule=make_shipping_rule(SHIPPING_CHARGE).name
	)
	for label in ("ZZ CGST", "ZZ SGST"):
		sales_order.append(
			"taxes",
			{
				"charge_type": "On Net Total",
				"account_head": get_tax_account(label),
				"description": label,
				"rate": TAX_RATE,
			},
		)
	sales_order.save()
	sales_order.submit()
	sales_order.db_set({"custom_ecommerce_payment_mode": payment_mode, "contact_email": "pdfs@example.com"})
	return sales_order


# //// Neoffice
def give_back_by_journal(*notes):
	given = [
		{
			"account": note.debit_to,
			"party_type": "Customer",
			"party": note.customer,
			"debit_in_account_currency": -flt(note.outstanding_amount),
			"reference_type": "Sales Invoice",
			"reference_name": note.name,
		}
		for note in notes
	]
	amount = sum(row["debit_in_account_currency"] for row in given)
	given.append({"account": get_company_account(), "credit_in_account_currency": amount})
	note = notes[0]
	company = {"company": note.company, "posting_date": note.posting_date}
	journal = frappe.get_doc({"doctype": "Journal Entry", **company, "accounts": given})
	for row in journal.accounts:
		row.cost_center = note.cost_center or note.items[0].cost_center
	journal.insert()
	journal.submit()


def render(doctype: str, name: str, print_format: str) -> str:
	return frappe.get_print(doctype, name, print_format=print_format)


class TestPrintFormats(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		self.sales_order = make_taxed_order()

	def test_the_invoice_shows_its_number_lines_taxes_and_total(self):
		invoice = invoice_against_order(self.sales_order)

		html = render("Sales Invoice", invoice.name, INVOICE_PRINT_FORMAT)

		self.assertIn(invoice.name, html)
		self.assertIn(invoice.items[0].item_name, html)
		self.assertIn(f'ZZ CGST <span class="num">{TAX_RATE}%</span>', html)
		self.assertIn(email_money(invoice.rounded_total or invoice.grand_total, invoice.currency), html)
		self.assertIn(email_money(SHIPPING_CHARGE, invoice.currency), html)
		self.assertNotIn("Credit note", html)

	def test_a_return_invoice_prints_as_a_credit_note_against_its_invoice(self):
		invoice = invoice_against_order(self.sales_order)
		credit_note = credit_note_against_invoice(invoice)

		html = render("Sales Invoice", credit_note.name, INVOICE_PRINT_FORMAT)

		self.assertIn("Credit note number", html)
		self.assertIn(credit_note.name, html)
		self.assertIn(invoice.name, html)
		self.assertIn(email_money(abs(credit_note.grand_total), credit_note.currency), html)

	# //// Neoffice — « Paid in full » and « refunded » were printed though no money had moved either way.
	def test_an_unpaid_invoice_and_the_credit_note_that_took_it_off_say_no_money_moved(self):
		sales_order = make_test_sales_order()
		invoice = invoice_against_order(sales_order)
		with acting_as("accountant"):
			note = make_sales_return(invoice.name)
			note.update_outstanding_for_self = 0
			note.insert()
			note.submit()

		credited = get_invoice_view(invoice.reload())["doc"]["payment_status"]
		closing = get_credit_note_view(note.reload())["copy"]["closing"]
		self.assertEqual(credited, _("Credited in full", context="Invoice"))
		self.assertIn(invoice.name, closing)

	def test_a_paid_invoice_and_its_credit_note_still_speak_of_money(self):
		notes = []
		for _sale in range(2):
			invoice = invoice_against_order(make_test_sales_order())
			pay(invoice)
			paid = get_invoice_view(invoice)["doc"]["payment_status"]
			self.assertEqual(paid, _("Paid in full", context="State of an order"))
			with acting_as("accountant"):
				notes.append(credit_note_against_invoice(invoice).reload())
			closing = get_credit_note_view(notes[-1])["copy"]["closing"]
			self.assertNotIn(invoice.name, closing)

		with acting_as("accountant"):  # as a gift card takes its money back: one journal, no payment
			give_back_by_journal(*notes)
		for note in notes:
			self.assertEqual(flt(note.reload().outstanding_amount), 0)
			self.assertEqual(get_credit_note_view(note)["copy"]["closing"], closing)
		self.assertEqual(read_refunded_notes([note.name for note in notes]), {note.name for note in notes})

	def test_the_packing_slip_lists_items_without_prices(self):
		delivery_note = draft_delivery_note(self.sales_order)

		html = render("Delivery Note", delivery_note.name, PACKING_SLIP_PRINT_FORMAT)

		self.assertIn(delivery_note.items[0].item_code, html)
		self.assertIn(self.sales_order.name, html)
		self.assertNotIn(email_money(delivery_note.items[0].rate, delivery_note.currency), html)
		self.assertNotIn(email_money(delivery_note.grand_total, delivery_note.currency), html)

	def test_the_order_confirmation_shows_the_order_and_its_total(self):
		html = render("Sales Order", self.sales_order.name, ORDER_PRINT_FORMAT)

		self.assertIn(self.sales_order.name, html)
		self.assertIn(self.sales_order.items[0].item_name, html)
		self.assertIn(email_money(self.sales_order.rounded_total, self.sales_order.currency), html)

	def test_the_order_confirmation_escapes_the_shoppers_address(self):
		payload = '<img src=x onerror=alert("xss")//'
		address = frappe.get_doc(
			{
				"doctype": "Address",
				"address_title": "ZZ Print Escape",
				"address_line1": "1 Road",
				"city": "Riyadh",
				"country": "India",
			}
		).insert(ignore_permissions=True)
		# The title feeds the autoname, so a shopper stores the payload through an update.
		address.db_set("address_title", payload)
		self.sales_order.db_set(
			{"shipping_address_name": address.name, "shipping_address": f"{payload}<br>Riyadh"}
		)

		html = render("Sales Order", self.sales_order.name, ORDER_PRINT_FORMAT)

		self.assertNotIn("<img src=x", html)
		self.assertIn("<b>&lt;img src=x onerror=alert(&#34;xss&#34;)//</b>", html)


class TestInvoicePrintFormatPatch(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)

	def test_only_a_site_still_on_standard_moves_to_the_commera_invoice(self):
		for current, expected in (
			("Standard", INVOICE_PRINT_FORMAT),
			(None, INVOICE_PRINT_FORMAT),
			("ZZ Own Format", "ZZ Own Format"),
		):
			with self.subTest(current=current):
				frappe.db.set_single_value("Commera Settings", "print_format", current)

				set_commera_invoice_print_format.execute()

				self.assertEqual(frappe.db.get_single_value("Commera Settings", "print_format"), expected)


class TestOrderConfirmationAttachment(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(setattr, frappe.flags, "mute_emails", frappe.flags.mute_emails)
		frappe.flags.mute_emails = True
		seed_customer_emails()
		frappe.db.set_single_value("Commera Settings", "print_format", None)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def get_attachments(self, sales_order) -> list[dict]:
		[attachments] = frappe.get_all(
			"Email Queue", filters={"reference_name": sales_order.name}, pluck="attachments"
		)
		return frappe.parse_json(attachments or "[]")

	def test_a_prepaid_confirmation_carries_the_invoice_pdf(self):
		sales_order = make_taxed_order()
		invoice = invoice_against_order(sales_order)

		send_order_email("order_confirmation", sales_order, ["pdfs@example.com"])

		[attachment] = self.get_attachments(sales_order)
		self.assertEqual(attachment["doctype"], "Sales Invoice")
		self.assertEqual(attachment["name"], invoice.name)
		# //// Neoffice — the ERP's own invoice where it has one (account_papers.py), not upstream's
		erp_format = frappe.get_meta("Sales Invoice").default_print_format
		self.assertEqual(attachment["print_format"], erp_format or INVOICE_PRINT_FORMAT)
		self.assertTrue(attachment["print_letterhead"])

	def test_a_cash_on_delivery_confirmation_carries_nothing(self):
		sales_order = make_taxed_order(payment_mode=COD_PAYMENT_MODE)
		invoice_against_order(sales_order)

		send_order_email("order_confirmation", sales_order, ["pdfs@example.com"])

		self.assertEqual(self.get_attachments(sales_order), [])
