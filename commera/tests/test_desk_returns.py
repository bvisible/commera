# //// Neoffice — added file (no upstream equivalent)
"""What the shop answers to the ERP's returns window for a parcel of a web order: the order's own invoice, a credit note
without the shipping, the buyer's request in the window's words, and money only its provider gives back."""

from types import SimpleNamespace
from unittest.mock import patch

import frappe
from bwh_payments_core import testing
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from filelock import FileLock, Timeout
from frappe.tests import IntegrationTestCase
from frappe.utils.data import add_to_date, flt, now_datetime, nowdate

from commera import refunds
from commera.checkout.cod import COD_PAYMENT_MODE
from commera.commera_b2b.offline import TRANSFER
from commera.commera_payment_gateways import lost_refunds
from commera.commera_payment_gateways.connectors import PROFILE_DOCTYPE, get_gateway_class
from commera.orders import neo_returns
from commera.orders.desk_returns import DEFAULT_REASONS, WINDOW_REASONS, get_shop_return
from commera.orders.return_requests import DOCTYPE
from commera.orders.returns import make_return_note
from commera.orders.sent_refunds import book_sent_refund, get_sent_refund
from commera.platform.compat import make_delivery_note, make_sales_invoice
from commera.platform.roles import COMMERA_ADMIN
from commera.sdk import STORE_ORDER_TYPE
from commera.tests import test_order_refunds
from commera.tests.hidden_gateways import register_hidden_gateways
from commera.tests.refund_support import create_refund_payment_entry
from commera.tests.test_account_papers import bill, ship
from commera.tests.test_admin_orders import ITEM_RATE, make_test_sales_order
from commera.tests.test_discount_codes import DiscountCodeTestCase
from commera.tests.test_order_access import make_staff_user
from commera.tests.test_return_credit_notes import COD_CHARGE, SHIPPING, bill_parcel, make_order
from commera.tests.test_return_requests import REASONS, ReturnCase, keep_in_stock, make_photo
from commera.tests.test_sent_refunds_on_the_order import gave_back_at


class DeskCase(ReturnCase):
	ensure_mode_of_payment = test_order_refunds.TestOrderRefunds.ensure_mode_of_payment
	make_gateway_order = test_order_refunds.TestOrderRefunds.make_gateway_order
	gateway_refunds = test_order_refunds.TestOrderRefunds.gateway_refunds

	def setUp(self):
		super().setUp()
		register_hidden_gateways(self.addCleanup)  # the test provider answers through one of them
		# The provider's calls commit: nothing of a test stays.
		self.enterContext(testing.without_commits())
		self.addCleanup(testing.reset)
		self.admin = make_staff_user(COMMERA_ADMIN)
		# Paying by hand is an accountant's: the shop's admin alone may not.
		self.accountant = make_staff_user(COMMERA_ADMIN)
		frappe.get_doc("User", self.accountant).add_roles("Accounts User")

	def deliver(self, order, qty=None):
		keep_in_stock(order)
		return super().deliver(order, qty)

	def pay_online(self):
		"""The order's invoice, paid through a provider that answers."""
		frappe.set_user("Administrator")
		_order, self.request = self.make_gateway_order(self.order)
		return frappe.get_doc("Sales Invoice", self.invoice_of(self.order))

	def invoice_of(self, order) -> str:
		filters = {"sales_order": order.name, "docstatus": 1}
		return frappe.db.get_value("Sales Invoice Item", filters, "parent")

	def open_shop(self, note=None):
		return get_shop_return(frappe.get_doc("Delivery Note", (note or self.note).name))

	def bill_and_send(self, order):
		"""A web order billed and sent, as checkout and the shop leave it; the shop's admin goes on from there."""
		order.db_set("order_type", STORE_ORDER_TYPE)
		invoice = make_sales_invoice(order.name)
		invoice.insert(ignore_permissions=True)
		invoice.submit()
		note = make_delivery_note(order.name)
		note.insert(ignore_permissions=True)
		note.submit()
		frappe.set_user(self.admin)
		return invoice, note

	def credit(self, shop, invoice, qty=1, **said):
		note = shop.make_credit_note(invoice.name)
		note.items[0].qty = -qty
		shop.count_credit_note(note, **said)
		return note

	def sent_refund(self, **values):
		"""A refund the provider may have made, which no payment shows."""
		sent = {"doctype": "Gateway Refund", "payment_request": self.request.name, "amount": ITEM_RATE}
		return frappe.get_doc({**sent, **values}).insert(ignore_permissions=True)

	def payouts(self) -> list:
		filters = {"party": self.order.customer, "payment_type": "Pay", "docstatus": 1}
		return frappe.get_all("Payment Entry", filters, pluck="name")


class TestWhoseParcelItIs(DeskCase):
	def test_a_web_order_is_the_shops_and_any_other_sale_is_not(self):  # role-check: ok only reads
		self.assertEqual(self.open_shop().order.name, self.order.name)
		office = ship(make_test_sales_order("Sales"))
		self.assertIsNone(self.open_shop(office))
		loose = frappe.copy_doc(office)
		for row in loose.items:
			row.update({"against_sales_order": None, "so_detail": None})
		self.assertIsNone(get_shop_return(loose))


