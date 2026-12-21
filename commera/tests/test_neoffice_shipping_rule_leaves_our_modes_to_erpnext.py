# //// Neoffice — added file (no upstream equivalent)
from types import SimpleNamespace
from unittest import TestCase

from commera.shipping.shipping_rule import StoreShippingRule


class OurErpnextRule:
	"""The parts of our ERPNext fork's ShippingRule that tell it apart: a fourth mode, priced by its own `apply`."""

	countries = ()

	def apply(self, doc):
		doc.priced_by = "erpnext"

	def get_shipping_amount_from_multiple_constraints(self, doc):
		return 8.5


class UpstreamRule:
	countries = ()
	calculate_based_on = "Fixed"
	shipping_amount = 12.0

	def apply(self, doc):
		doc.priced_by = "erpnext"

	def add_shipping_rule_to_tax_table(self, doc, amount):
		doc.priced_by, doc.freight = "commera", amount


def rule_on(parent, **fields):
	rule = type("ExtendedShippingRule", (StoreShippingRule, parent), {})()
	rule.__dict__.update(fields)
	return rule


class TestShippingRuleLeavesOurModesToErpnext(TestCase):
	def test_our_erpnext_prices_its_own_rule(self):
		doc = SimpleNamespace(currency="CHF", company_currency="CHF")
		rule_on(OurErpnextRule, calculate_based_on="Multiple Constraints").apply(doc)
		self.assertEqual(doc.priced_by, "erpnext")

	def test_upstream_erpnext_keeps_the_store_calculation(self):
		doc = SimpleNamespace(currency="CHF", company_currency="CHF")
		rule_on(UpstreamRule).apply(doc)
		self.assertEqual((doc.priced_by, doc.freight), ("commera", 12.0))
