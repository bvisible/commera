# //// Neoffice — added file (no upstream equivalent)
"""An item exchanged for another: reserved by an order nobody pays, sent once the first one is back, billed for what the first
one gives back and paid by its credit note. The buyer asks as the buyer, the store answers as the store's admin."""

from unittest.mock import patch

import frappe
from erpnext.controllers.accounts_controller import update_child_qty_rate
from erpnext.selling.doctype.customer.customer import check_credit_limit
from frappe.utils.data import flt

from commera.abandoned_checkout.tracker import find_recent_order_for_checkout
from commera.api.admin.customers import read_customer_webshop_orders
from commera.api.admin.orders import build_order_tab, get_order
from commera.api.storefront import account as shop_account
from commera.api.storefront import orders as shop_orders
from commera.automation.follow_ups import bought_since
from commera.automation.quest_nodes import ordered_since
from commera.catalog.detail import get_recent_product_sales
from commera.invoice_payments import get_credited, get_pay_urls
from commera.neo_order_access import get_part_to_bill, read_what_it_asks
from commera.orders import exchanges, return_requests, store_returns
from commera.orders.cancellation import get_cancel_block_reason
from commera.orders.invoicing import get_order_due
from commera.orders.queries import is_webshop_order
from commera.orders.return_requests import ACCEPTED, CANCELLED, RECEIVED, REFUSED, answer_request
from commera.orders.shopper_view.order_detail import build_order_detail_view
from commera.orders.store_returns import describe_requests, read_row_states
from commera.platform.compat import (
	make_delivery_note,
	make_delivery_note_return,
	make_sales_invoice,
	make_sales_return,
)
from commera.platform.roles import COMMERA_ADMIN
from commera.refunds import require_credit, require_whole_credit
from commera.tests.test_account_menu import render_starter_page
from commera.tests.test_account_papers import bill, pay
from commera.tests.test_admin_orders import ITEM_RATE, acting_as
from commera.tests.test_desk_return_window import WindowCase
from commera.tests.test_desk_returns import DeskCase
from commera.tests.test_invoice_currency import MULTI_CURRENCY_FIELD
from commera.tests.test_order_access import make_staff_user
from commera.tests.test_return_credit_notes import make_order

TODAYS_PRICE = 130.0


def pay_and_reload(invoice):
	pay(invoice)
	return invoice


def row_of(line) -> dict:
	return {
		field: line.get(field) for field in ("qty", "uom", "conversion_factor", "warehouse", "delivery_date")
	}


class Exchanges:
	"""What the tests below share, beside a delivered order of two pieces."""

	def set_rules(self, offers="Exchange or refund", paid_by="Shop"):
		for name in self.reasons:
			frappe.db.set_value("Return Reason", name, {"custom_offers": offers, "custom_paid_by": paid_by})
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def ask_for_another(self, qty=1, wanted=None, order=None, item_code=None, **more):
		frappe.set_user(self.shopper)
		line = {
			"item_code": item_code or self.item_code,
			"qty": qty,
			"reason": self.reasons[0],
			"wish": "exchange",
			**({"exchange_item": wanted} if wanted else {}),
		}
		return shop_orders.request_return((order or self.order).name, [line], **more)

	def read_the_request(self, order=None):
		filters = {"sales_order": (order or self.order).name}
		return frappe.get_last_doc("Commera Return Request", filters)

	def accept(self, order=None, **offered):
		frappe.set_user("Administrator")
		return answer_request(self.read_the_request(order).name, True, **offered)

	def sell_in_sizes(self, sizes: dict, price=TODAYS_PRICE):
		"""One page selling these items by size, all at one price."""
		page = frappe.new_doc("Style Attribute Variant")
		page.update({"name": f"zz-page-{frappe.generate_hash(length=8)}", "is_published": 1})
		page.db_insert()
		price_list = frappe.db.get_single_value("Commera Settings", "default_price_list")
		for index, (size, code) in enumerate(sizes.items(), start=1):
			row = frappe.new_doc("Color Size Item")
			row.update({"parent": page.name, "parenttype": page.doctype, "parentfield": "sizes"})
			row.update({"idx": index, "size": size, "item_code": code})
			row.db_insert()
			self.set_price(code, price, price_list)

	def set_price(self, code, price, price_list=None):
		price_list = price_list or frappe.db.get_single_value("Commera Settings", "default_price_list")
		frappe.db.delete("Item Price", {"item_code": code, "price_list": price_list})
		listed = {"doctype": "Item Price", "item_code": code, "price_list": price_list}
		frappe.get_doc({**listed, "price_list_rate": price}).insert(ignore_permissions=True)

	def make_twin(self, **values) -> str:
		"""Another size of the article: kept as the first one is."""
		item = frappe.copy_doc(frappe.get_doc("Item", self.item_code), ignore_no_copy=False)
		item.item_code = f"ZZ-TWIN-{frappe.generate_hash(length=8)}"
		item.update(values)
		return item.insert(ignore_permissions=True).name

	def notes(self, order=None) -> list:
		filters = {"customer": (order or self.order).customer, "is_return": 1, "docstatus": 1}
		return [
			frappe.get_doc("Sales Invoice", name)
			for name in frappe.get_all("Sales Invoice", filters, pluck="name")
		]

	def invoice_of_the_new_item(self, request):
		names = exchanges.read_order_invoices(request.exchange_order)
		return frappe.get_doc("Sales Invoice", names[0]) if names else None

	def send(self, order_name):
		with acting_as("warehouse"):
			note = make_delivery_note(order_name)
			note.insert()
			note.submit()
		return note


class ExchangeCase(Exchanges, DeskCase):
	def setUp(self):
		super().setUp()
		self.set_rules()

	def deliver(self, order, qty=None):
		return super(DeskCase, self).deliver(order, qty)  # an article without stock: as many as one likes


