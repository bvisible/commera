# //// Neoffice — added file (no upstream equivalent)
"""The stand-ins of the webshop (webshop_stand_ins.py) come and go inside one request, a whole run of tests. A file that
drops them leaves nothing the next one still reads: 58 tests of other files once asked for a settings doctype that was gone."""

import frappe
from frappe.tests import IntegrationTestCase

from commera import guest_gates
from commera.tests import webshop_stand_ins


class TestTheWebshopStandIns(IntegrationTestCase):
	def test_the_switch_of_the_old_shop_is_read_while_the_stand_in_is_there_and_never_after(self):
		settings = guest_gates.PURCHASE_SETTINGS
		if frappe.db.exists("DocType", settings):
			self.skipTest("the real webshop is installed: nothing stands in for it")
		self.assertIsNone(guest_gates.get_purchase_switch())

		created = webshop_stand_ins.ensure()
		try:
			self.assertIn(settings, created)
			self.assertIsNotNone(guest_gates.get_purchase_switch())
		finally:
			webshop_stand_ins.drop(created)

		self.assertIsNone(guest_gates.get_purchase_switch())
