# //// Neoffice — added file (no upstream equivalent): a job that finds its document deleted has nothing to do.
"""An order cancelled then deleted, a stock entry deleted before its job ran: each left an error, and the order's e-mail was
tried again and again. There is nobody left to write to and nothing to read."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera import jobs, notifications

GONE = "ZZ-DELETED-SINCE"


class TestJobsOfDeletedDocuments(IntegrationTestCase):
	def test_an_event_of_an_order_deleted_since_writes_to_nobody(self):
		event = frappe._dict(reference_name=GONE, data={"payment_entry": GONE})
		with (
			patch("commera.notifications.EmailAccount.find_outgoing", return_value=True),
			patch.object(frappe, "sendmail") as sendmail,
		):
			for event.name in notifications.EVENT_EMAILS:
				with self.subTest(event=event.name):
					notifications.send(event)
		sendmail.assert_not_called()

	def test_a_stock_document_deleted_since_brings_nothing_back(self):
		entry = frappe._dict(voucher_no=GONE)
		with patch.object(jobs, "notify_users_if_item_in_stock") as notify:
			for job in (
				jobs.send_product_in_stock_email_stock_entry,
				jobs.send_product_in_stock_email_purchase_receipt,
				jobs.send_product_in_stock_email_stock_reconciliation,
			):
				with self.subTest(job=job.__name__):
					job(entry, "ZZ Warehouse")
		notify.assert_not_called()
