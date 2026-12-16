# //// Neoffice — added file (no upstream equivalent). What the shop writes about a gift card.
"""The buyer of a card gets its code; the holder of a card that paid an order learns what is left."""

from unittest.mock import patch

import frappe

from commera.commera_loyalty import emails, orders
from commera.tests.test_gift_card_sales import GiftCardSaleCase


class TestGiftCardEmails(GiftCardSaleCase):
	def setUp(self):
		super().setUp()
		self.buyer = f"zz_buyer_{frappe.generate_hash(length=8)}@example.com"

	def sell_to_the_buyer(self, **values):
		invoice = self.sell(**values)
		invoice.db_set("contact_email", self.buyer)
		return invoice

	def queued(self, enqueue, method):
		return [call.kwargs for call in enqueue.call_args_list if call.args and call.args[0] == method]

	def test_paying_the_sale_queues_the_codes_after_the_commit(self):
		with patch("frappe.enqueue") as enqueue:
			invoice = self.sell(qty=2, rate=50)
			self.assertEqual(self.queued(enqueue, emails.send_card_codes), [])
			self.pay(invoice)
		calls = self.queued(enqueue, emails.send_card_codes)
		self.assertEqual(len(calls), 1)
		self.assertTrue(calls[0]["enqueue_after_commit"])
		self.assertEqual(calls[0]["invoice"], invoice.name)
		self.assertEqual(calls[0]["cards"], [card.name for card in self.cards(invoice)])

	def test_the_buyer_reads_every_code(self):
		invoice = self.sell_to_the_buyer(qty=2, rate=50)
		self.pay(invoice)
		cards = self.cards(invoice)
		with patch("frappe.sendmail") as sendmail:
			emails.send_card_codes(invoice.name, [card.name for card in cards])
		sent = sendmail.call_args.kwargs
		self.assertEqual(sent["recipients"], [self.buyer])
		for card in cards:
			self.assertIn(card.coupon_code, sent["message"])

	def test_the_shops_own_notification_replaces_the_default_text(self):
		notification = frappe.get_doc(
			{
				"doctype": "Notification",
				"name": f"ZZ Card {frappe.generate_hash(length=6)}",
				"subject": "A present for you",
				"message": "Your code: {{ doc.coupon_code }}",
				"document_type": "Coupon Code",
				"event": "New",
				"channel": "Email",
				"enabled": 0,
				"recipients": [{"receiver_by_role": "System Manager"}],
			}
		)
		frappe.set_user("Administrator")
		notification.insert(ignore_permissions=True)
		frappe.db.set_single_value("Commera Gift Card Settings", "notification", notification.name)
		invoice = self.sell_to_the_buyer()
		self.pay(invoice)
		card = self.cards(invoice)[0]
		with patch("frappe.sendmail") as sendmail:
			emails.send_card_codes(invoice.name, [card.name])
		sent = sendmail.call_args.kwargs
		self.assertEqual(sent["subject"], "A present for you")
		self.assertEqual(sent["message"], f"Your code: {card.coupon_code}")

	def test_the_holder_learns_what_is_left_without_the_whole_code(self):
		invoice = self.sell_to_the_buyer(rate=100)
		self.pay(invoice)
		card = self.cards(invoice)[0]
		order = frappe._dict(name="SO-ZZ-1", contact_email=self.buyer, customer=self.customer, currency="CHF")
		with (
			patch("frappe.db.get_value", side_effect=get_value_of(order)),
			patch("frappe.sendmail") as sendmail,
		):
			emails.send_balance(card.name, order.name, 30, 70)
		sent = sendmail.call_args.kwargs
		self.assertEqual(sent["recipients"], [self.buyer])
		self.assertNotIn(card.coupon_code, sent["message"])
		self.assertIn(card.coupon_code[-4:], sent["message"])
		self.assertIn("70", sent["subject"])


def get_value_of(order):
	"""frappe.db.get_value, answering for the one order the test invents."""
	real = frappe.db.get_value

	def get_value(doctype, *args, **kwargs):
		if doctype == "Sales Order" and args and args[0] == order.name:
			return order
		return real(doctype, *args, **kwargs)

	return get_value