class TestWhatIsOffered(ExchangeCase):
	def test_the_same_item_and_the_other_sizes_of_its_page(self):
		large, dearer = self.make_twin(), self.make_twin()
		gone = self.make_twin(disabled=1)
		self.sell_in_sizes({"M": self.item_code, "L": large, "XL": dearer, "XXL": gone})
		self.set_price(dearer, TODAYS_PRICE + 10)
		frappe.set_user(self.shopper)

		options = shop_orders.get_return_options(self.order.name)

		offered = options["exchange"][self.item_code]
		self.assertTrue(offered["same"])
		self.assertEqual(
			[(choice["item_code"], choice["label"], choice["state"]) for choice in offered["choices"]],
			[(self.item_code, "M", "current"), (large, "L", "in_stock")],
			"neither a dearer size nor one the shop no longer sells",
		)
		self.assertEqual(options["refunds"], {self.item_code: ITEM_RATE})
		self.assertEqual(options["reasons"][0]["offers"], ["exchange", "refund"])
		self.assertEqual(options["reasons"][0]["paid_by"], "shop")

	def test_the_page_is_told_what_the_erp_rounds_the_order_to(self):
		for off, written, coin in ((0, 0.05, 0.05), (0, 0, 1), (1, 0.05, 0)):
			with self.subTest(disable_rounded_total=off, written=written):
				frappe.set_user("Administrator")
				frappe.db.set_value(
					"Currency", self.order.currency, "smallest_currency_fraction_value", written
				)
				self.order.db_set("disable_rounded_total", off)
				frappe.set_user(self.shopper)
				self.assertEqual(shop_orders.get_return_options(self.order.name)["coin"], coin)

	def test_a_shop_that_only_refunds_offers_nothing_else(self):
		self.set_rules("Refund", "Customer")
		frappe.set_user(self.shopper)
		self.assertEqual(shop_orders.get_return_options(self.order.name)["exchange"], {})
		with self.assertRaises(frappe.ValidationError):
			self.ask_for_another()

	def test_an_order_paid_with_points_is_refunded(self):
		bill(self.order)
		self.order.db_set("custom_loyalty_points", 100)
		frappe.set_user(self.shopper)
		self.assertEqual(shop_orders.get_return_options(self.order.name)["exchange"], {})
		with self.assertRaises(frappe.ValidationError):
			self.ask_for_another()

	def test_an_item_of_another_page_or_sold_out_is_refused(self):
		stranger = self.make_twin()
		empty = self.make_twin(is_stock_item=1)
		self.sell_in_sizes({"M": self.item_code, "L": empty})
		for wanted in (stranger, empty, "ZZ-NO-SUCH-ITEM"):
			with self.subTest(wanted=wanted), self.assertRaises(frappe.ValidationError):
				self.ask_for_another(wanted=wanted)

	def test_a_size_sold_out_meanwhile_is_named_as_it_is_sold(self):
		"""« Veste-M-DNV is sold out: choose another size » was read by the merchant, whose window offers none."""
		wanted = self.make_twin(is_stock_item=0)
		self.sell_in_sizes({"M": self.item_code, "L": wanted})
		bill(self.order)
		self.ask_for_another(wanted=wanted)
		sold = "commera.orders.exchanges.name_as_sold"
		with (
			patch.object(exchanges, "is_held", return_value=False),
			patch(sold, return_value={wanted: "Apron"}),
		):
			with self.assertRaisesRegex(
				frappe.ValidationError, "^Apron, size L is sold out. Offer a refund instead."
			):
				self.accept()
			frappe.set_user(self.shopper)
			with self.assertRaisesRegex(
				frappe.ValidationError, "^Apron, size L is sold out: choose another size"
			):
				exchanges.require_stock({wanted: 1})


class TestTheOrderOfTheNewItem(ExchangeCase):
	def test_the_answer_reserves_it_and_nobody_pays(self):
		large = self.make_twin()
		self.sell_in_sizes({"M": self.item_code, "L": large})
		bill(self.order)
		self.ask_for_another(wanted=large)

		request = self.accept()

		order = frappe.get_doc("Sales Order", request.exchange_order)
		self.assertEqual((request.status, request.wish, request.paid_by), (ACCEPTED, "Exchange", "Shop"))
		self.assertEqual((order.docstatus, order.owner), (1, self.shopper))
		self.assertEqual([(row.item_code, row.qty, row.rate) for row in order.items], [(large, 1, ITEM_RATE)])
		self.assertEqual(flt(order.grand_total), request.amount)
		self.assertEqual(get_order_due(order), 0)
		page = get_order(order.name)
		self.assertEqual((page["payment_state"]["label"], page["amount_due"]), ("No payment due", 0))
		self.assertEqual(page["exchange_of"], {"order": self.order.name, "request": request.name})
		frappe.set_user(self.shopper)
		view = build_order_detail_view(order.name)
		self.assertTrue(view["payment_summary"]["nothing_due"])
		self.assertEqual(shop_account.get_order(order.name)["exchange_of"]["name"], self.order.name)

	def test_its_buyer_gets_the_answer_and_no_other_word(self):
		self.order.db_set("contact_email", self.shopper)
		bill(self.order)
		self.ask_for_another()
		request = self.accept()
		self.assertEqual([call.args[0] for call in self.mails.call_args_list], ["return_accepted"])
		self.assertFalse(frappe.db.exists("Commera Event", {"reference_name": request.exchange_order}))

	def test_it_is_no_second_sale(self):
		bill(self.order)
		self.ask_for_another()
		request = self.accept()
		order = frappe.qb.DocType("Sales Order")
		names = [self.order.name, request.exchange_order]
		sold = (
			frappe.qb.from_(order).select(order.name).where(order.name.isin(names) & is_webshop_order(order))
		)
		self.assertEqual(sold.run(pluck=True), [self.order.name])

	def test_an_order_not_billed_yet_is_billed_first(self):
		self.ask_for_another()
		with self.assertRaises(frappe.ValidationError):
			self.accept()

	def test_the_store_gives_the_money_back_instead(self):
		self.ask_for_another()
		request = self.accept(wish="Refund", paid_by="Customer")
		self.assertEqual(
			(request.wish, request.paid_by, request.exchange_order), ("Refund", "Customer", None)
		)
		self.assertFalse(request.items[0].exchange_item)

	def test_the_store_offers_the_same_item_instead_of_a_refund(self):
		bill(self.order)
		self.ask()
		request = self.accept(wish="Exchange")
		self.assertEqual(request.items[0].exchange_item, self.item_code)
		self.assertTrue(request.exchange_order)


