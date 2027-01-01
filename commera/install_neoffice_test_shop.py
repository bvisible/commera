# //// Neoffice — added file (no upstream equivalent)
"""What the test shop of upstream's commera/setup/testing.py needs here, seeded after it (hook `before_tests`)."""

import frappe
from frappe.utils import add_years, getdate

from commera.setup.testing import TEST_COMPANY


def before_tests():
	seed_last_fiscal_year()
	seed_store_shipping_rule()
	# A site built from scratch closes signups; the sign-up suites open accounts.
	frappe.db.set_single_value("Website Settings", "disable_signup", 0)
	frappe.db.commit()  # nosemgrep: frappe-manual-commit -- persist seed data before the test run begins


def seed_last_fiscal_year():
	"""Upstream seeds the year of today alone: in the first weeks of January, a test that dates a paper some days back met
	« not in any active Fiscal Year » (1 January 2027). A real shop has its last year too."""
	from commera.tests.test_admin_orders import ensure_fiscal_year

	ensure_fiscal_year(add_years(getdate(), -1))


def get_test_rule_vat(company: str) -> dict:
	"""The VAT field a test's Shipping Rule needs: a fee the shop prices itself carries the VAT of the store's rule, and is
	refused without one (shipping/fee_vat.py). The rules of the suites carry it at 0 %, so the upstream totals hold."""
	if not frappe.get_meta("Shipping Rule").has_field("taxable_account"):
		return {}
	title = "_Test Zero VAT"
	template = frappe.db.get_value("Item Tax Template", {"title": title, "company": company})
	if template:
		return {"taxable_account": template}

	account = frappe.db.get_value("Account", {"company": company, "account_type": "Tax", "is_group": 0})
	if not account:
		parent = frappe.db.get_value("Account", {"company": company, "root_type": "Liability", "is_group": 1})
		account = (
			frappe.get_doc(
				{
					"doctype": "Account",
					"account_name": title,
					"parent_account": parent,
					"company": company,
					"account_type": "Tax",
				}
			)
			.insert(ignore_permissions=True)
			.name
		)
	template = frappe.get_doc(
		{
			"doctype": "Item Tax Template",
			"title": title,
			"company": company,
			"taxes": [{"tax_type": account, "tax_rate": 0}],
		}
	).insert(ignore_permissions=True)
	return {"taxable_account": template.name}


def seed_store_shipping_rule():
	vat = get_test_rule_vat(TEST_COMPANY)
	if not vat or frappe.db.get_single_value("Commera Settings", "shipping_rule"):
		return

	rule = frappe.get_doc(
		{
			"doctype": "Shipping Rule",
			"label": "_Test Store Delivery",
			"shipping_rule_type": "Selling",
			"calculate_based_on": "Fixed",
			"shipping_amount": 0,
			# Only the source of the VAT: offered, it would be a free delivery option for every cart.
			"custom_offer_in_shop": 0,
			"company": TEST_COMPANY,
			"account": frappe.db.get_value(
				"Account", {"company": TEST_COMPANY, "root_type": "Expense", "is_group": 0}
			),
			"cost_center": frappe.db.get_value("Cost Center", {"company": TEST_COMPANY, "is_group": 0}),
			**vat,
		}
	).insert(ignore_permissions=True)
	frappe.db.set_single_value("Commera Settings", "shipping_rule", rule.name)
