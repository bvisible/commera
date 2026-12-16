# //// Neoffice — added file (no upstream equivalent)
"""Every fee a buyer pays for delivery carries its VAT, as the store's ERP Shipping Rule writes it."""

from unittest.mock import patch

import frappe
from frappe.utils.data import flt

from commera.api.shipping import add_cod_charge, get_charge_summary, set_delivery_charge_row
from commera.checkout_hooks import apply_plugin_fees
from commera.tests.test_shipping_rule_services import (
	RuleServiceTestCase,
	get_account,
	get_company,
	make_rule,
)

FEE = 10.81  # 10.00 and its 8.1 % VAT


def one_fee(quotation) -> list[dict]:
	return [{"description": "Gift wrap", "amount": FEE}]


class TestDeliveryFeeVat(RuleServiceTestCase):  # role-check: ok the shop writes the cart, not the shopper
	def setUp(self):
		super().setUp()
		# The VAT template of a Shipping Rule is our ERPNext fork's.
		if not frappe.get_meta("Shipping Rule").has_field("taxable_account"):
			self.skipTest("this ERPNext's Shipping Rule carries no VAT template")
		self.vat_account = self.make_vat_account()
		template = self.insert(
			{
				"doctype": "Item Tax Template",
				"title": f"_Test Fee VAT {frappe.generate_hash(length=6)}",
				"company": get_company(),
				"taxes": [{"tax_type": self.vat_account, "tax_rate": 8.1}],
			}
		)
		self.store_rule = make_rule("Fixed", shipping_amount=0, taxable_account=template)
		self.set_store_rule(self.store_rule.name)
		# Where a plugin's fee goes when it names no account.
		frappe.db.set_single_value("Commera Settings", "charge_account_head", self.store_rule.account)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def make_vat_account(self) -> str:
		parent = frappe.db.get_value("Account", get_account("Liability"), "parent_account")
		return self.insert(
			{
				"doctype": "Account",
				"account_name": f"_Test Fee VAT {frappe.generate_hash(length=6)}",
				"parent_account": parent,
				"company": get_company(),
				"account_type": "Tax",
			}
		)

	def rows_of(self, quotation, kind: str) -> list[tuple]:
		return [
			(row.account_head, flt(row.tax_amount, 2))
			for row in quotation.taxes
			if row.get("commera_cart_charge") == kind or (kind == "plugin" and row.get("commera_plugin_fee"))
		]

	def test_a_delivery_fee_of_the_shop_carries_the_vat_of_its_rule(self):
		quotation = self.make_quotation(rate=80)

		set_delivery_charge_row(quotation, FEE, "Courier")

		self.assertEqual(
			self.rows_of(quotation, "delivery"), [(self.store_rule.account, 10.0), (self.vat_account, 0.81)]
		)
		self.assertEqual(flt(quotation.grand_total, 2), 90.81)
		self.assertEqual(flt(get_charge_summary(quotation)["shipping"], 2), FEE)

	def test_a_cash_on_delivery_fee_carries_the_vat_too(self):
		quotation = self.make_quotation(rate=80)

		add_cod_charge(quotation, FEE, self.store_rule.account)

		self.assertEqual(
			self.rows_of(quotation, "cod"), [(self.store_rule.account, 10.0), (self.vat_account, 0.81)]
		)
		self.assertEqual(flt(quotation.grand_total, 2), 90.81)
		self.assertEqual(flt(get_charge_summary(quotation)["cod_charge"], 2), FEE)

	def test_a_plugin_fee_carries_the_vat_and_reads_as_one_line(self):
		quotation = self.make_quotation(rate=80)
		fees = [f"{__name__}.one_fee"]
		quotation.flags.strict_plugin_fees = True  # a failing hook fails the test

		with patch("commera.checkout_hooks.get_handlers", return_value=fees):
			apply_plugin_fees(quotation)
			apply_plugin_fees(quotation)

		self.assertEqual([amount for _account, amount in self.rows_of(quotation, "plugin")], [10.0, 0.81])
		self.assertEqual(flt(quotation.grand_total, 2), 90.81)
		self.assertEqual(
			get_charge_summary(quotation)["plugin_fees"], [{"description": "Gift wrap", "amount": FEE}]
		)

	def test_a_store_rule_without_a_vat_template_leaves_the_fee_whole(self):
		self.set_store_rule(make_rule("Fixed", shipping_amount=0).name)
		quotation = self.make_quotation(rate=80)

		set_delivery_charge_row(quotation, FEE, "Courier")

		self.assertEqual([amount for _account, amount in self.rows_of(quotation, "delivery")], [FEE])
