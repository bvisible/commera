# //// Neoffice — added file (no upstream equivalent). One frame around an e-mail: the shop's, or the ERP's.
"""An e-mail of the shop wears the shop's frame alone, one of the ERP wears the ERP's. On Frappe 15 our theme draws its
frame before the shop's is asked for: every e-mail of the shop had both, two logos and two closings (23.12.2026)."""

from email import message_from_string
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera import neo_sign_in
from commera.emails.notifications import deliver_customer_email, put_in_shop_frame, send_in_shop_frame
from commera.tests import test_customer_emails  # the module: a class named here would be played twice

ERP_MARK, SHOP_MARK = 'class="email-body"', "max-width:600px"
# The ERP's frame where our theme draws it, with the mark of the one it replaces (frappe's standard.html).
ERP_FRAME = f"<html><body><table {ERP_MARK}><tr><td>{{{{ email_content }}}}</td></tr></table></body></html>"


class TestEmailFrames(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		candidate = patch.dict(
			frappe.flags, {"mute_emails": True, "nf_candidate_html": {"notification": ERP_FRAME}}
		)
		candidate.start()
		self.addCleanup(candidate.stop)
		self.recipient = f"zz_frame_{frappe.generate_hash(length=8)}@example.com"

	def read_frames(self) -> tuple[int, int]:
		"""How many frames of the ERP, then of the shop, the one e-mail sent to this test's address has."""
		[queued] = frappe.get_all("Email Queue Recipient", {"recipient": self.recipient}, pluck="parent")
		mime = message_from_string(frappe.db.get_value("Email Queue", queued, "message"))
		[html] = [part for part in mime.walk() if part.get_content_type() == "text/html"]
		html = html.get_payload(decode=True).decode()
		return html.count(ERP_MARK), html.count(SHOP_MARK)

	def test_an_email_of_the_erp_keeps_the_erps_frame(self):
		frappe.sendmail(recipients=[self.recipient], subject="A reminder", message="<p>Words</p>")
		self.assertEqual(self.read_frames(), (1, 0))

	def test_an_email_of_the_shop_has_the_shops_frame_alone(self):
		neo_sign_in.send_the_way_in(self.recipient, None, neo_sign_in.read_door(), "https://shop.example.com")
		self.assertEqual(self.read_frames(), (0, 1))

	def test_an_order_confirmation_has_the_shops_frame_alone(self):
		case = test_customer_emails.TestCustomerEmails()
		case.setUp()
		self.addCleanup(case.doCleanups)
		order = case.make_order(contact_email=self.recipient)
		case.send_event("order_placed", order)
		self.assertEqual(self.read_frames(), (0, 1))

	def test_words_without_a_page_take_the_shops_frame(self):
		send_in_shop_frame(self.recipient, "Your API access is open", "<p>Words</p>")
		self.assertEqual(self.read_frames(), (0, 1))

	def test_a_template_of_the_merchant_takes_the_shops_frame(self):
		template = frappe.get_doc(
			{
				"doctype": "Email Template",
				"name": f"ZZ Frame {frappe.generate_hash(length=6)}",
				"subject": "Your code",
				"use_html": 1,
				"response_html": "<p>Custom {{ code }}</p>",
			}
		).insert(ignore_permissions=True)
		deliver_customer_email(
			"sign_in_code", [self.recipient], {"code": "123456"}, template_override=template.name
		)
		self.assertEqual(self.read_frames(), (0, 1))

	def test_a_whole_page_stays_as_it_was_written(self):
		page = '<!DOCTYPE html><html lang="fr"><body>Words</body></html>'
		self.assertEqual(put_in_shop_frame(page, "A subject"), page)

	def test_the_erps_next_email_has_its_frame_again(self):
		send_in_shop_frame(f"before_{self.recipient}", "Your API access is open", "<p>Words</p>")
		frappe.sendmail(recipients=[self.recipient], subject="A reminder", message="<p>Words</p>")
		self.assertEqual(self.read_frames(), (1, 0))