class TestTheParcelOfTheNewItem(ExchangeCase):
	def test_it_waits_for_the_first_item(self):
		bill(self.order)
		self.ask_for_another()
		request = self.accept()
		with self.assertRaises(frappe.ValidationError):
			self.send(request.exchange_order)

		self.bring_back()

		self.assertEqual(self.read_the_request().status, RECEIVED)
		self.assertEqual(read_row_states([self.order.name])[self.order.name]["key"], "exchange_to_send")
		self.assertEqual(self.send(request.exchange_order).docstatus, 1)
		self.assertEqual(read_row_states([self.order.name]), {})
		self.assertEqual(describe_requests(self.order.name)["open"], [])

	def test_it_leaves_at_once_when_the_store_says_so(self):
		self.set_store(custom_exchange_leaves="At once")
		bill(self.order)
		self.ask_for_another()
		self.assertEqual(self.send(self.accept().exchange_order).docstatus, 1)

	def test_an_invoice_that_moves_the_stock_waits_as_well(self):
		bill(self.order)
		self.ask_for_another()
		order_name = self.accept().exchange_order
		with acting_as("accountant"):
			invoice = make_sales_invoice(order_name)
			invoice.update_stock = 1
			invoice.insert()
			with self.assertRaisesRegex(frappe.ValidationError, "not back yet"):
				invoice.submit()

	def test_the_store_does_not_see_it_to_ship_before_its_time(self):
		bill(self.order)
		self.ask_for_another()
		name = self.accept().exchange_order
		self.assertEqual(self.get_tab(name), "waiting")
		self.bring_back()
		self.assertEqual(self.get_tab(name), "to_ship")

	def get_tab(self, name) -> str:
		order = frappe.qb.DocType("Sales Order")
		return frappe.qb.from_(order).select(build_order_tab()).where(order.name == name).run()[0][0]


class TestWhatCannotEndWell(ExchangeCase):
	"""Money given back beside a new item nobody pays: refused before anything is written."""

	def assert_nothing_moved(self, request):
		self.assertEqual(self.notes(), [])
		request.reload()
		self.assertEqual((request.status, request.return_delivery_note), (ACCEPTED, None))

	def assert_it_can_be_refunded(self, request, qty=1):
		answer_request(request.name, True, wish="Refund")
		self.assertEqual(frappe.db.get_value("Sales Order", request.exchange_order, "docstatus"), 2)
		self.bring_back(qty=qty)
		request.reload()
		self.assertEqual((request.status, request.wish), (RECEIVED, "Refund"))
		self.assertIsNone(self.invoice_of_the_new_item(request))

	def test_half_of_it_does_not_come_back(self):
		pay(bill(self.order))
		self.ask_for_another(qty=2)
		request = self.accept()
		with self.assertRaisesRegex(frappe.ValidationError, "all its items at once"):
			self.bring_back(qty=1)
		self.assert_nothing_moved(request)

		self.assert_it_can_be_refunded(request)
		[note] = self.notes()
		self.assertEqual(
			flt(note.outstanding_amount), -ITEM_RATE, "the half that came back is the buyer's money"
		)

	def test_the_draft_of_its_return_is_not_written_twice(self):
		"""Where the ERP has no returns window, the first yes writes the note the store submits when the goods are back."""
		bill(self.order)
		self.ask_for_another()
		frappe.set_user("Administrator")
		drafts = {"return_against": self.note.name, "docstatus": 0}
		with patch.object(store_returns, "goes_to_the_window", return_value=False):
			request = store_returns.answer(self.read_the_request().name, True)
			self.assertEqual(frappe.db.count("Delivery Note", drafts), 1)
			store_returns.answer(request.name, True, wish="Refund")
		self.assertEqual(frappe.db.count("Delivery Note", drafts), 1)

	def test_what_was_credited_by_hand_pays_nothing_more(self):
		first = pay_and_reload(bill(self.order))
		self.ask_for_another()
		request = self.accept()
		by_hand = make_sales_return(first.name)
		by_hand.insert(ignore_permissions=True)
		by_hand.submit()
		with self.assertRaisesRegex(frappe.ValidationError, "credited already"):
			self.bring_back()
		self.assert_it_can_be_refunded(request)

	def test_two_invoices_cannot_pay_one_item(self):
		bill(self.order, qty=1)
		bill(self.order)
		self.ask_for_another(qty=2)
		with self.assertRaisesRegex(frappe.ValidationError, "several invoices"):
			self.accept()
		self.assertEqual(self.accept(wish="Refund").status, ACCEPTED)

	def test_what_was_delivered_and_never_billed_is_billed_first(self):
		"""One of two pieces billed: what comes back comes off the other, and no credit note would pay the new item."""
		bill(self.order, qty=1)
		self.ask_for_another()
		with self.assertRaisesRegex(frappe.ValidationError, "Write the invoice"):
			self.accept()

	def test_an_order_on_hold_is_opened_first(self):
		bill(self.order)
		self.ask_for_another()
		request = self.accept()
		frappe.get_doc("Sales Order", request.exchange_order).update_status("On Hold")
		with self.assertRaisesRegex(frappe.ValidationError, "on hold"):
			self.bring_back()
		self.assert_nothing_moved(request)

	def test_all_the_money_of_the_order_does_not_go_back(self):
		pay(bill(self.order))
		self.ask_for_another()
		request = self.accept()
		for refuse in (
			lambda: require_credit(self.order.name, 2 * ITEM_RATE, True),
			lambda: require_whole_credit(self.order.name),
		):
			with self.assertRaisesRegex(frappe.ValidationError, "being exchanged"):
				refuse()
		self.bring_back()
		exchanges.refuse_to_refund_an_exchange(self.order.name)
		with self.assertRaisesRegex(frappe.ValidationError, "is over"):
			answer_request(request.name, True, wish="Refund")

	def test_the_invoice_it_will_pay_is_not_credited_by_hand(self):
		"""Billed and owed by nobody, the new item would leave with nothing paid for it."""
		pay(bill(self.order))
		self.ask_for_another()
		request = self.accept()
		invoice = bill(frappe.get_doc("Sales Order", request.exchange_order))
		with acting_as("accountant"):
			by_hand = make_sales_return(invoice.name)
			by_hand.insert()
			with self.assertRaisesRegex(frappe.ValidationError, "cancel this invoice instead"):
				by_hand.submit()
			by_hand.reload()
			by_hand.items[0].sales_order = None  # a line that names no order is no way round
			with self.assertRaisesRegex(frappe.ValidationError, "cancel this invoice instead"):
				by_hand.submit()
		by_hand.reload().delete()
		self.bring_back()
		invoice.reload()
		self.assertEqual(flt(invoice.outstanding_amount), 0)

	def test_a_new_item_the_store_collected_is_credited_as_any_other(self):
		"""The first one is back without its credit note, and the store took the money instead: nothing waits any more."""
		pay(bill(self.order))
		self.ask_for_another()
		request = self.accept()
		request.db_set("status", RECEIVED)
		invoice = pay_and_reload(bill(frappe.get_doc("Sales Order", request.exchange_order)))
		with acting_as("accountant"):
			by_hand = make_sales_return(invoice.name)
			by_hand.insert()
			by_hand.submit()
		self.assertEqual(by_hand.docstatus, 1)

	def test_the_invoice_it_pays_is_not_cancelled_alone(self):
		pay(bill(self.order))
		self.ask_for_another()
		request = self.accept()
		self.bring_back()
		invoice = self.invoice_of_the_new_item(request)
		with self.assertRaisesRegex(frappe.ValidationError, "both go together"):
			invoice.cancel()