class TestTheInvoice(DeskCase):
	def test_the_orders_invoice_bills_the_parcel_and_a_credit_note_does_not(self):
		invoice = bill(self.order)
		self.bring_back()  # writes a credit note, whose lines name the same order line
		lines = self.open_shop().read_invoice_lines(self.note.items)
		expected = [{"row": invoice.items[0].name, "invoice": invoice.name, "qty": 2}]
		self.assertEqual(lines, {self.note.items[0].name: expected})

	def test_an_invoice_of_the_parcel_is_left_to_the_window(self):
		parcel_bill = bill_parcel(self.note.name)
		parcel_bill.insert(ignore_permissions=True)
		parcel_bill.submit()
		self.assertEqual(self.open_shop().read_invoice_lines(self.note.items), {})

	def test_the_credit_note_keeps_the_shipping(self):
		order = make_order(shipping_and_cod=True, tax=True)
		invoice, note = self.bill_and_send(order)
		credit = self.credit(self.open_shop(note), invoice, 2)
		self.assertGreater(flt(invoice.grand_total), abs(flt(credit.grand_total)) + SHIPPING)
		self.assertEqual([tax.charge_type for tax in credit.taxes], ["On Net Total"])

	def test_the_credit_note_takes_back_its_share_of_the_discount(self):
		order = make_order(discount=30)
		invoice, note = self.bill_and_send(order)
		credit = self.credit(self.open_shop(note), invoice, 1)
		self.assertEqual((flt(credit.discount_amount), flt(credit.grand_total)), (-15, -(ITEM_RATE - 15)))

	def test_a_return_takes_the_share_of_a_line_it_was_given(self):
		"""2 m over two parcels of 1.5 m: the second gives 0.5, checked and split by allocate_return."""
		back = make_return_note(self.note, {self.note.items[0].name: {"qty": 0.5}}, self.order.name)
		self.assertEqual([flt(row.qty) for row in back.items], [-0.5])

	def test_a_return_the_window_credits_is_not_credited_again(self):
		bill(self.order)
		for flagged, credited in ((True, 0), (False, 1)):
			with self.subTest(flagged=flagged):
				back = make_return_note(self.note, {self.note.items[0].name: {"qty": 1}}, self.order.name)
				back.flags.credited_by_the_return_window = flagged
				back.insert(ignore_permissions=True)
				back.submit()
				filters = {"is_return": 1, "customer": self.order.customer, "docstatus": 1}
				self.assertEqual(frappe.db.count("Sales Invoice", filters), credited)


