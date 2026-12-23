# //// Neoffice — added file (no upstream equivalent)
"""A payment refused for a right only the desk has leaves its trace; the refusal of someone else's quote does not."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.api.storefront import checkout as checkout_api
from commera.api.storefront import wholesale

PAID_BY = (
	(wholesale, "start_buyer_quote_payment", lambda: wholesale.start_quote_payment("QUOTE")),
	(checkout_api.checkout, "start_payment", lambda: checkout_api.start_payment("On Account")),
	(checkout_api.checkout, "complete", lambda: checkout_api.complete("QUOTE")),
)


def ask_a_right_of_the_desk(*args, **kwargs):
	frappe.has_permission("Error Log", "read", throw=True)


class TestRefusedRights(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.set_user, frappe.session.user)
		self.addCleanup(frappe.clear_messages)
		frappe.set_user("Guest")

	def refuse(self, module, name, pay, why) -> int:
		"""How many traces the refusal leaves."""
		with (
			patch.object(module, name, side_effect=why),
			patch.object(frappe, "log_error") as log,
			self.assertRaises(frappe.PermissionError),
		):
			pay()
		return log.call_count

	def test_a_right_of_the_desk_refused_to_a_buyer_leaves_its_trace(self):
		for module, name, pay in PAID_BY:
			with self.subTest(name):
				self.assertEqual(self.refuse(module, name, pay, ask_a_right_of_the_desk), 1)

	def test_the_quote_of_someone_else_leaves_none(self):
		for module, name, pay in PAID_BY:
			with self.subTest(name):
				self.assertEqual(self.refuse(module, name, pay, frappe.PermissionError), 0)
