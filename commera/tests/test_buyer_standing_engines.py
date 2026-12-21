# //// Neoffice — added file (no upstream equivalent)
"""The buyer's frozen or disabled rule is ERPNext's own, called the way the installed ERPNext takes it: Frappe 15
asks for the party type and the party, Frappe 16 names the company first."""

from types import SimpleNamespace
from unittest.mock import patch

from frappe.tests import IntegrationTestCase

from commera import buyer_standing

CUSTOMER, COMPANY = "ZZ Standing Customer", "ZZ Standing Company"


def make_quotation() -> SimpleNamespace:
	return SimpleNamespace(quotation_to="Customer", party_name=CUSTOMER, company=COMPANY, base_grand_total=0)


class TestTheStandingIsAskedOnBothEngines(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		# Paid at once: the credit limit is not what these tests are about.
		self.enterContext(patch.object(buyer_standing, "is_paid_later", return_value=False))

	def test_frappe_16_is_asked_with_the_company_first(self):
		calls = []

		def frappe_16_rule(company, party_type, party_name):
			calls.append((company, party_type, party_name))

		with patch.object(buyer_standing, "validate_party_frozen_disabled", frappe_16_rule):
			buyer_standing.check_buyer_standing(make_quotation(), "Card")
		self.assertEqual(calls, [(COMPANY, "Customer", CUSTOMER)])

	def test_frappe_15_is_asked_without_it(self):
		calls = []

		def frappe_15_rule(party_type, party_name):
			calls.append((party_type, party_name))

		with patch.object(buyer_standing, "validate_party_frozen_disabled", frappe_15_rule):
			buyer_standing.check_buyer_standing(make_quotation(), "Card")
		self.assertEqual(calls, [("Customer", CUSTOMER)])
