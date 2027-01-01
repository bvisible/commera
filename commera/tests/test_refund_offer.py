# //// Neoffice — added file (no upstream equivalent)
"""What Refund offers once a part of the order came back: the price of that part. All the money is a choice somebody
makes, and what the refund would refuse is not offered. Each amount offered is then given back for real."""

from unittest.mock import patch

import frappe
from bwh_payments_core import testing
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from erpnext.selling.doctype.sales_order.sales_order import make_sales_invoice
from frappe.tests import IntegrationTestCase
from frappe.utils.data import flt, nowdate

from commera.api.admin.refunds import get_sales_order_refund_status
from commera.orders import refund_offer
from commera.orders.invoicing import create_sales_invoice
from commera.orders.refunds import cancel_shopper_order
from commera.platform.compat import make_sales_return
from commera.platform.roles import COMMERA_ADMIN
from commera.sdk import STORE_ORDER_TYPE
from commera.tests import test_gift_card_orders as cards
from commera.tests import test_invoice_payments as invoices
from commera.tests import test_order_refunds as orders
from commera.tests import test_swiss_payments as swiss
from commera.tests.hidden_gateways import register_hidden_gateways
from commera.tests.refund_support import create_refund_payment_entry
from commera.tests.test_admin_orders import ITEM_RATE, acting_as, make_test_sales_order
from commera.tests.test_order_access import make_staff_user, make_website_user
from commera.tests.test_order_refunds import CASH_ACCOUNT, GATEWAY, credit_part_of, invoice_of
from commera.tests.test_points_with_gift_card import SOLD, TogetherCase
from commera.tests.test_return_credit_notes import SHIPPING, make_order


def write_by_hand(invoice: str, amount: float):
	"""The accountant writes a credit note on the invoice: a line without an article, which names no order."""
	frappe.set_user("Administrator")
	with acting_as("accountant"):
		note = make_sales_return(invoice)
		line = {"item_name": "Delivery", "description": "Delivery", "uom": "Nos", "conversion_factor": 1}
		account = frappe.db.get_value("Sales Invoice Item", {"parent": invoice}, "income_account")
		line |= {"qty": -1, "rate": amount, "income_account": account}
		note.update({"taxes": [], "items": [], "shipping_rule": None})
		note.append("items", line)
		note.insert()
		note.submit()
	return note


class OfferCase(IntegrationTestCase):
	"""Two units at the same price, invoiced and paid: one of them is half of the money."""

	ensure_mode_of_payment = orders.TestOrderRefunds.ensure_mode_of_payment
	make_paid_order = orders.TestOrderRefunds.make_paid_order
	make_gateway_order = orders.TestOrderRefunds.make_gateway_order
	make_refund_request = orders.TestOrderRefunds.make_refund_request
	second_order_of = orders.TestOrderRefunds.second_order_of
	invoice_for_both = orders.TestOrderRefunds.invoice_for_both
	pay_on_invoice = orders.TestOrderRefunds.pay_on_invoice
	refunds_for = orders.TestOrderRefunds.refunds_for
	act_as_shopper_of = orders.TestOrderRefunds.act_as_shopper_of

	def setUp(self):
		# A refund commits: its delivery rules would stay on the site, offered to every cart of the tests after this one.
		self.enterContext(testing.without_commits())
		self.ensure_mode_of_payment()
		self.addCleanup(frappe.set_user, "Administrator")
		self.merchant = make_staff_user(COMMERA_ADMIN)

	def bring_back(self, order, qty: float = 1):
		"""Goods that come back: the credit note of their price, without the delivery."""
		frappe.set_user("Administrator")
		with acting_as("accountant"):
			note = make_sales_return(invoice_of(order))
			line = next(row for row in note.items if row.sales_order == order.name)
			line.qty = -qty
			note.set("items", [line])
			note.set("taxes", [row for row in note.taxes if row.charge_type != "Actual"])
			note.shipping_rule = None
			note.insert()
			note.submit()

	def read(self, order) -> dict:
		frappe.set_user(self.merchant)
		return get_sales_order_refund_status(order.name)

	def give_back(self, order, amount: float, status: dict):
		"""What a window does with an amount it offers."""
		frappe.set_user(self.merchant)
		create_refund_payment_entry(order.name, amount, expected_version=status["version"])

	def assert_offers(self, order, came_back: float, whole: float, waits: str | None = None) -> dict:
		status = self.read(order)
		self.assertEqual(
			(flt(status.get("came_back"), 2), flt(status["refundable_amount"], 2)), (came_back, whole)
		)
		if waits:
			self.assertRegex(status["waits"], waits)
		else:
			self.assertIsNone(status["waits"])
		return status

	def assert_asks_nothing(self, order, whole: float) -> dict:
		"""One amount, all the money, as before."""
		status = self.read(order)
		self.assertEqual(flt(status["refundable_amount"], 2), whole)
		self.assertNotIn("came_back", status)
		self.assertNotIn("waits", status)
		return status

	def assert_refused_as_told(self, order, status: dict):
		"""All the money: the refund says no with the words of the window."""
		with self.assertRaises(frappe.ValidationError) as refused:
			self.give_back(order, status["refundable_amount"], status)
		self.assertEqual(str(refused.exception), status["waits"])

	def amounts_of(self, order) -> list[float]:
		return sorted(flt(row.paid_amount, 2) for row in self.refunds_for(order))


