# //// Neoffice — added file (no upstream equivalent). What the shop writes about a gift card.
"""The buyer of a card gets its code; the holder of a card that paid an order learns what is left."""

from unittest.mock import patch

import frappe
from frappe.utils.data import today

from commera.commera_loyalty import emails, ledger
from commera.tests import test_payment_hooks as hooks
from commera.tests.test_gift_card_sales import CARD_ITEM, GiftCardSaleCase
from commera.tests.test_gift_cards import make_card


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
		# A job for each card: a hundred drawn in one job came close to the time it may last.
		self.assertEqual([call["cards"] for call in calls], [[card.name] for card in self.cards(invoice)])
		self.assertTrue(all(call["enqueue_after_commit"] for call in calls))
		self.assertEqual({call["invoice"] for call in calls}, {invoice.name})

	def test_the_buyer_reads_every_code(self):
		invoice = self.sell_to_the_buyer(qty=2, rate=50)
		self.pay(invoice)
		cards = self.cards(invoice)
		with patch("frappe.sendmail") as sendmail:
			emails.send_card_codes(invoice.name, [card.name for card in cards])
		sent = [call.kwargs for call in sendmail.call_args_list]
		self.assertEqual([mail["recipients"] for mail in sent], [[self.buyer]] * 2)
		self.assertEqual([mail["args"]["code"] for mail in sent], [card.coupon_code for card in cards])
		self.assertIn("50.00", sent[0]["args"]["worth"])
		self.assertIn("signature=", sent[0]["args"]["print_url"], "a sale at the desk prints its card too")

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
		self.assertIn(f"Your code: {card.coupon_code}", sent["message"])
		self.assertIn("<html", sent["message"], "the words of the shop are in the shop's frame")

	def test_the_holder_learns_what_is_left_without_the_whole_code(self):
		invoice = self.sell_to_the_buyer(rate=100)
		self.pay(invoice)
		card = self.cards(invoice)[0]
		order = make_order(self.customer, self.buyer)
		with patch("frappe.sendmail") as sendmail:
			emails.send_balance(card.name, order, 30, 70)
		sent = sendmail.call_args.kwargs
		self.assertEqual(sent["recipients"], [self.buyer])
		self.assertIn("70", sent["subject"])
		self.assertEqual(sent["args"]["code"], ledger.masked(card.coupon_code))
		self.assertNotIn(card.coupon_code, frappe.as_json(sent["args"]))

	def test_a_card_used_up_says_so(self):
		card = make_card(30)
		order = make_order(self.customer, self.buyer)
		with patch("frappe.sendmail") as sendmail:
			emails.send_balance(card.name, order, 30, 0)
		self.assertTrue(sendmail.call_args.kwargs["args"]["used_up"])


def make_order(customer: str, email: str) -> str:
	frappe.set_user("Administrator")
	row = {"item_code": CARD_ITEM, "qty": 1, "rate": 30, "delivery_date": today()}
	order = {"doctype": "Sales Order", "company": hooks.COMPANY, "customer": customer, "contact_email": email}
	return frappe.get_doc({**order, "items": [row]}).insert(ignore_permissions=True).name
