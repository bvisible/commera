# //// Neoffice — added file (no upstream equivalent): one cart that cannot be deleted does not keep the others.
"""A draft cart tied to a cancelled payment is refused deletion, with a reason longer than the title of an error may be.
The daily job stopped there, every day, and no cart after it was ever cleaned."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.checkout import jobs

KEPT, OLD = "ZZ-CART-WITH-A-PAYMENT", "ZZ-CART-ONLY-OLD"
REASON = "Cannot delete or cancel because Quotation is linked with Gateway Payment Request. " * 3


class TestOldDraftCarts(IntegrationTestCase):
	def test_a_cart_that_cannot_be_deleted_is_logged_and_the_next_one_goes(self):
		deleted, logged, read = [], [], frappe.get_all
		found = {"Quotation": [KEPT, OLD], "Gateway Payment Request": []}

		def get_all(doctype, *args, **kwargs):
			return found[doctype] if doctype in found else read(doctype, *args, **kwargs)

		def delete_doc(doctype, name):
			if name == KEPT:
				raise frappe.LinkExistsError(REASON)
			deleted.append(name)

		def log_error(title=None, message=None):
			# The rule the real log applies to its title, with nothing written.
			frappe.get_doc({"doctype": "Error Log", "method": title, "error": message})._validate_length()
			logged.append(message)

		with (
			patch.object(frappe, "get_all", side_effect=get_all),
			patch.object(jobs.cart_records, "get_former_cart", return_value=None),
			patch.object(jobs.cart_records, "keep_former_cart"),
			patch.object(frappe, "delete_doc", side_effect=delete_doc),
			patch.object(frappe, "log_error", side_effect=log_error),
		):
			jobs.delete_old_draft_quotations()

		self.assertEqual(deleted, [OLD])
		self.assertEqual(logged, [f"{KEPT}: {REASON}"])