class TestAPartCameBack(OfferCase):
	def setUp(self):
		super().setUp()
		self.order = self.make_paid_order()
		self.total = flt(self.order.grand_total)

	def test_the_price_of_what_came_back_is_offered_then_the_rest_is_a_choice(self):
		self.bring_back(self.order)
		status = self.assert_offers(self.order, ITEM_RATE, self.total)

		self.give_back(self.order, status["came_back"], status)

		self.assertEqual(self.amounts_of(self.order), [ITEM_RATE])
		# Paid: nothing that came back waits any more, and the unit kept is not offered on its own.
		status = self.assert_offers(self.order, 0, ITEM_RATE)
		self.give_back(self.order, status["refundable_amount"], status)
		self.assertEqual(self.amounts_of(self.order), [ITEM_RATE, ITEM_RATE])
		self.assertFalse(self.read(self.order)["can_refund"])

	def test_the_whole_order_still_goes_back_at_once(self):
		self.bring_back(self.order)
		status = self.assert_offers(self.order, ITEM_RATE, self.total)
		self.give_back(self.order, status["refundable_amount"], status)
		self.assertEqual(sum(self.amounts_of(self.order)), self.total)

	def test_a_price_reduced_is_offered_as_its_credit_note_says(self):
		"""On every unit: no quantity is left for the refund to credit the rest with, and it would refuse all the money."""
		credit_part_of(self.order, 20)
		status = self.assert_offers(self.order, 20, self.total, "credit note")
		self.assert_refused_as_told(self.order, status)
		self.give_back(self.order, status["came_back"], status)
		self.assertEqual(self.amounts_of(self.order), [20])

	def test_a_window_opened_before_the_return_gives_nothing_back(self):
		"""It still says all the money: the credit note is made in another tab, and the balance alone does not show it."""
		opened = self.assert_asks_nothing(self.order, self.total)
		self.bring_back(self.order)
		with self.assertRaisesRegex(frappe.ValidationError, "has changed"):
			self.give_back(self.order, opened["refundable_amount"], opened)
		self.assertEqual(self.amounts_of(self.order), [])

		opened = self.read(self.order)
		self.bring_back(self.order)
		with self.assertRaisesRegex(frappe.ValidationError, "has changed"):
			self.give_back(self.order, opened["came_back"], opened)

	def test_an_order_nothing_came_back_of_asks_nothing(self):
		status = self.assert_asks_nothing(self.order, self.total)
		self.give_back(self.order, status["refundable_amount"], status)
		self.assertEqual(self.amounts_of(self.order), [self.total])

	def test_all_that_came_back_asks_nothing(self):
		self.bring_back(self.order, 2)
		status = self.assert_asks_nothing(self.order, self.total)
		self.give_back(self.order, status["refundable_amount"], status)
		self.assertEqual(self.amounts_of(self.order), [self.total])

	def test_who_may_not_pay_reads_nothing_of_it(self):
		self.bring_back(self.order)
		with acting_as("sales_user"):
			status = get_sales_order_refund_status(self.order.name)
		self.assertFalse(status["can_record_payment"])
		self.assertNotIn("came_back", status)

	def test_a_payout_the_provider_failed_is_offered_again(self):
		"""Its credit note reads as paid until the next refund cancels that entry."""
		self.bring_back(self.order)
		status = self.read(self.order)
		self.give_back(self.order, status["came_back"], status)
		frappe.set_user("Administrator")
		request = self.make_refund_request(self.order, refunded=0)
		[payout] = self.refunds_for(self.order)
		frappe.get_doc(
			{
				"doctype": "Gateway Refund",
				"name": frappe.generate_hash(length=12),
				"payment_request": request.name,
				"payment_entry": payout.name,
				"status": "Failed",
				"amount": ITEM_RATE,
			}
		).db_insert()

		status = self.assert_offers(self.order, ITEM_RATE, self.total)
		self.give_back(self.order, status["came_back"], status)
		self.assertEqual(self.amounts_of(self.order), [ITEM_RATE])
		self.assertEqual(frappe.db.get_value("Payment Entry", payout.name, "docstatus"), 2)


