# //// Neoffice — added file (no upstream equivalent). What the buyer of a gift card finds once it is paid.
"""The cards of an order with their codes, for who may read them; the sheet to print, by its own address; the e-mail."""

import sys
from types import SimpleNamespace
from unittest.mock import MagicMock, Mock, patch
from urllib.parse import parse_qs, urlsplit

import frappe
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from erpnext.selling.doctype.sales_order.sales_order import make_sales_invoice
from frappe.utils.data import add_days, flt, getdate, today

from commera import neo_storefront_access, refunds
from commera.api.admin import customer_emails
from commera.api.admin.orders import fulfil_order, get_orders
from commera.api.admin.orders import get_order as read_admin_order
from commera.commera_loyalty import account, cards, emails, ledger, sales
from commera.commera_loyalty.cart import TAKEN as CARD_TAKEN
from commera.commera_loyalty.orders import JOURNAL as CARD_JOURNAL
from commera.commera_loyalty.sales import SOLD_INVOICE, SOLD_ROW, VALUE, VOIDED_BY
from commera.emails.notifications import get_order_context, render_customer_email
from commera.orders.access import set_order_access_key
from commera.orders.cancellation import get_cancel_block_reason
from commera.orders.fulfilment_actions import fulfil_order_items, start_packing_package
from commera.orders.print_views import get_order_confirmation_view
from commera.orders.shopper_view import order_detail as orders_view
from commera.orders.shopper_view import order_list
from commera.orders.shopper_view.order_detail import build_order_detail_view
from commera.platform.compat import make_sales_return
from commera.sdk.account import get_order
from commera.shop_themes import neo_orders_view
from commera.storefront import access as storefront_access
from commera.tests import test_payment_hooks as hooks
from commera.tests.stand_ins import stand_in
from commera.tests.test_gift_card_account import render_account_page
from commera.tests.test_gift_card_sales import CARD_ITEM, GiftCardSaleCase
from commera.tests.test_offline_payments import make_staff
from commera.webshop_catalog import supply

SHEET = "pages/account/orders/gift_card.html"
ORDER_PAGE = "pages/account/orders/detail.html"