class TestAtOnce(ExchangeCase):
	def setUp(self):
		super().setUp()
		self.set_store(custom_exchange_leaves="At once")
		pay(bill(self.order))
		self.ask_for_another()
		self.request = self.accept()
		self.new_order = frappe.get_doc("Sales Order", self.request.exchange_order)

	def test_its_invoice_is_not_asked_of_the_buyer_who_still_sends_the_first_one(self):
		self.send(self.new_order.name)
		invoice = bill(self.new_order)
		self.assertEqual(get_credited([invoice.name]), {invoice.name})
		self.assertEqual(get_pay_urls([invoice]), {})
		self.assertEqual(get_order_due(self.new_order), 0)

		self.bring_back()

		invoice.reload()
		self.assertEqual(flt(invoice.outstanding_amount), 0, "the store's own invoice is the one paid")
		self.assertEqual(self.notes()[0].outstanding_amount, 0)

	def test_the_new_item_that_comes_back_before_the_first_one_is_taken(self):
		"""It does not fit either: its own credit note takes its invoice off, and the first item is given back in money."""
		sent = self.send(self.new_order.name)
		invoice = bill(self.new_order)
		back = make_delivery_note_return(sent.name)
		back.insert(ignore_permissions=True)
		back.submit()
		invoice.reload()
		self.assertEqual(flt(invoice.outstanding_amount), 0)

		self.bring_back()

		first = next(note for note in self.notes() if note.items[0].sales_order == self.order.name)
		self.assertEqual(flt(first.outstanding_amount), -ITEM_RATE)

	def test_a_first_item_that_never_comes_back_is_paid_for(self):
		self.send(self.new_order.name)
		request = answer_request(self.request.name, False, "It never came back")
		self.assertEqual(request.status, REFUSED)
		self.new_order.reload()
		self.assertEqual(self.new_order.docstatus, 1)
		self.assertEqual(get_order_due(self.new_order), ITEM_RATE)
		invoice = bill(self.new_order)
		self.assertEqual(get_credited([invoice.name]), set())

	def test_what_an_added_item_leaves_to_pay_is_said_on_its_page(self):
		"""The credit note paid a part of it: the page said « Nothing to pay », then the total of the whole order."""
		self.send(self.new_order.name)
		answer_request(self.request.name, False)
		frappe.set_user(self.shopper)
		view = build_order_detail_view(self.new_order.name)
		self.assertEqual(view["payment_summary"]["left_to_pay"], ITEM_RATE)
		frappe.local.form_dict = frappe._dict(order_id=self.new_order.name)
		self.addCleanup(setattr, frappe.local, "form_dict", frappe._dict())
		page = render_starter_page("account/orders/detail")
		self.assertIn("data-left-to-pay", page)
		self.assertNotIn("data-nothing-to-pay", page)

	def test_its_buyer_reads_that_the_new_item_is_to_be_paid(self):
		self.assertFalse(exchanges.read_first_order(self.new_order.name)["is_owed"])
		self.send(self.new_order.name)
		[request] = return_requests.read_requests([self.order.name])
		self.assertTrue(request.exchange["is_under_way"])
		self.assertEqual(request.exchange["due"], 0)

		answer_request(self.request.name, False)

		[request] = return_requests.read_requests([self.order.name])
		self.assertEqual(request.exchange["due"], ITEM_RATE)
		self.assertTrue(exchanges.read_first_order(self.new_order.name)["is_owed"])

	def test_a_credit_note_written_beside_it_leaves_a_way_out(self):
		"""The new item is gone, the first one is back, and its credit note paid nobody: the buyer owes the new one."""
		self.send(self.new_order.name)
		self.request.db_set({"status": RECEIVED, "credit_note": None})
		self.assertEqual(get_order_due(self.new_order), 0)
		self.assertTrue(describe_requests(self.order.name)["open"], "the store still has to settle it")

		request = answer_request(self.request.name, True, wish="Refund")

		self.assertEqual((request.status, request.wish), (RECEIVED, "Refund"))
		self.assertEqual(get_order_due(self.new_order), ITEM_RATE)
		order = frappe.qb.DocType("Sales Order")
		mine = (order.name == self.new_order.name) & is_webshop_order(order)
		self.assertTrue(frappe.qb.from_(order).select(order.name).where(mine).run(), "a sale as any other")

	def test_half_of_it_back_says_how_to_go_on_once_the_new_one_has_left(self):
		order = make_order()
		order.db_set("owner", self.shopper)
		bill(order)
		note = super().deliver(order)
		self.ask_for_another(qty=2, order=order, item_code=order.items[0].item_code)
		self.send(self.accept(order).exchange_order)
		back = make_delivery_note_return(note.name)
		back.items[0].qty = -1
		back.insert(ignore_permissions=True)
		with self.assertRaisesRegex(frappe.ValidationError, "close the exchange"):
			back.submit()

	def test_one_that_has_left_is_not_turned_into_a_refund(self):
		self.send(self.new_order.name)
		with self.assertRaisesRegex(frappe.ValidationError, "has left"):
			answer_request(self.request.name, True, wish="Refund")


