# //// Neoffice — added file (no upstream equivalent)
"""The stand-ins of the webshop (webshop_stand_ins.py) come and go inside one request, a whole run of tests. A file that
drops them leaves nothing the next one still reads: 58 tests of other files once asked for a settings doctype that was gone."""

import frappe
from frappe.tests import IntegrationTestCase

from commera import guest_gates
from commera.tests import webshop_stand_ins


class TestTheWebshopStandIns(IntegrationTestCase):
	def test_the_settings_of_the_old_shop_are_read_while_the_stand_in_is_there_and_never_after(self):
		settings = "Webshop Settings"
		if frappe.db.exists("DocType", settings):
			self.skipTest("the real webshop is installed: nothing stands in for it")
		self.assertEqual(guest_gates._fields(settings), {})

		created = webshop_stand_ins.ensure()
		try:
			self.assertIn(settings, created)
			self.assertIn("enabled", guest_gates._fields(settings))
		finally:
			webshop_stand_ins.drop(created)

		self.assertEqual(guest_gates._fields(settings), {})
