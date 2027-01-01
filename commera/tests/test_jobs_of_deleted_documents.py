# //// Neoffice — added file (no upstream equivalent): a job that finds its document deleted has nothing to do.
"""An order cancelled then deleted, a stock entry deleted before its job ran: each left an error, and the order's e-mail was
tried again and again. There is nobody left to write to and nothing to read."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.emails import back_in_stock, notifications

GONE = "ZZ-DELETED-SINCE"


class TestJobsOfDeletedDocuments(IntegrationTestCase):
	def test_an_event_of_an_order_deleted_since_writes_to_nobody(self):
		event = frappe._dict(reference_name=GONE, data={"payment_entry": GONE})
		with (
			patch("commera.emails.notifications.EmailAccount.find_outgoing", return_value=True),
			patch.object(frappe, "sendmail") as sendmail,
		):
			for event.name in notifications.EVENT_EMAILS:
				with self.subTest(event=event.name):
					notifications.send(event)
		sendmail.assert_not_called()

	def test_an_item_deleted_since_is_announced_to_nobody(self):
		with (
			patch.object(back_in_stock, "is_customer_email_enabled", return_value=True),
			patch.object(back_in_stock, "send_customer_email") as send,
		):
			back_in_stock.notify_restocked_items([GONE])
		send.assert_not_called()
