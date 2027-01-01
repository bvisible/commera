# //// Neoffice — added file (no upstream equivalent).
"""The shop offers no cash on delivery, even where its setting is still ticked."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera import neo_core
from commera.checkout import cod
from commera.checkout.gateways import get_checkout_payment_methods
from commera.customers import party as core


class TestCashOnDeliveryNotOffered(IntegrationTestCase):
	def test_a_ticked_setting_offers_nothing(self):
		frappe.db.set_single_value("Commera Settings", "cod_enabled", 1)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		with patch.object(neo_core, "CASH_ON_DELIVERY_OFFERED", False):
			self.assertNotIn(cod.COD_PAYMENT_MODE, get_checkout_payment_methods(None))
		self.assertIn(cod.COD_PAYMENT_MODE, get_checkout_payment_methods(None))