class TestTheDelivery(DeskCase):
	"""It stays due when the goods come back, unless the merchant ticks « give the delivery back too »."""

	def setUp(self):
		super().setUp()
		order = make_order(shipping_and_cod=True, tax=True)
		self.invoice, note = self.bill_and_send(order)
		self.shop = self.open_shop(note)
		self.goods = flt(self.invoice.grand_total) - SHIPPING - COD_CHARGE

	def charges(self, note) -> list[float]:
		return [flt(tax.tax_amount) for tax in note.taxes if tax.charge_type == "Actual"]

	def write(self, qty, **said):
		note = self.credit(self.shop, self.invoice, qty, **said)
		self.shop.write_credit_note(note)
		self.shop.settle_credit_note(self.invoice.name, note.name)
		return note

	def test_it_goes_back_with_the_goods_when_the_merchant_says_so(self):
		self.assertEqual(self.shop.read_delivery(self.invoice.name), SHIPPING)
		note = self.credit(self.shop, self.invoice, 1, delivery=True)
		self.assertEqual(self.charges(note), [-SHIPPING])
		self.assertEqual(flt(note.grand_total, 2), -flt(self.goods / 2 + SHIPPING, 2))
		self.assertEqual(self.charges(self.credit(self.shop, self.invoice, 1)), [])

	def test_it_goes_back_once(self):
		self.write(1, delivery=True)
		self.assertEqual(self.shop.read_delivery(self.invoice.name), 0)
		self.assertEqual(self.charges(self.credit(self.shop, self.invoice, 1, delivery=True)), [])

	def test_a_return_without_it_leaves_it_to_the_next_one(self):
		self.write(1)
		self.assertEqual(self.shop.read_delivery(self.invoice.name), SHIPPING)
		self.assertEqual(self.charges(self.credit(self.shop, self.invoice, 1, delivery=True)), [-SHIPPING])

	def test_an_unpaid_order_asks_nothing_more_for_it(self):
		self.write(2, delivery=True)
		owed = frappe.db.get_value("Sales Invoice", self.invoice.name, "outstanding_amount")
		self.assertEqual(flt(owed), COD_CHARGE)

	def test_the_vat_inside_the_fee_goes_back_with_it(self):
		[row] = [tax for tax in self.invoice.taxes if flt(tax.tax_amount) == SHIPPING]
		vat = next(tax.account_head for tax in self.invoice.taxes if tax.charge_type != "Actual")
		row.db_set({"tax_amount": 37, "commera_cart_charge": "delivery"})
		frappe.copy_doc(row).update(
			{"parent": self.invoice.name, "account_head": vat, "tax_amount": 3, "idx": 9}
		).db_insert()
		self.assertEqual(self.shop.read_delivery(self.invoice.name), SHIPPING)
		note = self.credit(self.shop, self.invoice, 1, delivery=True)
		self.assertEqual(sorted(self.charges(note)), [-37, -3])

	def test_the_vat_a_shipping_rule_wrote_goes_back_with_its_fee(self):
		"""Our ERPNext's row « <rule> - <VAT account> », without a mark: 7.86 was announced for a delivery of 8.50."""
		[row] = [tax for tax in self.invoice.taxes if flt(tax.tax_amount) == SHIPPING]
		vat = next(tax.account_head for tax in self.invoice.taxes if tax.charge_type != "Actual")
		row.db_set("tax_amount", 37)
		frappe.copy_doc(row).update(
			{
				"parent": self.invoice.name,
				"account_head": vat,
				"cost_center": None,
				"description": f"{row.description} - VAT",
				"tax_amount": 3,
				"idx": 9,
			}
		).db_insert()
		self.assertEqual(self.shop.read_delivery(self.invoice.name), SHIPPING)
		note = self.credit(self.shop, self.invoice, 1, delivery=True)
		self.assertEqual(sorted(self.charges(note)), [-37, -3])

	def test_its_vat_is_known_when_the_rule_has_another_name_since(self):
		[row] = [tax for tax in self.invoice.taxes if flt(tax.tax_amount) == SHIPPING]
		vat = next(tax.account_head for tax in self.invoice.taxes if tax.charge_type != "Actual")
		values = {"parent": self.invoice.name, "account_head": vat, "description": f"{row.description} - VAT"}
		frappe.copy_doc(row).update({**values, "tax_amount": 3, "idx": 9}).db_insert()
		frappe.db.set_value("Shipping Rule", self.invoice.shipping_rule, "label", "ZZ another name")
		self.assertEqual(self.shop.read_delivery(self.invoice.name), SHIPPING + 3)

	def test_the_delivery_of_an_invoice_for_two_orders_is_no_one_orders(self):
		row = frappe.copy_doc(self.invoice.items[0])
		row.update({"parent": self.invoice.name, "sales_order": None, "idx": 9}).db_insert()
		self.assertEqual(self.shop.read_delivery(self.invoice.name), SHIPPING)  # a line added by hand
		row.db_set("sales_order", make_order().name)
		self.assertEqual(self.shop.read_delivery(self.invoice.name), 0)
		self.assertEqual(self.charges(self.credit(self.shop, self.invoice, 1, delivery=True)), [])

	def test_cancelling_one_of_two_orders_of_an_invoice_bills_no_delivery(self):
		"""A fixed rule was applied again on the credit note, above zero: the buyer got that much less."""
		rule = {"calculate_based_on": "Fixed", "shipping_amount": SHIPPING}
		frappe.db.set_value("Shipping Rule", self.invoice.shipping_rule, rule)
		frappe.clear_document_cache("Shipping Rule", self.invoice.shipping_rule)
		order = self.invoice.items[0].sales_order
		with patch.object(refunds, "get_order_shares", return_value={order: 1, self.invoice.name: 0.5}):
			[note] = refunds.get_rest_notes(order)
		note.insert(ignore_permissions=True)
		self.assertEqual(self.charges(note), [])

	def test_an_order_cancelled_gives_back_the_delivery_a_rule_priced(self):
		"""ERPNext leaves it out of the return it draws: the cancellation was refused for the amount of the fee."""
		order = self.invoice.items[0].sales_order
		[note] = refunds.get_rest_notes(order)
		self.assertEqual(sorted(self.charges(note)), [-SHIPPING, -COD_CHARGE])
		self.assertEqual(flt(note.grand_total, 2), -flt(self.invoice.grand_total, 2))
		refunds.require_whole_credit(order)

	def test_a_tax_counted_on_the_delivery_still_is_on_the_credit_note(self):
		"""It names the row of the fee by its number, which ERPNext changed when it took that row out."""
		[row] = [tax for tax in self.invoice.taxes if flt(tax.tax_amount) == SHIPPING]
		vat = next(tax.account_head for tax in self.invoice.taxes if tax.charge_type != "Actual")
		[other] = [tax for tax in self.invoice.taxes if flt(tax.tax_amount) == COD_CHARGE]
		for tax, index in ((other, 1), (row, 2)):  # with a row above it
			tax.db_set("idx", index)
		values = {"parent": self.invoice.name, "account_head": vat, "tax_amount": 4, "rate": 10, "idx": 9}
		on_the_fee = {"charge_type": "On Previous Row Amount", "row_id": 2, "included_in_print_rate": 0}
		frappe.copy_doc(row).update({**values, **on_the_fee}).db_insert()
		[note] = refunds.get_rest_notes(self.invoice.items[0].sales_order)
		self.assertEqual(flt(note.taxes[-1].tax_amount), -SHIPPING / 10)

	def test_an_order_cancelled_after_that_gives_back_the_rest_and_no_more(self):
		"""The delivery and the cash on delivery on one account: the rest took the delivery a second time."""
		fees = [tax for tax in self.invoice.taxes if tax.charge_type == "Actual"]
		self.assertEqual(len(fees), 2)
		fees[1].db_set("account_head", fees[0].account_head)
		self.write(1, delivery=True)
		[rest] = refunds.get_rest_notes(self.invoice.items[0].sales_order)
		self.assertEqual(flt(rest.grand_total, 2), -flt(self.goods / 2 + COD_CHARGE, 2))