class TestTheCardsOfAnOrder(GiftCardSaleCase):
	def setUp(self):
		super().setUp()
		self.buyer = f"zz_buyer_{frappe.generate_hash(length=8)}@example.com"
		frappe.set_user("Administrator")

	def order(self, *amounts):
		row = {"item_code": CARD_ITEM, "qty": 1, "delivery_date": add_days(today(), 1)}
		order = frappe.get_doc(
			{
				"doctype": "Sales Order",
				"company": hooks.COMPANY,
				"customer": self.customer,
				"order_type": "Shopping Cart",
				"skip_delivery_note": 1,  # cards alone, as the checkout writes it
				"custom_ecommerce_payment_mode": "",  # not one paid at the door (order_access.py)
				"contact_email": self.buyer,
				"items": [
					{**row, "rate": a, "custom_line_attributes": frappe.as_json({"gift_card_amount": str(a)})}
					for a in amounts
				],
			}
		)
		frappe.set_user(make_staff())
		order.insert()
		order.submit()
		frappe.set_user("Administrator")
		set_order_access_key(order)
		return order

	def pay_order(self, order, *others):
		"""The shop bills its order, others on the same invoice, and records the money."""
		frappe.set_user(make_staff())
		invoice = make_sales_invoice(order.name)
		for other in others:
			make_sales_invoice(other.name, invoice)
		invoice.insert()
		invoice.submit()
		self.pay(invoice)
		frappe.set_user("Administrator")
		return invoice

	def read(self, order, user="Guest", key=True):
		frappe.set_user(user)
		try:
			return get_order(order.name, order.custom_order_access_key if key else None)
		finally:
			frappe.set_user("Administrator")

	def print_page(self, **asked):
		frappe.set_user("Guest")
		try:
			return render_account_page(SHEET, "/account/orders/gift-card", **asked)
		finally:
			frappe.set_user("Administrator")

	def test_the_order_waits_for_its_cards_then_shows_each_one(self):
		order = self.order(50, 100)
		waiting = self.read(order)
		self.assertEqual((waiting["gift_cards"], waiting["gift_cards_due"]), ([], True))
		self.pay_order(order)
		paid = self.read(order)
		codes = frappe.get_all("Coupon Code", {"customer": self.customer}, pluck="coupon_code")
		self.assertEqual({card["code"] for card in paid["gift_cards"]}, set(codes))
		self.assertEqual(len(codes), 2)
		self.assertFalse(paid["gift_cards_due"])
		self.assertIn(self.buyer, paid["gift_cards"][0]["about"])

	def find_tab(self, order) -> list[tuple[str, str]]:
		"""The tabs of the merchant's list the order is in, with the word of its line."""
		asked = [["customer", "=", self.customer]]
		return [
			(tab, row["state"]["label"])
			for tab in ("unpaid", "to_ship", "shipped", "closed")
			for row in get_orders(status=tab, conditions=asked)["orders"]
			if row["name"] == order.name
		]

	def view(self, order):
		frappe.set_user("Guest")
		try:
			return build_order_detail_view(order.name, order.custom_order_access_key)
		finally:
			frappe.set_user("Administrator")

	def test_cards_alone_are_never_prepared_nor_shipped(self):
		order = self.order(50, 100)
		self.assertEqual(self.find_tab(order), [("unpaid", "Awaiting payment")])
		waiting = self.view(order)
		self.assertEqual((waiting["hero_headline"], waiting["stepper"]), ("Order placed", []))

		self.pay_order(order)
		order.reload()
		self.assertEqual(order.status, "Completed")
		self.assertEqual(self.find_tab(order), [("closed", "Completed")])
		shown = read_admin_order(order.name)
		self.assertEqual((shown["state"]["key"], shown["can_fulfil"]), ("delivered", False))
		self.assertEqual((shown["owes_no_delivery"], shown["unfulfilled_lines"]), (True, []))
		self.assertEqual([step["key"] for step in shown["progress"]][-2:], ["to_fulfil", "delivered"])
		self.assertEqual({shown["state"]["label"], shown["progress"][-1]["label"]}, {"Completed"})

		sent = self.view(order)
		self.assertEqual((sent["hero_headline"], sent["stepper"]), ("Sent by email", []))
		self.assertEqual(sent["badge"]["label"], "Completed")
		self.assertFalse([line for line in sent["unfulfilled_items"] if line["source_note"]])
		for ship in (fulfil_order, fulfil_order_items, start_packing_package):
			with self.subTest(ship=ship), self.assertRaisesRegex(frappe.ValidationError, "Nothing to ship"):
				ship(order.name)

	def test_a_cancelled_order_of_cards_leaves_the_unpaid_ones(self):
		order = self.order(50)
		order.update_status("Closed")
		self.assertEqual([tab for tab, _label in self.find_tab(order)], ["closed"])

	def test_the_buyers_list_says_sent_only_once_it_is(self):
		done = {"key": "delivered", "label": "Completed"}
		row = {"items": [{"item_code": CARD_ITEM}], "placed_on": today()}
		for payment, headline in (
			("paid", "Sent by email"),
			("pending", "Order placed"),
			("partially_paid", "Order placed"),
			("refunded", "Completed"),
		):
			with (
				self.subTest(payment=payment),
				patch.object(neo_orders_view, "get_card_items", return_value={CARD_ITEM}),
			):
				self.assertEqual(neo_orders_view.describe_without_delivery(row, done, payment)[1], headline)

	def test_the_page_of_an_order_no_parcel_carries_names_no_delivery(self):
		"""Gift cards, and as well a course or a service: the order says it owes no delivery, whatever it sold."""
		order = self.order(50)
		address = {"line1": "Rue du Lac 1", "city": "Lausanne", "pincode": "1003", "country": "Switzerland"}
		for items, delivered in (({CARD_ITEM}, False), ({"ZZ-ANOTHER-ITEM"}, False), ({CARD_ITEM}, True)):
			order.db_set("skip_delivery_note", int(not delivered))
			with (
				self.subTest(items=items, delivered=delivered),
				patch.object(neo_orders_view, "get_card_items", return_value=items),
			):
				page = self.open_page(order, address)
			self.assertEqual(("Delivery address" in page, ">Shipping<" in page), (delivered, delivered))
			self.assertIn(self.buyer, page)

	def open_page(self, order, address) -> str:
		read = orders_view.shopper_account.get_order
		asked = {"order_id": order.name, "key": order.custom_order_access_key}
		frappe.set_user("Guest")
		try:
			with patch.object(
				orders_view.shopper_account,
				"get_order",
				lambda *args: {**read(*args), "shipping_address": address},
			):
				return render_account_page(ORDER_PAGE, "/account/orders/detail", **asked)
		finally:
			frappe.set_user("Administrator")

	def test_the_buyers_list_draws_the_card(self):
		staff = make_staff()
		order = self.order(50)
		frappe.db.set_value("Sales Order", order.name, "owner", staff)
		frappe.set_user(staff)
		try:
			for items, drawn in ((CARD_ITEM, True), ("ZZ-ANOTHER-ITEM", False)):
				with patch("commera.commera_loyalty.card_page.get_card_item", return_value=items):
					rows = {row["name"]: row for row in order_list.build_order_list_view()["orders"]}
					page = render_account_page("pages/account/orders/index.html", "/account/orders")
				card = rows[order.name]["product_summary"]["card"]
				self.assertEqual((bool(card), "<svg" in (card or "")), (drawn, drawn))
				self.assertEqual('class="gift-card"' in page, drawn)
		finally:
			frappe.set_user("Administrator")

	def test_the_merchant_reads_no_delivery_date_on_a_card(self):
		order = self.order(50)
		engine = SimpleNamespace(
			get_source_for_warehouse=lambda _warehouse: frappe._dict(is_supplier_source=0),
			get_source_label=lambda _warehouse: "Store",
		)
		for items, dated in (({CARD_ITEM}, []), ({"ZZ-ANOTHER-ITEM"}, ["Store"])):
			with (
				patch.object(supply.sources, "get_engine", return_value=engine),
				patch.object(supply, "get_card_items", return_value=items),
			):
				held = supply.read_line_supply(order.name)
			self.assertEqual([line.label for line in held.values()], dated)

	def test_an_order_of_cards_is_undone_while_nobody_used_them(self):
		order = self.order(50, 100)
		self.pay_order(order)
		order.reload()
		used, other = account.get_sold_cards(order.name)
		amount = flt(order.rounded_total or order.grand_total)
		self.assertIsNone(get_cancel_block_reason(order, check_owner=False))
		refunds.require_whole_credit(order.name)
		refunds.require_credit(order.name, amount, full=True)

		frappe.db.set_value("Coupon Code", used, "gift_card_amount", 20)
		self.assertEqual(get_cancel_block_reason(order, check_owner=False), "Gift card already used")
		# Said before the provider is asked: it would give the money back, then the credit note would refuse.
		for ask in (
			lambda: refunds.require_whole_credit(order.name),
			lambda: refunds.require_credit(order.name, amount, full=True),
		):
			with self.assertRaisesRegex(frappe.ValidationError, "has already been used"):
				ask()

		# The old webshop's cards carry its own link: nothing here can take them back.
		frappe.db.set_value("Coupon Code", used, "gift_card_amount", 50)
		for name in (used, other):
			frappe.db.set_value("Coupon Code", name, {SOLD_ROW: None, SOLD_INVOICE: None})
		self.assertEqual(get_cancel_block_reason(order, check_owner=False), "Order already delivered!")

	def test_a_service_of_the_office_is_not_undone_from_the_shop(self):
		order = self.order(50)
		order.items[0].item_code = "ZZ-A-SERVICE"
		for status, refusal in (
			("To Bill", "Order already shipped!"),
			("Completed", "Order already delivered!"),
		):
			order.status = status
			self.assertEqual(get_cancel_block_reason(order, check_owner=False), refusal)

	def credit(self, invoice, order, linked=True):
		"""The shop's credit note for one order's part of the invoice; its lines may be typed by hand."""
		frappe.set_user(make_staff())
		try:
			note = make_sales_return(invoice.name)
			note.set("items", [row for row in note.items if row.sales_order == order.name])
			for row in [] if linked else note.items:
				row.sales_invoice_item = None
			note.insert()
			note.submit()
		finally:
			frappe.set_user("Administrator")

	def taken_back(self, *orders) -> list[bool]:
		cards = [account.get_sold_cards(order.name)[0] for order in orders]
		return [bool(frappe.db.get_value("Coupon Code", card, VOIDED_BY)) for card in cards]

	def test_a_credit_note_takes_the_card_of_its_own_line(self):
		first, second = self.order(50), self.order(50)
		invoice = self.pay_order(first, second)
		self.credit(invoice, second)
		self.assertEqual(self.taken_back(first, second), [False, True])

	def test_a_used_card_is_never_replaced_by_the_one_of_another_order(self):
		first, second = self.order(50), self.order(50)
		invoice = self.pay_order(first, second)
		frappe.db.set_value("Coupon Code", account.get_sold_cards(first.name)[0], "gift_card_amount", 20)
		with self.assertRaisesRegex(frappe.ValidationError, "has already been used"):
			self.credit(invoice, first)
		self.assertEqual(self.taken_back(first, second), [False, False])

	def test_a_card_is_taken_back_after_the_shop_changed_its_card_item(self):
		order = self.order(50)
		invoice = self.pay_order(order)
		with patch("commera.commera_loyalty.sales.get_card_item", return_value="ZZ-ANOTHER-CARD"):
			self.credit(invoice, order)
		self.assertEqual(self.taken_back(order), [True])

	def test_a_line_typed_by_hand_takes_the_card_of_its_order(self):
		first, second = self.order(50), self.order(50)
		invoice = self.pay_order(first, second)
		with patch("commera.commera_loyalty.sales.get_card_item", return_value="ZZ-ANOTHER-CARD"):
			self.credit(invoice, second, linked=False)
		self.assertEqual(self.taken_back(first, second), [False, True])

	def request_money(self, order):
		request = {"doctype": "Gateway Payment Request", "gateway": "ZZ", "status": "Paid", "amount": 50}
		request |= {"ref_doctype": "Sales Order", "ref_docname": order.name, "currency_code": order.currency}
		request |= {"name": frappe.generate_hash(length=12), "order_ref": frappe.generate_hash(length=12)}
		doc = frappe.get_doc(request)
		doc.db_insert()
		return doc

	def ask_the_provider(self, order, answer):
		"""The provider is asked for the whole order; [the card off] while it answers, and as it is committed."""
		card, seen = account.get_sold_cards(order.name)[0], []

		def look(*_args):
			seen.append(bool(frappe.db.get_value("Coupon Code", card, ledger.DISABLED)))

		def create_refund(_request, _amount, **_asked):
			look()
			self.assertLess(frappe.db.get_value("Coupon Code", card, "valid_upto"), getdate(today()))
			with self.assertRaisesRegex(frappe.ValidationError, "no longer covers"):
				ledger.spend(card, 10, "SO-ZZ")
			if isinstance(answer, Exception):
				raise answer
			return Mock(status=answer)

		capture = frappe._dict(reference_no=self.request_money(order).order_ref, mode_of_payment="ZZ")
		capture.paid_from_account_currency = order.currency
		engine = "bwh_payments_core.engine.payment_request.GatewayPaymentRequestMixin.create_refund"
		with (
			patch(engine, create_refund),
			patch.object(frappe.db, "commit", look),
			patch.object(refunds, "watch_unbooked"),  # it would ask for a job at the end of the class
		):
			try:
				refunds.ask_the_provider(order.name, capture, 50, whole=True)
			except frappe.ValidationError:
				self.assertNotIn(answer, ("Processed", "Pending"))
		return seen

	def test_a_card_whose_sale_is_being_given_back_pays_for_nothing(self):
		for answer in ("Processed", "Pending"):  # committed off: whatever undoes what follows leaves it off
			order = self.order(50)
			self.pay_order(order)
			self.assertEqual(self.ask_the_provider(order, answer), [True, True])
			card = ledger.read_card(account.get_sold_cards(order.name)[0])
			self.assertIsNone(ledger.refusal(card))  # on, for the credit note of the same transaction

	def test_a_refused_refund_gives_the_card_back_to_its_buyer(self):
		order = self.order(50)
		self.pay_order(order)
		name = account.get_sold_cards(order.name)[0]
		end = frappe.db.get_value("Coupon Code", name, "valid_upto")
		self.assertEqual(self.ask_the_provider(order, "Failed"), [True, False])
		self.assertIsNone(ledger.refusal(ledger.read_card(name)))
		self.assertEqual(frappe.db.get_value("Coupon Code", name, "valid_upto"), end)
		with (
			patch("frappe.enqueue") as enqueue,
			patch.object(frappe.db, "after_rollback", MagicMock()) as undone,
		):
			self.assertEqual(self.ask_the_provider(order, frappe.ValidationError("no")), [True])
			# Frappe adds its own there: the cached copy of a card goes with the transaction.
			for added in undone.add.call_args_list:
				added.args[0]()
		asked = enqueue.call_args.kwargs
		self.assertFalse(asked.pop("enqueue_after_commit"))
		job = frappe.get_attr(enqueue.call_args.args[0])
		ledger.note(name, "ZZ", "A remark (offered)")
		with patch("commera.refunds.get_unbooked_refunds", return_value=["asked once more"]):
			job(**asked)
		self.assertTrue(ledger.refusal(ledger.read_card(name)))
		job(**asked)
		self.assertIsNone(ledger.refusal(ledger.read_card(name)))

	def test_a_refusal_leaves_the_cards_of_the_other_refund_of_the_invoice_off(self):
		first, second = self.order(50), self.order(50)
		self.pay_order(first, second)
		asked, other = self.request_money(first), self.request_money(second)
		sent = {"doctype": "Gateway Refund", "payment_request": other.name, "status": "Pending", "amount": 50}
		refund = frappe.get_doc({**sent, "name": frappe.generate_hash(length=12)})
		refund.db_insert()
		for order in (first, second):
			sales.hold_cards(order.name)
		off = [ledger.read_card(account.get_sold_cards(order.name)[0]).name for order in (first, second)]
		for status, still_off in (("Pending", [False, True]), ("Failed", [False, False])):
			refund.db_set("status", status)
			refunds.release_refused_cards(first.name, asked.name)
			read = [bool(ledger.refusal(ledger.read_card(card))) for card in off]
			self.assertEqual(read, still_off, status)

	def test_a_card_the_merchant_switched_off_stays_off(self):
		order = self.order(50)
		self.pay_order(order)
		name = account.get_sold_cards(order.name)[0]
		cards.switch_off(ledger.read_card(name))
		sales.hold_cards(order.name)
		sales.release_cards(order.name)
		self.assertTrue(ledger.refusal(ledger.read_card(name)))

	def test_the_old_shops_card_is_judged_line_by_line_before_the_provider(self):
		first, second = self.order(50), self.order(100)
		invoice = self.pay_order(first, second)
		made = [frappe._dict(value=50, taken_by=[]), frappe._dict(value=100, taken_by=[], spent=1)]
		old_shop = SimpleNamespace(
			_card_units_returned=lambda note: [abs(row.rate) for row in note.items],
			_cards_created_by=lambda sale: made if sale.name == invoice.name else [],
			_unspent=lambda card: not card.spent,
			_refuse_a_spent_card=lambda _card, _note: frappe.throw("ZZ used"),
		)
		with (
			stand_in({"webshop.webshop.shopping_cart.gift_card_sale": old_shop}),
			patch("commera.commera_loyalty.sales.has_other_cards", return_value=True),
			patch("commera.listed_addresses.is_webshop_installed", return_value=True),
		):
			refunds.require_whole_credit(first.name)
			with self.assertRaisesRegex(frappe.ValidationError, "ZZ used"):
				refunds.require_whole_credit(second.name)

	def test_cards_paid_in_part_wait_among_the_unpaid(self):  # role-check: ok only reads the merchant's page
		order = self.order(50)
		frappe.set_user(make_staff())
		invoice = make_sales_invoice(order.name)
		invoice.insert()
		invoice.submit()
		entry = get_payment_entry(
			"Sales Invoice", invoice.name, party_amount=20, bank_account=hooks.DEFAULT_CASH_ACCOUNT
		)
		entry.reference_no, entry.reference_date = "ZZ", today()
		entry.insert()
		entry.submit()
		frappe.set_user("Administrator")
		self.assertEqual(account.get_sold_cards(order.name), [])
		self.assertEqual(self.find_tab(order), [("unpaid", "Awaiting payment")])
		steps = {step["key"]: step["state"] for step in read_admin_order(order.name)["progress"]}
		self.assertEqual((steps["to_fulfil"], steps["delivered"]), ("current", "upcoming"))

	def test_an_order_paid_by_the_journal_of_a_card_is_not_unpaid(self):
		if not frappe.get_meta("Sales Order").has_field(CARD_JOURNAL):
			self.skipTest("the till's gift card columns are not on this site")
		order = self.order(50)
		order.db_set("skip_delivery_note", 0)
		journal = frappe.get_doc({"doctype": "Journal Entry", "name": frappe.generate_hash(), "docstatus": 1})
		journal.db_insert()
		for paid, docstatus, tab in (
			(0, 1, "unpaid"),
			(20, 1, "unpaid"),
			(50, 1, "to_ship"),
			(50, 2, "unpaid"),
		):
			order.db_set({CARD_JOURNAL: journal.name if paid else None, CARD_TAKEN: paid})
			journal.db_set("docstatus", docstatus)
			self.assertEqual([key for key, _label in self.find_tab(order)], [tab], (paid, docstatus))

	def test_one_card_taken_back_leaves_the_right_to_undo_the_other(self):
		order = self.order(50, 100)
		self.pay_order(order)
		order.reload()
		note = {"doctype": "Sales Invoice", "name": frappe.generate_hash(), "is_return": 1, "docstatus": 1}
		frappe.get_doc(note).db_insert()
		taken = {VOIDED_BY: note["name"], "gift_card_amount": 0}
		frappe.db.set_value("Coupon Code", account.get_sold_cards(order.name)[0], taken)
		self.assertIsNone(get_cancel_block_reason(order, check_owner=False))
		for card in account.get_sold_cards(order.name):
			frappe.db.set_value("Coupon Code", card, taken)
		self.assertEqual(get_cancel_block_reason(order, check_owner=False), "Order already delivered!")

	def test_an_order_is_undone_after_the_shop_changed_its_card_item(self):
		order = self.order(50)
		self.pay_order(order)
		order.reload()
		with patch("commera.commera_loyalty.sales.get_card_items", return_value={"ZZ-ANOTHER-CARD"}):
			self.assertIsNone(get_cancel_block_reason(order, check_owner=False))

	def test_the_confirmation_of_cards_alone_speaks_of_no_parcel(self):
		order = self.order(50)
		order.shipping_address = "Rue du Lac 1<br>1003 Lausanne"
		for shipped, items in ((False, {CARD_ITEM}), (True, {"ZZ-ANOTHER-ITEM"})):
			with patch("commera.commera_loyalty.sales.get_card_items", return_value=items):
				html = render_customer_email("order_confirmation", get_order_context(order))["html"]
				sheet = get_order_confirmation_view(order)
			said = ("tracking details" in html, "Shipping to" in html, bool(sheet["doc"]["shipping"]))
			self.assertEqual(said, (shipped, shipped, shipped))
			self.assertEqual("comes to you by email" in html, not shipped)
			self.assertEqual("comes to you by email" in sheet["copy"]["intro"], not shipped)
			self.assertIn("Rue du Lac 1", html)

	def test_nobody_reads_the_codes_without_the_right_to_the_order(self):
		order = self.order(50)
		self.pay_order(order)
		with self.assertRaises(frappe.PermissionError):
			self.read(order, key=False)
		with (
			patch("commera.sdk.account.get_order_access", return_value="limited"),
			patch("commera.sdk.account.LIMITED_ACCESS", "limited"),
			patch("commera.sdk.account.validate_document_access"),
		):
			old_link = self.read(order)
		self.assertEqual(old_link["gift_cards"], [])

	def test_the_shops_staff_opens_the_order_without_the_codes(self):
		order = self.order(50)
		self.pay_order(order)
		staff = make_staff()
		frappe.db.set_value("Sales Order", order.name, "owner", "Guest")  # placed in the shop
		self.assertEqual(self.read(order, user=staff, key=False)["gift_cards"], [])
		frappe.db.set_value("Sales Order", order.name, "owner", staff)
		typed = self.read(order, user=staff, key=False)
		self.assertEqual((typed["gift_cards"], typed["loyalty"]), ([], None))

	def test_one_invoice_for_two_orders_gives_each_its_own_card(self):
		first, second = self.order(50), self.order(100)
		self.pay_order(first, second)
		worths = [
			[frappe.db.get_value("Coupon Code", name, VALUE) for name in account.get_sold_cards(order.name)]
			for order in (first, second)
		]
		self.assertEqual(worths, [[50], [100]])

	def test_the_line_of_an_order_says_what_the_card_holds(self):
		order = self.order(100)
		self.pay_order(order)
		card = frappe.db.get_value("Coupon Code", {"customer": self.customer}, VALUE)
		self.assertEqual(self.read(order)["items"][0]["gift_card_worth"], card)

	def test_an_order_without_a_card_says_nothing_about_cards(self):
		with patch.object(account, "get_sold_cards", return_value=[]):
			self.assertEqual(account.get_order_cards("SO-ZZ"), [])
		self.assertFalse(
			account.is_waiting_for_cards({"items": [{}], "is_cancelled": False, "name": "SO-ZZ"})
		)

	def test_the_sheet_opens_by_its_own_address_and_no_other(self):
		order = self.order(50, 100)
		self.pay_order(order)
		cards = self.read(order)["gift_cards"]
		asked = {name: value[0] for name, value in parse_qs(urlsplit(cards[0]["print_url"]).query).items()}
		self.assertNotIn(cards[0]["code"], cards[0]["print_url"])
		self.assertNotIn(order.custom_order_access_key, cards[0]["print_url"], "the order stays closed")
		html = self.print_page(**asked)
		self.assertIn(cards[0]["code"], html)
		self.assertNotIn(cards[1]["code"], html)
		other = parse_qs(urlsplit(cards[1]["print_url"]).query)["card"][0]
		for changed in ({"card": other}, {"signature": ""}, {"card": ""}, {"card": "0"}):
			with self.subTest(changed=changed):
				page = self.print_page(**{**asked, **changed})
				self.assertNotIn('class="sheet"', page)
				self.assertFalse([card["code"] for card in cards if card["code"] in page])

	def test_a_shop_for_signed_in_customers_opens_the_sheet_and_nothing_else_of_an_order(self):
		with (
			patch.object(neo_storefront_access, "get_standing_closure", return_value="login"),
			patch.object(storefront_access, "is_storefront_hidden", return_value=True),
			patch.object(neo_storefront_access, "get_request_path", return_value=None),
		):
			for path, closed in (
				("account/orders/gift-card", False),
				("en/account/orders/gift-card", False),
				("account/orders/detail", True),
			):
				with self.subTest(path=path):
					self.assertEqual(storefront_access.PrivateStorefrontPage(path).can_render(), closed)

	def test_a_card_taken_back_leaves_the_order_and_the_others_keep_their_address(self):
		order = self.order(50, 100)
		self.pay_order(order)
		first, second = self.read(order)["gift_cards"]
		name = frappe.db.get_value("Coupon Code", {"coupon_code": first["code"]})
		with patch.object(account, "is_taken_back", side_effect=lambda card: card == name):
			left = account.get_order_cards(order.name)
			asked = parse_qs(urlsplit(first["print_url"]).query)
			self.assertIsNone(account.get_card_to_print(asked["card"][0], asked["signature"][0]))
		self.assertEqual([card["print_url"] for card in left], [second["print_url"]])

	def test_the_buyer_gets_one_email_for_each_card(self):
		order = self.order(50, 100)
		invoice = self.pay_order(order)
		with patch("frappe.sendmail") as sendmail:
			emails.send_card_codes(invoice.name, account.get_sold_cards(order.name))
		self.assertEqual(sendmail.call_count, 2)
		sent = sendmail.call_args_list[0].kwargs
		self.assertEqual(sent["recipients"], [self.buyer])
		self.assertEqual([part["filename"] for part in sent["inline_images"]], [emails.PICTURE])
		self.assertTrue(sent["inline_images"][0]["filecontent"].startswith(b"\x89PNG"))
		link = sent["args"]["print_url"]
		self.assertTrue(link.startswith("http"))
		self.assertNotIn(order.custom_order_access_key, link, "he sends this e-mail on")

	def test_the_email_goes_without_its_picture_when_it_cannot_be_drawn(self):
		order = self.order(50)
		invoice = self.pay_order(order)
		with (
			patch("commera.commera_loyalty.card_image.get_card_png", side_effect=OSError("no font")),
			patch("frappe.log_error") as log_error,
			patch("frappe.sendmail") as sendmail,
		):
			emails.send_card_codes(invoice.name, account.get_sold_cards(order.name))
		self.assertEqual(sendmail.call_count, 1)
		self.assertFalse(sendmail.call_args.kwargs["inline_images"])
		self.assertTrue(log_error.called)

	def test_the_merchant_reads_both_emails_before_a_card_is_sold(self):
		for email in customer_emails.GIFT_CARD_EMAILS:
			html = render_customer_email(
				email, {**customer_emails.SAMPLE_EMAIL_ARGS[email](), "language": "en"}
			)
			with self.subTest(email=email):
				self.assertIn("50.00" if email == emails.CARD_EMAIL else "20.00", html["html"])
				self.assertNotIn("embed=", html["html"])
				self.assertNotIn("{", html["subject"])

	def test_the_card_that_paid_says_what_is_left_on_it(self):
		from commera.commera_loyalty.cart import CARD, TAKEN
		from commera.tests.test_gift_cards import make_card

		order = self.order(50)
		card = make_card(70, valid_upto=add_days(today(), 30))
		self.assertIsNone(account.get_left_on_card(order.name))
		order.db_set({CARD: card.name, TAKEN: 30})
		left = account.get_left_on_card(order.name)
		self.assertIn("70.00", left["left"])
		self.assertTrue(left["until"])
		frappe.db.set_value("Coupon Code", card.name, "gift_card_amount", 0)
		left = account.get_left_on_card(order.name)
		self.assertEqual((left["left"], left["until"]), (None, None))

	def test_a_card_sold_without_vat_says_what_it_paid_of_the_order(self):
		from commera.commera_loyalty.cart import ADDED, CARD, TAKEN
		from commera.tests.test_gift_cards import make_card

		order, card = self.order(50), make_card(70)
		order.db_set({CARD: card.name, TAKEN: 30, ADDED: 0})
		paid = account.get_left_on_card(order.name)["paid"]
		self.assertEqual(
			(paid["amount"], paid["rest"]), (30, flt(order.rounded_total or order.grand_total) - 30)
		)
		self.assertIn(card.code[-4:], paid["label"])
		self.assertNotIn(card.code, paid["label"])
		self.assertFalse(self.read(order)["deductions"])
		# A card that is a discount is in the price already: it is a line above the total, never a payment.
		order.db_set(ADDED, 30)
		self.assertIsNone(account.get_left_on_card(order.name)["paid"])
		(row,) = self.read(order)["deductions"]
		self.assertEqual((row["kind"], flt(row["amount"])), ("gift_card", 30))
