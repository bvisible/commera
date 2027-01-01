# //// Neoffice — added file (no upstream equivalent): the table of what Nora may do with each dashboard method.
import os
import shutil
import tempfile
import unittest

import frappe

from commera import nora_classes


def _write(root, rel, text):
	path = os.path.join(root, rel)
	os.makedirs(os.path.dirname(path), exist_ok=True)
	with open(path, "w", encoding="utf-8") as handle:
		handle.write(text)


class TestNoraClasses(unittest.TestCase):
	def test_every_dashboard_method_has_a_class_and_every_class_has_its_method(self):
		self.assertEqual(nora_classes.problems(), [])

	def test_a_method_added_without_a_class_is_named_in_the_report(self):
		root = tempfile.mkdtemp()
		self.addCleanup(shutil.rmtree, root, True)
		_write(
			root,
			"api/admin/shop_extras.py",
			"import frappe\n"
			"@frappe.whitelist()\n"
			"def archive_everything():\n"
			"\treturn 1\n"
			"@frappe.whitelist()\n"
			"def get_something(name):\n"
			"\tfrappe.get_doc('Item', name).save()\n"
			"@frappe.whitelist(allow_guest=True)\n"
			"def anyone_may_call_this():\n"
			"\treturn 1\n"
			"def not_whitelisted():\n"
			"\treturn 1\n",
		)
		report = nora_classes.problems(root)
		self.assertIn(
			"shop_extras.archive_everything: no class (add it to CLASSES in commera/nora_classes.py)", report
		)
		self.assertIn("shop_extras.get_something: read by its name, but it calls save", report)
		self.assertFalse(
			[line for line in report if "anyone_may_call_this" in line or "not_whitelisted" in line]
		)

	def test_a_class_that_names_no_method_is_reported(self):
		saved = dict(nora_classes.CLASSES)
		self.addCleanup(lambda: (nora_classes.CLASSES.clear(), nora_classes.CLASSES.update(saved)))
		nora_classes.CLASSES["discounts.no_such_method"] = "B"
		self.assertIn(
			"discounts.no_such_method: classified B, but no such whitelisted method", nora_classes.problems()
		)

	def test_a_read_by_its_name_is_L_and_an_explicit_class_wins(self):
		self.assertEqual(nora_classes.classify("catalog.get_product"), "L")
		self.assertEqual(nora_classes.classify("payments.get_payment_integrations"), "X")
		self.assertEqual(nora_classes.classify("discounts.save_discount"), "A")
		self.assertEqual(nora_classes.classify("fulfilment.record_payment"), "C")
		self.assertIsNone(nora_classes.classify("catalog.archive_everything"))

	def test_the_methods_that_move_money_or_goods_wait_for_the_merchant(self):
		self.assertEqual(
			sorted(key for key, cls in nora_classes.CLASSES.items() if cls == "C"),
			[
				# //// Neoffice — a business account asked for: its name corrected, or a refusal that writes to a person
				"account_requests.correct_account_request",
				"account_requests.refuse_account_request",
				"api_orders.cancel_order",
				"catalog.delete_product",
				"fulfilment.record_payment",
				# //// Neoffice — a gift card is money, and the loyalty rules change what every buyer pays
				"gift_cards.check_gift_card_file",
				"gift_cards.email_gift_card",
				"gift_cards.forget_gift_card_file",
				"gift_cards.give_gift_card",
				"gift_cards.import_gift_cards",
				"gift_cards.save_gift_card",
				"gift_cards.set_gift_card_enabled",
				"loyalty.save_loyalty_settings",
				"neo_payment_order.save_payment_order",  # //// Neoffice — what a buyer reads first
				# //// Neoffice — the goods and the money at the counter
				"neo_pickup.hand_over_pickup",
				"neo_pickup.undo_pickup_handover",
				"payments.save_payment_method_rules",  # //// Neoffice — the rules of a payment method change what a buyer pays
				# //// Neoffice — an answer, a ticket and a question let through write to somebody
				"questions.answer_question",
				"questions.close_question",
				"questions.make_ticket",
				"questions.release_question",
				"refunds.create_order_refund",
				"return_requests.answer_return_request",  # //// Neoffice
				# //// Neoffice — the label of a parcel, and one that came back
				"return_sheets.forget_parcel_back",
				"return_sheets.note_parcel_back",
				"return_sheets.prepare_sheets",
				"returns.return_items",
				"settings.save_pay_at_pickup",  # //// Neoffice — an order collected in store may be paid there
				"swiss_post.cancel_label",  # //// Neoffice — La Poste charges a label
				"swiss_post.make_label",  # //// Neoffice
				"takeover.start_takeover",  # //// Neoffice — opens the shop
				"taxes.add_tax_rate",  # //// Neoffice — every order after it is charged by it
			],
		)

	def test_the_dotted_path_is_the_one_frappe_calls(self):
		self.assertEqual(
			nora_classes.dotted_path("discounts.save_discount"), "commera.api.admin.discounts.save_discount"
		)
		self.assertEqual(
			nora_classes.dotted_path("returns.return_items"), "commera.api.admin.refunds.return_items"
		)
		self.assertEqual(
			nora_classes.dotted_path("dashboard.get_overview"),
			"commera.api.admin.analytics_dashboard.get_overview",
		)

	def test_every_key_leads_to_the_method_frappe_runs(self):
		for key in nora_classes.functions():
			with self.subTest(key=key):
				method = frappe.get_attr(nora_classes.dotted_path(key))
				self.assertEqual(method.__name__, key.split(".", 1)[1])

	def test_a_method_that_left_an_upstream_file_keeps_the_name_nora_calls_it_by(self):
		found = nora_classes.functions()
		for name in ("get_best_sellers", "get_cart_report"):
			self.assertIn(f"analytics.{name}", found)
			self.assertNotIn(f"shop_reports.{name}", found)
			self.assertEqual(
				nora_classes.dotted_path(f"analytics.{name}"), f"commera.api.admin.shop_reports.{name}"
			)