class TestTheBuyersRequest(DeskCase):
	def test_the_request_comes_in_the_windows_words(self):
		self.ask(qty=1, word="The handle is broken")
		frappe.set_user(self.admin)
		asked = self.open_shop().read_request(self.get_request().name)
		line = {"row": self.note.items[0].name, "qty": 1, "reason": "Damaged", "reason_detail": None}
		self.assertEqual(asked, {"lines": [line], "word": "The handle is broken"})

	def test_what_the_buyer_showed_is_read_from_the_note_of_the_goods_by_who_may(self):
		self.ask(photos=[make_photo(), make_photo()])
		frappe.set_user("Administrator")
		request = self.get_request()
		self.assertIsNone(self.open_shop().read_told("DN-NOT-BACK"))
		request.db_set({"return_delivery_note": self.note.name, "word": "The handle is broken"})
		frappe.set_user(self.admin)
		told = self.open_shop().read_told(self.note.name)
		self.assertEqual((told["word"], len(told["photos"])), ("The handle is broken", 2))
		photo = frappe.get_doc("File", {"file_url": told["photos"][0]})
		self.assertEqual(photo.attached_to_name, request.name)
		self.assertTrue(photo.is_downloadable(), "the rule that serves a private file")
		frappe.set_user(self.other)
		self.assertIsNone(self.open_shop().read_told(self.note.name))

	def test_a_reason_is_recognised_in_the_buyers_language_and_the_stores_own_is_kept_in_words(self):
		self.ask()
		frappe.set_user(self.admin)
		request = self.get_request()
		self.order.db_set("language", "fr")
		french = frappe._(DEFAULT_REASONS[1].msg, lang="fr")
		for said, expected in (
			(french, (WINDOW_REASONS[1], None)),
			(REASONS[1], (WINDOW_REASONS[1], None)),
			("Le tissu gratte", ("Other", "Le tissu gratte")),
			(None, ("", None)),
		):
			with self.subTest(said=said):
				frappe.db.set_value("Commera Return Request Item", {"parent": request.name}, "reason", said)
				[line] = self.open_shop().read_request(request.name)["lines"]
				self.assertEqual((line["reason"], line["reason_detail"]), expected)

	def test_only_this_parcels_open_request_is_read_and_by_who_may(self):
		self.ask()
		frappe.set_user("Administrator")
		name = self.get_request().name
		other = ship(make_test_sales_order("Shopping Cart"))
		frappe.set_user(self.admin)
		self.assertIsNone(self.open_shop(other).read_request(name))
		frappe.set_user(self.other)
		self.assertIsNone(self.open_shop().read_request(name))
		frappe.set_user(self.admin)
		frappe.db.set_value(DOCTYPE, name, "status", "Cancelled")
		self.assertIsNone(self.open_shop().read_request(name))


