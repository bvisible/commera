# //// Neoffice — added file (no upstream equivalent). What a screen test of the shop's money found (16.12.2026).
"""A defect seen on a French shop: cash taken on delivery was booked to the bank."""

import frappe
from frappe.tests import IntegrationTestCase

from commera.orders.invoicing import resolve_mode_of_payment  # //// Neoffice — moved by upstream


def cash_account(company: str) -> str:
	return frappe.db.get_value("Company", company, "default_cash_account")


class TestCashTakenOnDelivery(IntegrationTestCase):
	def setUp(self):
		self.company = frappe.db.get_single_value("Commera Settings", "company") or frappe.db.get_value(
			"Company", {"default_cash_account": ("is", "set")}, "name"
		)
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)

	def test_cash_on_delivery_goes_to_the_cash_account_in_every_language(self):
		"""The deliver dialog names the method with the staff's translated « Cash on delivery »."""
		from frappe import _

		for lang in ("en", "fr", "de"):
			with self.subTest(lang=lang):
				frappe.local.lang = lang
				_mode, account, _currency = resolve_mode_of_payment(_("Cash on delivery"), self.company)
				self.assertEqual(account, cash_account(self.company))