class TestTheMoney(ExchangeCase):
	def assert_settled(self, request, order=None):
		[note] = self.notes(order)
		invoice = self.invoice_of_the_new_item(request)
		asked, given = [flt(doc.rounded_total or doc.grand_total) for doc in (invoice, note)]
		self.assertEqual(asked, -given)
		self.assertEqual((flt(invoice.outstanding_amount), flt(note.outstanding_amount)), (0, 0))
		return invoice, note

	def test_the_credit_note_pays_the_new_item(self):
		first = bill(self.order)
		pay(first)
		self.ask_for_another()
		request = self.accept()
		self.bring_back()
		self.assert_settled(request)
		first.reload()
		self.assertEqual(flt(first.outstanding_amount), 0)
		frappe.set_user(self.admin)
		page = get_order(self.order.name)
		self.assertEqual((page["payment_state"]["key"], page["refunded_amount"]), ("paid", 0))
		[told] = page["return_requests"]
		self.assertEqual((told["exchange"]["is_settled"], told["exchange"]["is_reserved"]), (True, True))
		self.assertEqual([step["key"] for step in told["steps"]], ["asked", "accepted", "back", "sent"])

	def test_the_card_of_the_exchange_says_alone_that_all_of_it_came_back(self):
		pay(bill(self.order))
		self.ask_for_another(qty=2)
		self.accept()
		self.bring_back(qty=2)
		frappe.set_user(self.shopper)
		view = build_order_detail_view(self.order.name)
		self.assertEqual((view["badge"]["key"], view["return_tells"]), ("returned", True))
		self.read_the_request().db_set("status", REFUSED)
		self.assertFalse(build_order_detail_view(self.order.name)["return_tells"])

	def test_an_invoice_not_paid_yet_stays_due(self):
		"""An order on account: the buyer owes for the first item what the new one is worth."""
		first = bill(self.order)
		self.ask_for_another()
		request = self.accept()
		self.bring_back()
		self.assert_settled(request)
		first.reload()
		self.assertEqual(flt(first.outstanding_amount), 2 * ITEM_RATE)

	def test_the_discount_and_the_tax_of_the_first_item_are_the_new_ones(self):
		for terms in (
			{"discount": 33.33},
			{"tax": True},
			{"discount": 10.01, "tax": True},
			{"shipping_and_cod": True},
		):
			with self.subTest(**terms):
				frappe.set_user("Administrator")
				order = make_order(**terms)
				order.db_set("owner", self.shopper)
				bill(order)
				note = super().deliver(order)
				self.ask_for_another(order=order, item_code=order.items[0].item_code)
				request = self.accept(order)
				back = make_delivery_note_return(note.name)
				back.items[0].qty = -1
				back.insert(ignore_permissions=True)
				back.submit()
				invoice, credit = self.assert_settled(request, order)
				# Where the site rounds its totals to a coin, the taxes differ by a part of it at most.
				self.assertAlmostEqual(
					flt(invoice.total_taxes_and_charges),
					-flt(credit.total_taxes_and_charges),
					delta=abs(flt(invoice.grand_total) + flt(credit.grand_total)) + exchanges.CENT,
				)

	def test_what_comes_back_with_it_is_still_refunded(self):
		bill(self.order)
		self.ask_for_another()
		request = self.accept()
		self.bring_back(qty=2)
		[note] = self.notes()
		self.assertEqual(flt(self.invoice_of_the_new_item(request).outstanding_amount), 0)
		self.assertEqual(flt(note.grand_total), -2 * ITEM_RATE)
		first = frappe.get_doc("Sales Invoice", note.return_against)
		self.assertEqual(flt(first.outstanding_amount) + flt(note.outstanding_amount), ITEM_RATE)

	def test_a_cancelled_credit_note_takes_the_invoice_of_the_new_item_with_it(self):
		pay(bill(self.order))
		self.ask_for_another()
		request = self.accept()
		back = self.bring_back()
		[note] = self.notes()
		invoice = self.invoice_of_the_new_item(request)

		note.cancel()
		back.reload()
		back.cancel()

		self.assertEqual(frappe.db.get_value("Sales Invoice", invoice.name, "docstatus"), 2)
		request.reload()
		self.assertEqual(request.status, ACCEPTED)
		self.assertEqual(frappe.db.get_value("Sales Order", request.exchange_order, "docstatus"), 1)
		self.bring_back()
		self.assertEqual(flt(self.invoice_of_the_new_item(request).outstanding_amount), 0)

	def test_a_credit_note_whose_new_item_has_left_stays(self):
		pay(bill(self.order))
		self.ask_for_another()
		request = self.accept()
		self.bring_back()
		self.send(request.exchange_order)
		with self.assertRaises(frappe.ValidationError):
			self.notes()[0].cancel()

	def test_a_buyer_over_their_limit_still_brings_it_back(self):
		first = bill(self.order)
		self.ask_for_another()
		request = self.accept()
		customer = frappe.get_doc("Customer", self.order.customer)
		customer.append("credit_limits", {"company": first.company, "credit_limit": 1})
		customer.credit_limits[-1].db_insert()
		with self.assertRaises(frappe.ValidationError):
			check_credit_limit(customer.name, first.company)
		self.bring_back()
		self.assert_settled(request)

	def test_two_in_one_parcel_share_its_total_to_the_coin(self):
		"""Twice 10.03 make 20.05 on the credit note, not twice 10.05. A currency with no coin written is rounded to the unit."""
		currency = self.order.currency
		self.addCleanup(frappe.clear_document_cache, "Currency", currency)
		for coin, price in ((0.05, 10.03), (0.05, 10.02), (0, 499.6)):
			with self.subTest(coin=coin, price=price):
				frappe.db.set_value("Currency", currency, "smallest_currency_fraction_value", coin)
				frappe.clear_document_cache("Currency", currency)
				order = self.make_order_of_two(price)
				note = super().deliver(order)
				frappe.set_user(self.shopper)
				for row in order.items:
					self.ask_for_another(order=order, item_code=row.item_code)
				names = frappe.get_all("Commera Return Request", {"sales_order": order.name}, pluck="name")
				frappe.set_user("Administrator")
				requests = [answer_request(name, True) for name in names]
				back = make_delivery_note_return(note.name)
				back.insert(ignore_permissions=True)
				back.submit()

				[credit] = self.notes(order)
				invoices = [self.invoice_of_the_new_item(request) for request in requests]
				self.assertEqual(len(invoices), 2)
				self.assertEqual([flt(invoice.outstanding_amount) for invoice in invoices], [0, 0])
				self.assertEqual(flt(credit.outstanding_amount), 0)
				self.assertEqual(
					flt(sum(invoice.rounded_total for invoice in invoices), 2), -flt(credit.rounded_total)
				)

	def make_order_of_two(self, price):
		order = make_order()
		other = frappe.copy_doc(order)
		other.disable_rounded_total = 0
		other.append("items", {**row_of(other.items[0]), "item_code": self.make_twin()})
		for row in other.items:
			row.update({"qty": 1, "rate": price, "price_list_rate": price})
		other.insert(ignore_permissions=True)
		other.submit()
		other.db_set("owner", self.shopper)
		bill(other)
		return other

	def test_an_item_added_to_the_new_order_is_the_buyers_to_pay(self):
		pay(bill(self.order))
		self.ask_for_another()
		request = self.accept()
		order = frappe.get_doc("Sales Order", request.exchange_order)
		row = order.items[0]
		lines = [
			{"docname": row.name, "item_code": row.item_code, "qty": 1, "rate": row.rate},
			{"item_code": self.make_twin(), "qty": 1, "rate": 40, "delivery_date": order.delivery_date},
		]
		update_child_qty_rate("Sales Order", frappe.as_json(lines), order.name)
		self.bring_back()
		order.reload()
		self.assertEqual(flt(self.invoice_of_the_new_item(request).outstanding_amount), 40)
		self.assertEqual(get_order_due(order), 40)
		with self.assertRaisesRegex(frappe.ValidationError, "collect what is left"):
			self.send(order.name)
		# What was exchanged is paid: the rest of the first order may go back.
		exchanges.refuse_to_refund_an_exchange(self.order.name)

	def exchange_two_and_bring_them_back(self, price, change):
		"""Two exchanges of one parcel, the first new order changed by the store: (its invoice, the other, the credit note)."""
		order = self.make_order_of_two(price)
		pay(frappe.get_doc("Sales Invoice", self.invoice_of(order)))
		note = super().deliver(order)
		for row in order.items:
			self.ask_for_another(order=order, item_code=row.item_code)
		filters = {"sales_order": order.name}
		names = frappe.get_all("Commera Return Request", filters, pluck="name", order_by="creation asc")
		frappe.set_user("Administrator")
		requests = [answer_request(name, True) for name in names]
		change(frappe.get_doc("Sales Order", requests[0].exchange_order))
		back = make_delivery_note_return(note.name)
		back.insert(ignore_permissions=True)
		back.submit()
		return *(self.invoice_of_the_new_item(request) for request in requests), self.notes(order)[0]

	def test_what_the_store_changes_in_one_exchange_is_not_taken_from_the_other(self):
		def add_an_item(order):
			row = order.items[0]
			lines = [
				{"docname": row.name, "item_code": row.item_code, "qty": 1, "rate": row.rate},
				{"item_code": self.make_twin(), "qty": 1, "rate": 40, "delivery_date": order.delivery_date},
			]
			update_child_qty_rate("Sales Order", frappe.as_json(lines), order.name)

		def lower_the_price(order):
			row = order.items[0]
			line = {"docname": row.name, "item_code": row.item_code, "qty": 1, "rate": 30}
			update_child_qty_rate("Sales Order", frappe.as_json([line]), order.name)

		for change, first, owed, open_credit in ((add_an_item, 90, 40, 0), (lower_the_price, 30, 0, -20)):
			with self.subTest(change=change.__name__):
				changed, other, credit = self.exchange_two_and_bring_them_back(50, change)
				self.assertEqual((flt(changed.grand_total), flt(changed.outstanding_amount)), (first, owed))
				self.assertEqual((flt(other.grand_total), flt(other.outstanding_amount)), (50, 0))
				self.assertEqual(flt(credit.outstanding_amount), open_credit)

	def test_an_order_in_another_currency_is_exchanged_to_the_centime(self):
		"""100 euros at 1.10 are 110 on an account kept in the money of the company: the credit note pays the 110."""
		previous = frappe.db.get_single_value("Accounts Settings", MULTI_CURRENCY_FIELD)
		self.addCleanup(frappe.db.set_single_value, "Accounts Settings", MULTI_CURRENCY_FIELD, previous)
		frappe.db.set_single_value("Accounts Settings", MULTI_CURRENCY_FIELD, 1)
		order = frappe.copy_doc(make_order())
		foreign = "EUR" if order.currency != "EUR" else "USD"
		order.update({"currency": foreign, "conversion_rate": 1.1, "ignore_pricing_rule": 1})
		order.insert(ignore_permissions=True)
		order.submit()
		order.db_set("owner", self.shopper)
		first = bill(order)
		self.assertNotEqual(first.party_account_currency, foreign)
		note = super().deliver(order)
		self.ask_for_another(order=order, item_code=order.items[0].item_code)
		request = self.accept(order)
		new_order = frappe.get_doc("Sales Order", request.exchange_order)
		row = new_order.items[0]
		lines = [
			{"docname": row.name, "item_code": row.item_code, "qty": 1, "rate": row.rate},
			{"item_code": self.make_twin(), "qty": 1, "rate": 40, "delivery_date": new_order.delivery_date},
		]
		update_child_qty_rate("Sales Order", frappe.as_json(lines), new_order.name)
		back = make_delivery_note_return(note.name)
		back.items[0].qty = -1
		back.insert(ignore_permissions=True)
		back.submit()
		[credit] = self.notes(order)
		invoice = self.invoice_of_the_new_item(request)
		self.assertEqual((invoice.currency, flt(invoice.conversion_rate)), (foreign, 1.1))
		self.assertEqual(flt(credit.outstanding_amount), 0)
		# The 40 added, in the money of the account.
		self.assertAlmostEqual(flt(invoice.outstanding_amount), 44)
		new_order.reload()
		self.assertEqual(get_order_due(new_order), 40)
		[told] = exchanges.tell_the_window(credit)
		self.assertEqual(told["amount"], -flt(credit.grand_total))

	def test_what_an_invoice_adds_beside_the_order_leaves_the_rest_to_bill(self):
		"""One piece of two billed with 100 of something else: the second piece is billed as well, nobody gets it for nothing."""
		pay(bill(self.order))
		self.ask_for_another(qty=2)
		request = self.accept()
		with acting_as("accountant"):
			dearer = make_sales_invoice(request.exchange_order)
			dearer.items[0].qty = 1
			more = frappe.copy_doc(dearer.items[0])
			more.update({"rate": ITEM_RATE, "sales_order": None, "so_detail": None})
			dearer.append("items", more)
			dearer.insert()
			dearer.submit()
		self.bring_back(qty=2)
		names = exchanges.read_order_invoices(request.exchange_order)
		billed = frappe.get_all(
			"Sales Invoice", {"name": ["in", names]}, ["grand_total", "outstanding_amount"]
		)
		self.assertEqual(sorted(flt(row.grand_total) for row in billed), [ITEM_RATE, 2 * ITEM_RATE])
		self.assertEqual(sum(flt(row.outstanding_amount) for row in billed), ITEM_RATE)

	def test_a_new_item_billed_in_part_is_billed_and_paid_whole(self):
		pay(bill(self.order))
		self.ask_for_another(qty=2)
		request = self.accept()
		bill(frappe.get_doc("Sales Order", request.exchange_order), qty=1)
		self.bring_back(qty=2)
		invoices = [
			frappe.get_doc("Sales Invoice", name)
			for name in exchanges.read_order_invoices(request.exchange_order)
		]
		self.assertEqual([flt(invoice.grand_total) for invoice in invoices], [ITEM_RATE, ITEM_RATE])
		self.assertEqual([flt(invoice.outstanding_amount) for invoice in invoices], [0, 0])
		self.assertEqual(flt(self.notes()[0].outstanding_amount), 0)
		self.assertEqual(self.send(request.exchange_order).docstatus, 1)

	def test_the_rest_of_an_order_is_billed_in_coins(self):
		"""Three at 33.32 make 99.95: 33.30 billed first, and 66.65 to come, not 66.64."""
		currency = self.order.currency
		self.addCleanup(frappe.clear_document_cache, "Currency", currency)
		frappe.db.set_value("Currency", currency, "smallest_currency_fraction_value", 0.05)
		frappe.clear_document_cache("Currency", currency)
		order = frappe.copy_doc(self.order)
		order.disable_rounded_total = 0
		order.items[0].update({"qty": 3, "rate": 33.32, "price_list_rate": 33.32})
		order.insert(ignore_permissions=True)
		order.submit()
		order.db_set("owner", self.shopper)
		pay(bill(order))
		note = super().deliver(order)
		self.ask_for_another(qty=3, order=order)
		request = self.accept(order)
		bill(frappe.get_doc("Sales Order", request.exchange_order), qty=1)
		back = make_delivery_note_return(note.name)
		back.insert(ignore_permissions=True)
		back.submit()
		self.assertTrue(exchanges.is_settled(request.exchange_order))
		self.assertEqual(flt(self.notes(order)[0].outstanding_amount), 0)

	def test_what_is_left_to_bill_is_exact_whatever_the_taxes(self):
		"""100 at 2.6 % and 100 at 8.1 %: half of it by ERPNext's count, 108.10 by the invoices."""
		self.assertEqual(get_part_to_bill(210.7, 50, 102.6), 108.1)
		self.assertEqual(
			get_part_to_bill(300, 50, 250), 150
		)  # one piece of two, billed with 100 of something else
		self.assertEqual(get_part_to_bill(300, 100, 290), 0)

	def test_a_centime_left_by_a_rate_is_owed_by_nobody(self):
		"""Twice 47.30 for two items at 50.05 euros, 94.59 for the credit note of both."""
		foreign = {"currency": "EUR", "party_account_currency": "CHF", "conversion_rate": 0.945}
		self.assertEqual(read_what_it_asks(frappe._dict(foreign, outstanding_amount=0.01)), 0)
		self.assertAlmostEqual(read_what_it_asks(frappe._dict(foreign, outstanding_amount=47.3)), 50.05, 2)
		own = {"currency": "CHF", "party_account_currency": "CHF", "conversion_rate": 1}
		self.assertEqual(read_what_it_asks(frappe._dict(own, outstanding_amount=0.01)), 0.01)

	def test_an_invoice_the_credit_note_will_pay_is_not_asked_of_the_buyer(self):
		"""The goods were counted by someone who may not write credit notes: the accountant does it later."""
		pay(bill(self.order))
		self.ask_for_another()
		request = self.accept()
		order = frappe.get_doc("Sales Order", request.exchange_order)
		invoice = bill(order)
		cancelled = self.cancelled_invoice()
		frappe.set_user(self.admin)
		for credit_note in (None, cancelled):
			request.db_set({"status": RECEIVED, "credit_note": credit_note})
			self.assertEqual(get_order_due(order), 0)
			self.assertEqual(get_order(order.name)["amount_due"], 0)
			self.assertEqual(get_credited([invoice.name]), {invoice.name})

	def cancelled_invoice(self) -> str:
		invoice = bill(make_order())
		invoice.cancel()
		return invoice.name

	def test_an_item_that_cost_nothing_comes_back_as_well(self):
		order = make_order(discount=2 * ITEM_RATE)
		order.db_set("owner", self.shopper)
		bill(order)
		note = super().deliver(order)
		self.ask_for_another(order=order, item_code=order.items[0].item_code)
		request = self.accept(order)
		back = make_delivery_note_return(note.name)
		back.items[0].qty = -1
		back.insert(ignore_permissions=True)
		back.submit()
		request.reload()
		self.assertEqual(request.status, RECEIVED)
		self.assertEqual(self.send(request.exchange_order).docstatus, 1)

	def test_a_dearer_invoice_takes_nothing_of_the_other_exchange(self):
		"""The store added 10 of something else to the first new item: its buyer owes them, the second one is paid whole."""
		order = self.make_order_of_two(50)
		note = super().deliver(order)
		for row in order.items:
			self.ask_for_another(order=order, item_code=row.item_code)
		filters = {"sales_order": order.name}
		names = frappe.get_all("Commera Return Request", filters, pluck="name", order_by="creation asc")
		frappe.set_user("Administrator")
		first, second = [answer_request(name, True) for name in names]
		with acting_as("accountant"):
			dearer = make_sales_invoice(first.exchange_order)
			more = frappe.copy_doc(dearer.items[0])
			more.update({"rate": 10, "sales_order": None, "so_detail": None})
			dearer.append("items", more)
			dearer.insert()
			dearer.submit()
		back = make_delivery_note_return(note.name)
		back.insert(ignore_permissions=True)
		back.submit()
		dearer.reload()
		self.assertEqual(flt(dearer.outstanding_amount), 10)
		other = self.invoice_of_the_new_item(second)
		self.assertEqual((flt(other.grand_total), flt(other.outstanding_amount)), (50, 0))

	def test_no_figure_counts_it_as_a_sale(self):
		pay(bill(self.order))
		self.ask_for_another()
		new_order = self.accept().exchange_order
		customer = self.order.customer
		self.assertFalse(ordered_since(self.order))
		self.assertEqual(bought_since(self.order), set())
		self.assertNotIn(new_order, [row.name for row in read_customer_webshop_orders(customer)])
		self.assertEqual(get_recent_product_sales([self.item_code])["order_count"], 1)
		cart = frappe._dict(email=None, user=self.shopper, creation=self.order.creation)
		self.assertNotEqual(find_recent_order_for_checkout(cart), new_order)