class TestTheMoney(DeskCase):
	def test_money_a_provider_took_goes_back_through_it_once(self):
		invoice = self.pay_online()
		frappe.set_user(self.admin)
		shop = self.open_shop()
		online = {"mode_of_payment": testing.TEST_GATEWAY, "available": flt(self.order.grand_total)}
		self.assertEqual(shop.read_online_refund(), online)
		note = self.credit(shop, invoice)
		shop.write_credit_note(note)

		entry = shop.refund_online(note.name, ITEM_RATE)

		self.assertEqual(flt(frappe.db.get_value("Sales Invoice", note.name, "outstanding_amount")), 0)
		[refund] = self.gateway_refunds(self.request)
		self.assertEqual((flt(refund.amount), refund.payment_entry), (ITEM_RATE, entry))
		self.assertEqual(self.payouts(), [entry])

	def test_a_provider_that_refuses_books_nothing(self):
		invoice = self.pay_online()
		frappe.set_user(self.admin)
		shop = self.open_shop()
		note = self.credit(shop, invoice)
		shop.write_credit_note(note)
		testing.set_next_refund_status("Failed")
		with self.assertRaisesRegex(frappe.ValidationError, "Refund failed"):
			shop.refund_online(note.name, ITEM_RATE)
		self.assertEqual(self.payouts(), [])

	def test_no_provider_is_offered_for_money_that_came_by_hand(self):
		invoice = bill(self.order)
		# A site names its cash in its own language.
		cash = frappe.db.get_value("Mode of Payment", {"type": "Cash", "name": ["!=", COD_PAYMENT_MODE]})
		mode = frappe.get_doc("Mode of Payment", cash)
		if not any(row.company == invoice.company for row in mode.accounts):
			mode.append(
				"accounts",
				{"company": invoice.company, "default_account": test_order_refunds.CASH_ACCOUNT},
			)
			mode.save(ignore_permissions=True)
		test_order_refunds.create_payment_entry(invoice, cash, flt(invoice.grand_total), "ZZ-TRANSFER")
		frappe.set_user(self.admin)
		self.assertIsNone(self.open_shop().read_online_refund())

	def test_who_may_not_record_a_payment_refunds_nothing(self):
		self.pay_online()
		frappe.set_user(make_staff_user("Stock User"))
		shop = self.open_shop()
		self.assertIsNone(shop.read_online_refund())
		with self.assertRaises(frappe.PermissionError):
			shop.refund_online("any", ITEM_RATE)
		self.assertEqual(self.gateway_refunds(self.request), [])

	def test_a_providers_mode_is_told_from_the_others(self):
		testing.configure_test_gateway()
		if not frappe.db.exists(PROFILE_DOCTYPE, TRANSFER):
			settings = "Transfer Before Shipping Payment Settings"
			profile = {
				"doctype": PROFILE_DOCTYPE,
				"name": TRANSFER,
				"gateway_settings": settings,
				"enabled": 1,
			}
			frappe.get_doc(profile).insert(ignore_permissions=True)
		shop = self.open_shop()
		self.assertTrue(shop.is_provider(testing.TEST_GATEWAY))
		for mode in ("Cash", TRANSFER, None, ""):
			self.assertFalse(shop.is_provider(mode))
		with patch("commera.orders.desk_returns.is_manual_refund_gateway", return_value=True):
			self.assertFalse(shop.is_provider(testing.TEST_GATEWAY))

	def test_a_provider_that_gives_back_once_is_not_offered_twice(self):
		invoice = self.pay_online()
		shop = self.open_shop()
		with (
			patch("commera.orders.desk_returns.IntentGateway", get_gateway_class(testing.TEST_GATEWAY)),
			patch("commera.orders.desk_returns.is_given_back", return_value=False),
		):
			self.assertEqual(flt(shop.read_online_refund()["available"]), flt(self.order.grand_total))
			note = self.credit(shop, invoice)
			shop.write_credit_note(note)
			shop.refund_online(note.name, ITEM_RATE)
			self.assertIsNone(shop.read_online_refund())
		self.assertEqual(flt(shop.read_online_refund()["available"]), flt(self.order.grand_total) - ITEM_RATE)


