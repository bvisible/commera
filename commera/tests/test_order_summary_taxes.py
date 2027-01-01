# //// Neoffice — added file (no upstream equivalent). The VAT lines a buyer reads.
"""One line per rate, named by the rate alone, and none for a rate that takes nothing."""

import frappe
from frappe.tests import IntegrationTestCase

from commera.checkout.charges import get_charge_lines
from commera.emails.notifications import get_order_totals


def tax_row(description, amount, included=1, charge_type="On Net Total"):
	return frappe._dict(
		description=description,
		tax_amount=amount,
		tax_amount_after_discount_amount=amount,  # ERPNext fills it on every order, discounted or not
		included_in_print_rate=included,
		charge_type=charge_type,
		account_head="ZZ VAT",
	)


class TestOrderSummaryTaxes(IntegrationTestCase):
	def lines(self, *rows):
		return get_charge_lines(list(rows), None)["taxes"]

	def test_a_vat_line_names_its_rate_alone(self):
		self.assertEqual(
			self.lines(tax_row("TVA 8.1% - Due", 3.37)),
			[{"description": "TVA 8.1%", "amount": 3.37, "included": True}],
		)

	def test_an_account_number_before_the_rate_is_not_read_by_the_buyer(self):
		names = ["2200 - TVA 8.1% - Due - ZZ", "TVA - 8.1%", "8.1%"]
		read = [self.lines(tax_row(name, 3.37))[0]["description"] for name in names]
		self.assertEqual(read, ["TVA 8.1%", "TVA - 8.1%", "8.1%"])

	def test_a_rate_that_takes_nothing_has_no_line(self):
		rows = self.lines(
			tax_row("TVA 8.1% - Due", 3.37),
			tax_row("TVA 3.8% - Due", 0),
			tax_row("TVA 2.6% - Due", 0.001, included=0),
		)
		self.assertEqual([row["description"] for row in rows], ["TVA 8.1%"])

	def test_two_rows_of_one_rate_are_one_line(self):
		self.assertEqual(
			self.lines(tax_row("TVA 8.1% - Due", 3.37), tax_row("TVA 8.1% - Shipping", 0.75)),
			[{"description": "TVA 8.1%", "amount": 4.12, "included": True}],
		)

	def test_a_charge_that_names_no_rate_keeps_its_whole_name(self):
		self.assertEqual(
			self.lines(tax_row("Eco fee - batteries", 2, included=0, charge_type="Actual")),
			[{"description": "Eco fee - batteries", "amount": 2.0}],
		)

	def test_the_disclosure_of_the_checkout_reads_the_same_lines(self):
		summary = get_charge_lines(
			[
				tax_row("TVA 8.1% - Due", 3.37),
				tax_row("TVA 8.1% - Shipping", 0.75),
				tax_row("TVA 2.6% - Due", 0.51),
				tax_row("TVA 3.8% - Due", 0),
			],
			None,
		)["tax_summary"]
		self.assertEqual(
			[(line["label"], line["amount"]) for line in summary["included"]["lines"]],
			[("TVA 8.1%", 4.12), ("TVA 2.6%", 0.51)],
		)

	def test_the_order_email_lists_the_same_lines(self):
		order = frappe._dict(
			doctype="Sales Order",
			is_rounded_total_disabled=lambda: True,
			taxes=[
				tax_row("TVA 8.1% - Due", 3.37),
				tax_row("TVA 2.6% - Due", 0),
				tax_row("TVA 8.1% - Due", 0.81, included=0),
				tax_row("TVA 3.8% - Due", 0, included=0),
			],
		)
		totals = get_order_totals(order, [], 45)
		self.assertEqual(totals["included_taxes"], [{"label": "TVA 8.1%", "amount": 3.37}])
		self.assertEqual(totals["charges"], [{"label": "TVA 8.1%", "amount": 0.81}])