class TestAnotherCurrency(OfferCase):
	def test_it_is_told_in_the_orders_currency(self):
		"""The credit notes count in the books' currency."""
		frappe.db.set_single_value(
			"Accounts Settings", "allow_multi_currency_invoices_against_single_party_account", 1
		)
		order = make_test_sales_order(submit=False)
		order.currency, order.conversion_rate = "EUR", 0.9
		order.save(ignore_permissions=True)
		order.submit()
		order = self.make_paid_order(order)
		half = flt(order.grand_total) / 2
		self.bring_back(order)

		status = self.assert_offers(order, half, 2 * half)
		self.assertEqual(status["currency"], "EUR")
		self.give_back(order, status["came_back"], status)
		self.assertEqual(self.amounts_of(order), [flt(half * 0.9, 2)])
		self.assert_offers(order, 0, half)

	def test_it_never_says_more_than_the_credit_notes_owe(self):
		"""Notes of 276.17 and 1.76 at 1.07: 277.93 would be worth a cent more than both."""
		self.assertEqual(refund_offer.count_in_the_orders_currency(297.38, 1.07, 2), 277.92)
		self.assertEqual(refund_offer.count_in_the_orders_currency(135, 0.9, 2), 150)


class TestTheDeliveryAlone(OfferCase):
	"""All the goods came back and the shop kept its delivery: the refund would refuse that fee without a credit note."""

	def setUp(self):
		super().setUp()
		order = make_order(shipping_and_cod=True)
		self.goods = 2 * ITEM_RATE
		self.order = self.make_paid_order(order)
		self.fees = flt(self.order.grand_total) - self.goods
		self.assertGreaterEqual(self.fees, SHIPPING)

	def test_it_is_never_offered_without_its_credit_note(self):
		self.bring_back(self.order, 2)
		status = self.assert_offers(self.order, self.goods, self.goods + self.fees, "credit note")
		self.give_back(self.order, status["came_back"], status)
		self.assertEqual(self.amounts_of(self.order), [self.goods])

		status = self.assert_offers(self.order, 0, self.fees, invoice_of(self.order))
		self.assert_refused_as_told(self.order, status)

	def test_it_goes_back_with_the_article_the_customer_kept(self):
		self.bring_back(self.order)
		status = self.assert_offers(self.order, ITEM_RATE, self.goods + self.fees)
		self.give_back(self.order, status["refundable_amount"], status)
		self.assertEqual(sum(self.amounts_of(self.order)), self.goods + self.fees)

	def test_the_credit_note_the_window_asks_for_can_be_made(self):
		"""The accountant writes it on the invoice: a line without an article, which names no order."""
		self.bring_back(self.order, 2)
		status = self.read(self.order)
		self.give_back(self.order, status["came_back"], status)
		self.credit_the_delivery()

		status = self.read(self.order)
		self.assertEqual(flt(status.get("came_back"), 2), SHIPPING)
		self.give_back(self.order, status["came_back"], status)
		self.assertEqual(self.amounts_of(self.order), sorted([SHIPPING, self.goods]))

	def test_a_credit_note_that_cannot_be_made_closes_nothing(self):
		"""The delivery rule changed since: ERPNext refuses the credit note of the rest, and not what came back."""
		self.bring_back(self.order)
		frappe.set_user("Administrator")
		address = {
			"doctype": "Address",
			"address_title": "ZZ",
			"address_type": "Shipping",
			"country": "Germany",
		}
		address |= {"address_line1": "ZZ", "city": "ZZ", "pincode": "10115"}
		address["links"] = [{"link_doctype": "Customer", "link_name": self.order.customer}]
		address = frappe.get_doc(address).insert().name
		frappe.db.set_value("Sales Invoice", invoice_of(self.order), "shipping_address_name", address)
		rule = frappe.get_doc("Shipping Rule", self.order.shipping_rule)
		rule.append("countries", {"country": "Switzerland"})
		rule.save()
		said = list(frappe.local.message_log)

		status = self.assert_offers(self.order, ITEM_RATE, self.goods + self.fees, "country")
		self.assertEqual(frappe.local.message_log, said)
		self.assert_refused_as_told(self.order, status)
		self.give_back(self.order, status["came_back"], status)
		self.assertEqual(self.amounts_of(self.order), [ITEM_RATE])

	def credit_the_delivery(self):
		note = write_by_hand(invoice_of(self.order), SHIPPING)
		self.assertEqual(note.items[0].sales_order, self.order.name)