class TestMoneySentAndNotInTheBooks(DeskCase):
	"""Whatever the provider answered, the customer is never paid twice, and what it sent can be written down."""

	def setUp(self):
		super().setUp()
		self.invoice = self.pay_online()
		frappe.set_user(self.admin)
		self.shop = self.open_shop()
		self.owed = self.owe_one_more()

	def owe_one_more(self):
		note = self.credit(self.shop, self.invoice)
		self.shop.write_credit_note(note)
		return note

	def assert_nothing_more_leaves(self, says: str):
		online = self.shop.read_online_refund()
		self.assertTrue(online["sent"])
		with self.assertRaisesRegex(frappe.ValidationError, says):
			self.shop.refund_online(self.owed.name, ITEM_RATE)
		with self.assertRaisesRegex(frappe.ValidationError, says):
			self.shop.mark_refund(frappe.new_doc("Payment Entry"))
		with self.assertRaisesRegex(frappe.ValidationError, says):
			self.shop.require_nothing_sent()
		self.assertEqual(len(self.gateway_refunds(self.request)), 1)
		self.assertEqual(self.payouts(), [])
		return online["blocked"]

	def give_back(self, note=None) -> str:
		return self.shop.refund_online((note or self.owed).name, ITEM_RATE)

	def left_on(self, note) -> float:
		return -flt(frappe.db.get_value("Sales Invoice", note.name, "outstanding_amount"))

	def leave_unbooked(self, note=None):
		"""The provider gives the money back and the books refuse it."""
		closed = frappe.ValidationError("The period is closed")
		with patch("commera.orders.refunds.submit_refund_payment_entry", side_effect=closed):
			with self.assertRaisesRegex(frappe.ValidationError, "period is closed"):
				self.give_back(note)

	def meet_a_silence(self):
		"""The provider is asked and its answer never comes: nobody knows whether the money left."""
		with patch.object(self.gateway(), "refund_payment", side_effect=TimeoutError("no answer")):
			with self.assertRaisesRegex(frappe.ValidationError, "no clear answer"):
				self.give_back()
		return frappe.get_last_doc("Gateway Refund", {"payment_request": self.request.name})

	def gateway(self):
		return get_gateway_class(testing.TEST_GATEWAY)

	def the_provider_shows(self, *refunds):
		return patch.object(self.gateway(), "list_refunds", return_value=list(refunds))

	def assert_written_once(self, entry: str):
		[refund] = self.gateway_refunds(self.request)
		self.assertEqual((refund.status, refund.payment_entry), ("Processed", entry))
		self.assertEqual(self.payouts(), [entry])
		self.assertEqual(flt(frappe.db.get_value("Payment Entry", entry, "paid_amount")), ITEM_RATE)
		self.assertEqual(flt(frappe.db.get_value("Sales Invoice", self.owed.name, "outstanding_amount")), 0)

	def test_a_refund_not_confirmed_waits_and_is_written_once_confirmed(self):
		testing.set_next_refund_status("Pending")
		with self.assertRaisesRegex(frappe.ValidationError, "not confirmed"):
			self.give_back()
		self.assertIn("not confirmed", self.assert_nothing_more_leaves("not confirmed"))

		name = frappe.db.get_value("Gateway Refund", {"payment_request": self.request.name})
		testing.send_refund_webhook(name, "Processed")
		frappe.set_user(self.admin)
		online = self.shop.read_online_refund()
		self.assertEqual((online["available"], online["blocked"]), (ITEM_RATE, None))
		self.assert_written_once(self.give_back())

	def test_money_that_left_before_the_books_failed_is_written_the_next_time(self):
		self.leave_unbooked()
		with self.assertRaisesRegex(frappe.ValidationError, "already given back"):
			self.shop.mark_refund(frappe.new_doc("Payment Entry"))
		self.assert_written_once(self.give_back())

	def test_a_refund_never_answered_stops_everything_until_it_is_checked(self):
		self.sent_refund()
		self.assertIn("no clear answer", self.assert_nothing_more_leaves("no clear answer"))
		with self.assertRaisesRegex(frappe.ValidationError, "no clear answer"):  # Refund, on the order's page
			create_refund_payment_entry(self.order.name, ITEM_RATE)
		self.assertEqual(len(self.gateway_refunds(self.request)), 1)

	def test_a_silence_is_not_a_refusal(self):
		lost = self.meet_a_silence()
		self.assertEqual((lost.status, lost.error), ("Pending", "no answer"))
		self.assertIn(lost.name, self.assert_nothing_more_leaves("no clear answer"))

	def test_a_silence_is_settled_by_what_the_provider_shows(self):
		self.meet_a_silence()
		with self.the_provider_shows({"refund_id": "ZZ-LATE", "status": "processed", "amount": ITEM_RATE}):
			self.assert_written_once(self.give_back())
		self.assertTrue(frappe.db.exists("Gateway Refund", {"refund_id": "ZZ-LATE", "status": "Processed"}))

	def test_a_silence_the_provider_knows_nothing_of_is_asked_again_after_a_while(self):
		lost = self.meet_a_silence()
		with self.the_provider_shows():
			with self.assertRaisesRegex(frappe.ValidationError, "no clear answer"):
				self.give_back()
			lost.db_set("creation", add_to_date(now_datetime(), hours=-1), update_modified=False)
			entry = self.give_back()
		self.assertEqual(frappe.db.get_value("Gateway Refund", lost.name, "status"), "Failed")
		self.assertEqual((self.payouts(), self.left_on(self.owed)), ([entry], 0))

	def test_who_looked_at_the_provider_says_the_money_left(self):
		lost = self.meet_a_silence()
		with self.assertRaises(frappe.PermissionError):
			lost.say_what_became_of_it(1)
		frappe.set_user(self.accountant)
		lost.say_what_became_of_it(1)
		lost.say_what_became_of_it(0)  # said twice: the first word stays
		self.assertEqual(lost.reload().status, "Processed")
		frappe.set_user(self.admin)
		self.assert_written_once(self.give_back())

	def test_what_the_provider_shows_meanwhile_wins_and_is_kept(self):
		lost = self.meet_a_silence()
		frappe.set_user(self.accountant)
		with self.the_provider_shows({"refund_id": "ZZ-LATE", "status": "processed", "amount": ITEM_RATE}):
			lost.say_what_became_of_it(0)  # an error here would undo what the provider just said
		self.assertEqual((lost.reload().status, lost.refund_id), ("Processed", "ZZ-LATE"))

	def test_a_refund_being_asked_right_now_is_not_settled_by_a_person(self):
		asked = self.sent_refund()
		frappe.set_user(self.accountant)
		for left in (0, 1):
			with self.assertRaisesRegex(frappe.ValidationError, "still being asked"):
				asked.say_what_became_of_it(left)
		self.assertEqual(asked.reload().status, "Pending")

	def test_a_refund_a_person_said_was_sent_is_the_one_the_provider_names_later(self):
		lost = self.meet_a_silence()
		frappe.set_user(self.accountant)
		lost.say_what_became_of_it(1)
		named = testing.send_external_refund_webhook(self.request.name, ITEM_RATE)
		self.assertEqual(lost.reload().refund_id, named)
		self.assertEqual(len(self.gateway_refunds(self.request)), 1)
		self.assertEqual(flt(self.request.reload().refund_amount), ITEM_RATE)
		testing.send_external_refund_webhook(self.request.name, ITEM_RATE)  # other money
		self.assertEqual(len(self.gateway_refunds(self.request)), 2)

	def test_the_id_the_provider_shows_goes_to_the_one_a_person_said_was_sent(self):
		said = self.meet_a_silence()
		frappe.set_user(self.accountant)
		said.say_what_became_of_it(1)
		frappe.set_user(self.admin)
		self.give_back()
		self.owed = self.owe_one_more()
		lost = self.meet_a_silence()
		with self.the_provider_shows({"refund_id": "ZZ-LATE", "status": "processed", "amount": ITEM_RATE}):
			lost_refunds.look_up(self.request.name)
		self.assertEqual(said.reload().refund_id, "ZZ-LATE")
		self.assertEqual((lost.reload().status, lost.refund_id), ("Pending", None))

	def test_a_failure_the_provider_names_is_not_the_one_a_person_said_was_sent(self):
		lost = self.meet_a_silence()
		frappe.set_user(self.accountant)
		lost.say_what_became_of_it(1)
		named = testing.send_external_refund_webhook(self.request.name, ITEM_RATE, "Failed")
		self.assertIsNone(lost.reload().refund_id)
		self.assertEqual(frappe.db.get_value("Gateway Refund", {"refund_id": named}, "status"), "Failed")

	def test_who_looked_at_the_provider_says_nothing_left(self):
		lost = self.meet_a_silence()
		frappe.set_user(self.accountant)
		lost.say_what_became_of_it(0)
		self.assertEqual(lost.status, "Failed")
		self.assertNotIn("sent", self.shop.read_online_refund())
		self.shop.require_nothing_sent()
		self.assertEqual([self.give_back()], self.payouts())

	def test_a_refund_the_accountant_wrote_down_is_not_written_a_second_time(self):
		testing.send_external_refund_webhook(self.request.name, ITEM_RATE)
		frappe.set_user(self.accountant)
		by_hand = get_payment_entry("Sales Invoice", self.owed.name)
		by_hand.update({"reference_no": "ZZ-BANK-SLIP", "reference_date": nowdate()})
		by_hand.insert()
		by_hand.submit()
		second = self.owe_one_more()
		self.assertIn(by_hand.name, self.shop.read_online_refund()["blocked"])
		with self.assertRaisesRegex(frappe.ValidationError, "already shows a payment"):
			self.give_back(second)
		self.assertEqual((self.payouts(), self.left_on(second)), ([by_hand.name], ITEM_RATE))

		by_hand.cancel()
		self.assertIsNone(self.shop.read_online_refund()["blocked"])
		self.assertEqual([self.give_back(second)], self.payouts())

	def test_money_sent_for_a_return_is_written_on_that_return(self):
		second = self.owe_one_more()
		self.leave_unbooked(second)
		self.assertEqual(self.shop.read_online_refund()["credit_note"], second.name)
		with self.assertRaisesRegex(frappe.ValidationError, "already given back"):
			self.give_back()
		self.assert_nothing_booked_and_one_sent()
		self.give_back(second)
		self.assertEqual([self.left_on(note) for note in (self.owed, second)], [ITEM_RATE, 0])

	def assert_nothing_booked_and_one_sent(self):
		self.assertEqual((self.payouts(), len(self.gateway_refunds(self.request))), ([], 1))

	def test_a_refund_written_down_meanwhile_is_not_written_twice(self):
		self.leave_unbooked()
		read_before = get_sent_refund(self.order.name)
		entry = self.give_back()
		second = self.owe_one_more()
		with self.assertRaisesRegex(frappe.ValidationError, "has changed"):
			book_sent_refund(self.order.name, read_before, second.name)
		self.assertEqual(self.payouts(), [entry])

	def test_who_only_receives_the_goods_reads_nothing_of_the_money(self):
		self.leave_unbooked()
		frappe.set_user(make_staff_user("Stock User"))
		with self.assertRaisesRegex(frappe.PermissionError, "permission to record payments"):
			self.shop.require_nothing_sent()

	def test_money_the_provider_sent_back_by_itself_stops_everything(self):
		says = "sent money back by itself"
		with gave_back_at(now_datetime()):
			self.assertIn(says, self.shop.read_online_refund()["blocked"])
			for gesture in (
				self.give_back,
				self.shop.require_nothing_sent,
				lambda: self.shop.mark_refund(frappe.new_doc("Payment Entry")),
			):
				with self.assertRaisesRegex(frappe.ValidationError, says):
					gesture()
		self.assertEqual((self.payouts(), self.gateway_refunds(self.request)), ([], []))

	def test_a_refund_written_by_hand_does_not_hold_the_next_return(self):
		"""A provider that gives a payment back once already did, and the accountant wrote it down for the first return."""
		self.pay_by_hand()
		second = self.owe_one_more()
		with (
			gave_back_at("2000-01-01"),  # the accountant wrote it after that
			patch.object(type(self.shop), "gives_back_no_more", return_value=True),
		):
			self.assertIsNone(self.shop.read_online_refund())  # the window offers its other ways
			self.shop.require_nothing_sent()
			with self.assertRaisesRegex(frappe.ValidationError, "give the rest back another way"):
				self.give_back(second)
		self.assertEqual((len(self.payouts()), self.gateway_refunds(self.request)), (1, []))

	def pay_by_hand(self) -> str:
		frappe.set_user(self.accountant)
		entry = get_payment_entry("Sales Invoice", self.owed.name)
		entry.update({"reference_no": "ZZ-BANK-SLIP", "reference_date": nowdate()})
		entry.insert()
		entry.submit()
		frappe.set_user(self.admin)
		return entry.name

	def test_a_payment_that_crossed_currencies_is_left_to_the_accounts(self):
		self.leave_unbooked()
		receipt = get_sent_refund(self.order.name).receipt.name
		frappe.db.set_value("Payment Entry", receipt, "paid_to_account_currency", "ZZZ")
		with self.assertRaisesRegex(frappe.ValidationError, "crossed currencies"):
			self.give_back()
		self.assert_nothing_booked_and_one_sent()

	def test_a_refund_made_at_the_providers_own_desk_is_written_and_not_asked_again(self):
		testing.send_external_refund_webhook(self.request.name, ITEM_RATE)
		frappe.set_user(self.admin)
		self.assert_written_once(self.give_back())

	def test_money_sent_for_another_return_does_not_pay_this_one(self):
		self.sent_refund(amount=ITEM_RATE + 5, status="Processed", refund_id="ZZ-MORE")
		with self.assertRaisesRegex(frappe.ValidationError, "more than .* still owes"):
			self.give_back()
		self.assertEqual(self.payouts(), [])

	def test_a_note_already_settled_is_not_paid_again(self):
		self.give_back()
		with self.assertRaisesRegex(frappe.ValidationError, "no money left"):
			self.give_back()
		self.assertEqual(len(self.payouts()), 1)

	def test_the_orders_page_and_the_window_wait_for_each_other(self):
		with patch.object(refunds, "SHIPPING_WAIT", 0):
			with self.shop.one_at_a_time():
				self.assertTrue(refunds.is_held(self.order.name))
				taken = FileLock(refunds.get_lock_path(self.order.name))
				with self.assertRaises(Timeout):
					taken.acquire(timeout=0)
			self.assertFalse(refunds.is_held(self.order.name))
			with FileLock(refunds.get_lock_path(self.order.name)).acquire(timeout=0):
				with self.assertRaisesRegex(frappe.ValidationError, "Another operation"):
					with self.shop.one_at_a_time():
						self.fail("two at once")


