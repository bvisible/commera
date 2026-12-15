# //// Neoffice — added file (no upstream equivalent)
"""What a screen test of the customer account (Swiss address form) found on 15.12.2026.

The defect is tracked with `expectedFailure`: the test goes red ("unexpected success") the day it is fixed, and its
marker is then removed."""

import unittest

import frappe
from frappe.tests import IntegrationTestCase

from commera.sdk import account
from commera.tests.test_order_access import make_website_user
from commera.tests.test_swiss_address import MIDI, ensure_house_number_field
from commera.tests.webshop_catalog_support import keys_on


class TestCustomerAccountScreenFindings(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_house_number_field()

	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(frappe.db.rollback)
		self.shopper = make_website_user()

	@unittest.expectedFailure
	def test_a_swiss_postal_code_is_four_digits(self):
		"""Seen on osiris: « abcd » and « 1003123 » are saved for a Swiss address, by the form and by the method."""
		frappe.set_user(self.shopper)
		with keys_on("swiss_address"):
			for pincode in ("abcd", "1003123"):
				with self.subTest(pincode=pincode), self.assertRaises(frappe.ValidationError):
					account.save_address({**MIDI, "pincode": pincode})