class TestADeposit(OfferCase):
	"""Half of the money came in: giving it back undoes no invoice by itself."""

	def setUp(self):
		super().setUp()
		self.order = make_test_sales_order()
		self.order.db_set("custom_ecommerce_payment_mode", GATEWAY, update_modified=False)
		self.deposit = flt(self.order.grand_total) / 2
		reference = f"zz_part_{frappe.generate_hash(length=10)}"
		create_sales_invoice(self.order, GATEWAY, self.deposit, reference)

	def test_it_says_what_to_do_first(self):
		status = self.assert_offers(self.order, 0, self.deposit, "credit note")
		self.assert_refused_as_told(self.order, status)

	def test_the_part_a_credit_note_covers_goes_back(self):
		credit_part_of(self.order, 30)
		status = self.assert_offers(self.order, 30, self.deposit, "credit note")
		self.give_back(self.order, status["came_back"], status)
		self.assertEqual(self.amounts_of(self.order), [30])


class TestAnInvoiceForTwoOrders(OfferCase):
	def setUp(self):
		super().setUp()
		self.first = make_test_sales_order()
		self.second = self.second_order_of(self.first)
		self.total = flt(self.first.grand_total)
		self.invoice = self.invoice_for_both(self.first, self.second)
		self.pay_on_invoice(self.invoice, 2 * self.total)

	def test_each_order_gives_back_its_own(self):
		self.assert_asks_nothing(self.first, self.total)
		self.bring_back(self.first)

		status = self.assert_offers(self.first, ITEM_RATE, self.total)
		self.assertNotIn("came_back", self.read(self.second))
		self.give_back(self.first, status["came_back"], status)
		self.assertEqual(self.amounts_of(self.first), [ITEM_RATE])
		self.assert_offers(self.first, 0, ITEM_RATE)

	def test_a_charge_nobody_paid_is_not_offered(self):
		"""A delivery written on the invoice of both: a refund takes it off what goes back, whoever's it is."""
		first = make_test_sales_order()
		invoice = make_sales_invoice(first.name)
		invoice = make_sales_invoice(self.second_order_of(first).name, target_doc=invoice)
		charge = {"charge_type": "Actual", "description": "Delivery", "tax_amount": 18}
		account = frappe.db.get_value("Sales Invoice Item", {"parent": self.invoice.name}, "income_account")
		invoice.append("taxes", {**charge, "account_head": account})
		invoice.insert()
		invoice.submit()
		self.pay_on_invoice(invoice, 2 * self.total)

		status = self.assert_offers(first, 0, self.total, "credit note")
		self.assert_refused_as_told(first, status)

	def test_a_note_written_by_hand_on_it_names_neither(self):
		for order in (self.first, self.second):
			order.db_set("order_type", STORE_ORDER_TYPE)
		self.assertFalse(write_by_hand(self.invoice.name, 10).items[0].sales_order)