class TestADiscountCode(DiscountCodeTestCase):
	def setUp(self):
		super().setUp()
		code = self.create_code(amount=30)
		order = self.place_order(self.create_quotation({self.shirt: 2}, (code,)))
		order.submit()
		self.invoice = make_sales_invoice(order.name)
		self.invoice.insert(ignore_permissions=True)
		self.invoice.submit()
		self.assertEqual(flt(self.invoice.custom_code_order_discount), 30)
		parcel = SimpleNamespace(name="any", items=[frappe._dict(against_sales_order=order.name)])
		frappe.set_user(make_staff_user(COMMERA_ADMIN))
		self.addCleanup(frappe.set_user, "Administrator")
		self.shop = get_shop_return(parcel)
		self.credited = -(flt(self.invoice.items[0].rate) - 15)

	def bring_one_back(self) -> tuple:
		"""What is said before, and what is written."""
		note = self.shop.make_credit_note(self.invoice.name)
		note.items[0].qty = -1
		self.shop.count_credit_note(note)
		said = flt(note.grand_total)
		self.shop.write_credit_note(note)
		return said, flt(note.reload().grand_total)

	def test_the_amount_said_before_is_the_amount_written(self):
		self.assertEqual(self.bring_one_back(), (self.credited, self.credited))

	def test_a_second_return_takes_the_rest_of_the_code_and_no_more(self):
		self.bring_one_back()
		self.assertEqual(self.bring_one_back(), (self.credited, self.credited))


class TestTheSharesOfAQuantity(IntegrationTestCase):
	def test_a_quantity_split_over_three_lines_leaves_nothing(self):
		"""1.4 and 0.6 m make 2 m: a computer finds 0.0000000000000001 m left for the third line."""
		rows = [
			SimpleNamespace(
				name=f"line-{qty}", parent="parcel", last_return_date=None, so_detail="line", rate=20
			)
			for qty in (1.4, 0.6, 3.0)
		]
		lines = {"cloth": list(zip(rows, (1.4, 0.6, 3.0), strict=True))}
		with (
			patch.object(neo_returns.upstream, "return_rows", return_value=rows),
			patch.object(neo_returns.upstream, "remaining_lines", return_value=lines),
			patch.object(neo_returns.upstream, "get_return_qty", return_value=2.0),
			patch.object(neo_returns, "is_window_open", return_value=True),
		):
			split = neo_returns.allocate_return("zz", [{"item_code": "cloth", "qty": 2}])
		self.assertEqual(
			{name: item["qty"] for name, item in split["parcel"].items()}, {"line-1.4": 1.4, "line-0.6": 0.6}
		)
