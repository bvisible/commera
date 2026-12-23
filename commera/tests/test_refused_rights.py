# //// Neoffice — added file (no upstream equivalent)
"""A payment refused for a right only the desk has, or for a document that is gone, leaves its trace; the refusal of
someone else's quote, or of a quote that does not exist, does not."""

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


def read_a_category_that_is_gone(*args, **kwargs):
	frappe.get_doc("Item Group", "Gone from under its items")


def read_the_quote_asked_for(*args, **kwargs):
	frappe.get_doc("Quotation", "QUOTE")


class TestRefusedRights(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.set_user, frappe.session.user)
		self.addCleanup(frappe.clear_messages)
		frappe.set_user("Guest")

	def refuse(self, module, name, pay, why, error=frappe.PermissionError) -> int:
		"""How many traces the refusal leaves."""
		with (
			patch.object(module, name, side_effect=why),
			patch.object(frappe, "log_error") as log,
			self.assertRaises(error),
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

	def test_a_document_gone_from_under_the_sale_leaves_its_trace(self):
		for module, name, pay in PAID_BY:
			with self.subTest(name):
				traces = self.refuse(
					module, name, pay, read_a_category_that_is_gone, frappe.DoesNotExistError
				)
				self.assertEqual(traces, 1)

	def test_a_quote_that_does_not_exist_leaves_none(self):
		for module, name, pay in (PAID_BY[0], PAID_BY[2]):
			with self.subTest(name):
				traces = self.refuse(module, name, pay, read_the_quote_asked_for, frappe.DoesNotExistError)
				self.assertEqual(traces, 0)