class TestALineThatIsNotTheOrders(OfferCase):
	def test_its_credit_note_does_not_name_the_order(self):
		"""Forty of work added to the invoice: given back, it takes nothing off what the order may still give back."""
		order = self.make_order_of_the_shop()
		invoice = make_sales_invoice(order.name)
		line = {"item_name": "Work", "description": "Work", "uom": "Nos", "conversion_factor": 1}
		account = invoice.items[0].income_account
		invoice.append("items", {**line, "qty": 1, "rate": 40, "income_account": account})
		invoice.insert()
		invoice.submit()

		with acting_as("accountant"):
			note = make_sales_return(invoice.name)
			note.set("items", [row for row in note.items if row.item_name == "Work"])
			note.insert()
		self.assertFalse(note.items[0].sales_order)

	def make_order_of_the_shop(self):
		order = make_test_sales_order()
		order.db_set("order_type", STORE_ORDER_TYPE)
		return order


class TestAnOrderBilledInPart(OfferCase):
	def test_all_its_money_is_not_offered(self):
		order = make_test_sales_order()
		paid = get_payment_entry("Sales Order", order.name, bank_account=CASH_ACCOUNT)
		paid.update({"reference_no": "ZZ-AHEAD", "reference_date": nowdate()})
		paid.insert()
		paid.submit()
		invoice = make_sales_invoice(order.name)
		invoice.items[0].qty = 1
		invoice.insert()
		invoice.submit()

		status = self.assert_offers(order, 0, flt(order.grand_total), invoice.name)
		self.assert_refused_as_told(order, status)


class TestACancelledOrder(OfferCase):
	def test_it_asks_nothing_and_gives_all_its_money_back(self):
		order = self.make_paid_order()
		total = flt(order.grand_total)
		self.act_as_shopper_of(order)
		cancel_shopper_order(order.name)
		status = self.assert_asks_nothing(order, total)
		self.give_back(order, status["refundable_amount"], status)
		self.assertEqual(self.amounts_of(order), [total])

	def test_after_a_part_came_back_it_still_does(self):
		order = self.make_paid_order()
		self.bring_back(order)
		status = self.read(order)
		self.give_back(order, status["came_back"], status)
		frappe.set_user("Administrator")
		self.act_as_shopper_of(order)
		cancel_shopper_order(order.name)
		status = self.assert_asks_nothing(order, ITEM_RATE)
		self.give_back(order, status["refundable_amount"], status)
		self.assertEqual(self.amounts_of(order), [ITEM_RATE, ITEM_RATE])


class TestOnlineMoney(OfferCase):
	def test_the_provider_is_asked_for_what_came_back(self):
		register_hidden_gateways(self.addCleanup)
		self.enterContext(testing.without_commits())
		self.addCleanup(testing.reset)
		order, request = self.make_gateway_order(make_test_sales_order())
		self.bring_back(order)
		status = self.assert_offers(order, ITEM_RATE, flt(order.grand_total))
		self.give_back(order, status["came_back"], status)
		sent = frappe.get_all("Gateway Refund", {"payment_request": request.name}, pluck="amount")
		self.assertEqual([flt(amount) for amount in sent], [ITEM_RATE])


class TestAProviderThatGivesBackOnce(swiss.SwissGatewayCase):
	"""Payrexx, Wallee and TWINT: the second part is never asked for, so it is never offered."""

	place_an_order = swiss.TestSwissGatewayPayments.place_an_order
	credit_one_unit = swiss.TestSwissGatewayPayments.credit_one_unit

	def setUp(self):
		super().setUp()
		self.enable_gateway("payrexx")

	def test_the_rest_is_not_offered(self):
		order = self.place_an_order()
		half = flt(order.grand_total) / 2
		self.credit_one_unit(order)
		staff = make_staff_user(COMMERA_ADMIN)
		frappe.set_user(staff)
		status = get_sales_order_refund_status(order.name)
		self.assertEqual((flt(status["came_back"], 2), status["waits"]), (half, None))
		create_refund_payment_entry(order.name, status["came_back"], expected_version=status["version"])
		self.assertEqual(len(self.driver.refunds), 1)

		frappe.set_user("Administrator")
		self.credit_one_unit(order)
		frappe.set_user(staff)
		status = get_sales_order_refund_status(order.name)
		self.assertEqual((flt(status["refundable_amount"], 2), status["came_back"]), (half, 0))
		self.assertRegex(status["waits"], "only once")
		with self.assertRaises(frappe.ValidationError):
			create_refund_payment_entry(order.name, half, expected_version=status["version"])
		self.assertEqual(len(self.driver.refunds), 1)