class TestGivingItUp(ExchangeCase):
	def test_the_buyer_takes_it_back_and_the_item_is_for_sale_again(self):
		bill(self.order)
		self.ask_for_another()
		request = self.accept()
		frappe.set_user(self.shopper)
		shop_orders.cancel_return_request(self.order.name, request.name)
		request.reload()
		self.assertEqual(request.status, CANCELLED)
		self.assertEqual(frappe.db.get_value("Sales Order", request.exchange_order, "docstatus"), 2)
		self.assertFalse(frappe.db.exists("Commera Event", {"reference_name": request.exchange_order}))

	def test_the_store_refuses_it_after_all(self):
		bill(self.order)
		self.ask_for_another()
		request = self.accept()
		request = answer_request(request.name, False)
		self.assertEqual(request.status, REFUSED)
		self.assertEqual(frappe.db.get_value("Sales Order", request.exchange_order, "docstatus"), 2)

	def test_not_once_the_new_item_is_on_its_way(self):
		self.set_store(custom_exchange_leaves="At once")
		bill(self.order)
		self.ask_for_another()
		request = self.accept()
		self.send(request.exchange_order)
		frappe.set_user(self.shopper)
		with self.assertRaises(frappe.ValidationError):
			shop_orders.cancel_return_request(self.order.name, request.name)

	def test_the_new_order_is_not_cancelled_alone(self):
		bill(self.order)
		self.ask_for_another()
		order = frappe.get_doc("Sales Order", self.accept().exchange_order)
		frappe.set_user(self.shopper)
		self.assertTrue(get_cancel_block_reason(order))