class TestMoneySentBackAndNotInTheBooks(swiss.SwissGatewayCase):
	"""An invoice paid from the customer's account at such a provider: what went back is written down, never paid again."""

	start = invoices.TestSwissInvoicePayments.start

	def setUp(self):
		super().setUp()
		self.shopper = make_website_user()
		self.order = make_test_sales_order()
		self.order.db_set("owner", self.shopper)
		self.invoice = invoices.bill(self.order)
		_session, self.request = self.start("payrexx", "Payrexx")
		frappe.set_user("Administrator")
		self.intent = self.settle(self.request)

	def write_it_down(self, sent: int):
		frappe.set_user(make_staff_user(COMMERA_ADMIN))
		status = get_sales_order_refund_status(self.order.name)
		self.assertEqual(flt(status["refundable_amount"], 2), invoices.TOTAL)
		self.assertIsNone(status.get("waits"))
		create_refund_payment_entry(
			self.order.name, status["refundable_amount"], expected_version=status["version"]
		)
		self.assertEqual(len(self.driver.refunds), sent)
		self.assertFalse(get_sales_order_refund_status(self.order.name)["can_refund"])

	def test_the_provider_said_yes_and_the_books_failed(self):
		self.request.refund(invoices.TOTAL)
		self.write_it_down(sent=1)

	def test_the_merchant_gave_it_back_at_the_provider(self):
		with patch("commera.commera_swiss_payments.bridge.send_to_the_shop"):
			self.intent.transition_to("refunded", event_source="webhook")
		self.write_it_down(sent=0)


class TestAGiftCard(TogetherCase):
	"""It takes its own share back: the window offers the money alone."""

	def setUp(self):
		# A site in French has it under another name.
		if not frappe.db.exists("Mode of Payment", cards.GATEWAY):
			mode = {
				"doctype": "Mode of Payment",
				"mode_of_payment": cards.GATEWAY,
				"enabled": 1,
				"type": "Bank",
			}
			frappe.get_doc(mode).insert(ignore_permissions=True)
		super().setUp()

	def read_as_staff(self, order) -> dict:
		frappe.set_user(cards.make_staff())
		return get_sales_order_refund_status(order.name)

	def give_back(self, order, amount: float, status: dict):
		create_refund_payment_entry(order.name, amount, expected_version=status["version"])

	def bring_one_back(self, order):
		frappe.set_user("Administrator")
		self.take_back(order)

	def amounts_in(self, status: dict) -> tuple[float, float]:
		return flt(status["came_back"], 2), flt(status["refundable_amount"], 2)

	def test_a_card_that_is_a_discount(self):
		order = self.order(card=self.card(30))
		paid = flt(self.read_as_staff(order)["refundable_amount"], 2)
		self.assertGreater(paid, 0)
		self.bring_one_back(order)

		status = self.read_as_staff(order)
		self.assertEqual((*self.amounts_in(status), status["waits"]), (flt(paid / 2, 2), paid, None))
		self.give_back(order, status["came_back"], status)
		status = self.read_as_staff(order)
		self.assertEqual((*self.amounts_in(status), status["waits"]), (0, flt(paid / 2, 2), None))
		self.give_back(order, status["refundable_amount"], status)
		self.assertFalse(self.read_as_staff(order)["can_refund"])

	def test_a_card_sold_without_vat(self):
		"""It paid as money, so the money alone is never the whole order: the refund makes no credit note by itself."""
		order = self.order(card=self.card(30, SOLD))
		paid = flt(self.read_as_staff(order)["refundable_amount"], 2)
		self.assertGreater(paid, 0)
		self.bring_one_back(order)

		status = self.read_as_staff(order)
		self.assertEqual(self.amounts_in(status), (flt(paid / 2, 2), paid))
		with self.assertRaises(frappe.ValidationError) as refused:
			self.give_back(order, status["refundable_amount"], status)
		self.assertEqual(str(refused.exception), status["waits"])
		self.give_back(order, status["came_back"], status)
		self.assertEqual(self.amounts_in(self.read_as_staff(order)), (0, flt(paid / 2, 2)))

		self.bring_one_back(order)
		status = self.read_as_staff(order)
		self.assertNotIn("waits", status)
		self.give_back(order, status["refundable_amount"], status)
		self.assertFalse(self.read_as_staff(order)["can_refund"])