class TestInTheReturnsWindow(Exchanges, WindowCase):
	"""The ERP's own window, where the store counts what came back."""

	def setUp(self):
		super().setUp()
		self.set_rules()

	def test_it_says_the_new_item_and_gives_no_money_back(self):
		self.pay_online()
		self.ask_for_another()
		frappe.set_user(self.admin)
		request = answer_request(self.read_the_request().name, True)

		preview = self.window.preview_return(delivery_note=self.note.name, lines=self.lines())
		self.assertEqual(flt(preview["give"]), 0)

		done = self.record()

		self.assertEqual((done["money"], done["left_to_give"]), ("Settled", 0))
		self.assertEqual(self.credit_notes(), [done["credit_note"]])
		invoice = self.invoice_of_the_new_item(request)
		self.assertEqual((flt(invoice.grand_total), flt(invoice.outstanding_amount)), (ITEM_RATE, 0))
		self.assertEqual(self.payouts(), [])
		request.reload()
		self.assertEqual((request.status, request.credit_note), (RECEIVED, done["credit_note"]))
		# « See the return » is for whoever may open it in the ERP.
		frappe.set_user("Administrator")
		seller = make_staff_user(COMMERA_ADMIN)
		frappe.get_doc("User", seller).add_roles("Sales User")
		for person, record in ((self.admin, None), (seller, done["record"])):
			frappe.set_user(person)
			[told] = describe_requests(self.order.name)["open"]
			self.assertEqual(told["desk_record"], record)
