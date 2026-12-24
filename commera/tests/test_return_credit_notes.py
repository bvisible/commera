# Copyright (c) 2026, company@bwhstudios.com and Contributors

from unittest.mock import patch  # //// Neoffice

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils.data import flt

from commera import plugin_events  # //// Neoffice
from commera.api.admin.customers import read_customer_orders  # //// Neoffice
from commera.api.admin.fulfilment import record_payment  # //// Neoffice
from commera.api.admin.orders import get_order  # //// Neoffice
from commera.commera_b2b.offline import is_still_owed  # //// Neoffice
from commera.compat import (  # //// Neoffice — the return
	make_delivery_note,
	make_sales_invoice,
	make_sales_return,
)
from commera.doc_events.delivery_note import save_credit_note
from commera.orders.invoicing import get_order_due  # //// Neoffice
from commera.orders.neo_payments import read_credited_off  # //// Neoffice
from commera.orders.payments import read_paid_orders
from commera.refunds import get_open_credit_notes, settle  # //// Neoffice
from commera.roles import COMMERA_ADMIN  # //// Neoffice
from commera.sdk import STORE_ORDER_TYPE
from commera.shop_themes.orders_view import build_order_detail_view  # //// Neoffice
from commera.tests.test_account_papers import (
	join_portal,  # //// Neoffice
	pay,  # //// Neoffice
)
from commera.tests.test_admin_orders import (
	ITEM_RATE,
	acting_as,  # //// Neoffice
	get_company_account,
	make_shipping_rule,
	make_test_sales_order,
)
from commera.tests.test_discount_codes import CAP_RATE, SHIRT_RATE, DiscountCodeTestCase
from commera.tests.test_order_access import make_staff_user, make_website_user  # //// Neoffice
from commera.tests.test_payment_hooks import FOREIGN_CURRENCY  # //// Neoffice
from commera.tests.test_swiss_payments import ensure_bank_account  # //// Neoffice

try:
	from erpnext.stock.doctype.delivery_note.mapper import make_sales_return as make_delivery_return
except ImportError:
	from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_return as make_delivery_return

try:
	from erpnext.stock.doctype.delivery_note.mapper import make_sales_invoice as bill_parcel
except ImportError:
	from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_invoice as bill_parcel

SHIPPING = 40.0
COD_CHARGE = 25.0
TAX_RATE = 10.0


def make_order(shipping_and_cod=False, tax=False, discount=0.0, order_type=STORE_ORDER_TYPE):
	shipping_rule = make_shipping_rule(SHIPPING).name if shipping_and_cod else None
	sales_order = make_test_sales_order(
		order_type=order_type,
		submit=False,
		shipping_rule=shipping_rule,
		cod_charge=COD_CHARGE if shipping_and_cod else 0,
	)
	if tax:
		sales_order.append(
			"taxes",
			{
				"charge_type": "On Net Total",
				"account_head": get_company_account(),
				"description": "ZZ VAT",
				"rate": TAX_RATE,
			},
		)
	if discount:
		sales_order.apply_discount_on = "Net Total"
		sales_order.discount_amount = discount
	sales_order.save()
	sales_order.submit()
	return sales_order


def invoice(sales_order):
	sales_invoice = make_sales_invoice(sales_order.name)
	sales_invoice.insert()
	sales_invoice.submit()
	return sales_invoice


def ship(sales_order):
	delivery_note = make_delivery_note(sales_order.name)
	delivery_note.insert()
	delivery_note.submit()
	return delivery_note


def return_items(delivery_note, qty):
	return_note = make_delivery_return(delivery_note.name)
	for item in return_note.items:
		item.qty = -qty
	return_note.insert()
	return_note.submit()
	return return_note


def get_credit_notes(sales_invoice):
	names = frappe.get_all(
		"Sales Invoice",
		filters={"return_against": sales_invoice.name, "is_return": 1, "docstatus": 1},
		pluck="name",
		order_by="creation asc",
	)
	return [frappe.get_doc("Sales Invoice", name) for name in names]


class TestReturnCreditNotes(IntegrationTestCase):
	def test_a_return_credits_its_own_parcel_invoice(self):
		order = make_order()
		parcels = []
		for _ in range(2):
			shipment = make_delivery_note(order.name)
			shipment.items[0].qty = 1
			shipment.insert()
			shipment.submit()
			bill = bill_parcel(shipment.name)
			bill.insert()
			bill.submit()
			parcels.append((shipment, bill))
		(_, first_bill), (second, second_bill) = sorted(parcels, key=lambda pair: pair[1].name)
		return_items(second, 1)
		self.assertFalse(get_credit_notes(first_bill))
		[credit] = get_credit_notes(second_bill)
		self.assertEqual(credit.items[0].dn_detail, second.items[0].name)
		self.assertEqual(credit.items[0].qty, -1)

	def test_a_parcel_billed_partly_against_the_order_credits_both_invoices(self):
		for quantities in ([1, 1], [2]):
			with self.subTest(quantities=quantities):
				self.check_mixed_invoices(quantities)

	def check_mixed_invoices(self, quantities):
		order = make_order()
		note = ship(order)
		parcel_bill = bill_parcel(note.name)
		parcel_bill.items[0].qty = 1
		parcel_bill.insert()
		parcel_bill.submit()
		order_bill = invoice(order)
		self.assertEqual(order_bill.items[0].qty, 1)
		self.assertFalse(order_bill.items[0].dn_detail)

		for index, qty in enumerate(quantities):
			return_items(note, qty)
			if index == 0 and qty == 1:
				self.assertEqual(len(get_credit_notes(parcel_bill)), 1)
				self.assertFalse(get_credit_notes(order_bill))
		for bill in (parcel_bill, order_bill):
			[credit] = get_credit_notes(bill)
			self.assertEqual(credit.items[0].qty, -1)
			self.assertEqual(credit.grand_total, -ITEM_RATE)

	def test_each_unit_is_credited_once_across_split_invoices(self):
		order = make_order()
		invoices = []
		for _ in range(2):
			doc = make_sales_invoice(order.name)
			doc.items[0].qty = 1
			doc.insert()
			doc.submit()
			invoices.append(doc)
		note = ship(order)
		for count in (1, 2):
			return_items(note, 1)
			credits = [credit for doc in invoices for credit in get_credit_notes(doc)]
			self.assertEqual(sum(row.qty for credit in credits for row in credit.items), -count)
			self.assertEqual(sum(credit.grand_total for credit in credits), -count * ITEM_RATE)

	def test_a_stale_invoice_mapping_cannot_credit_an_already_credited_unit(self):
		from unittest.mock import patch

		from commera.compat import make_sales_return

		order = make_order()
		bill = invoice(order)
		stale = make_sales_return(bill.name)
		return_items(ship(order), 1)
		request = {order.items[0].name: 2}
		with patch("commera.doc_events.delivery_note.make_sales_return", return_value=stale):
			credit = save_credit_note(bill.name, request)
		self.assertEqual(credit.items[0].qty, -1)
		self.assertEqual(request[order.items[0].name], 1)

	def test_a_return_credits_only_the_returned_qty(self):
		sales_order = make_order()
		sales_invoice = invoice(sales_order)
		return_items(ship(sales_order), 1)

		credit_notes = get_credit_notes(sales_invoice)
		self.assertEqual(len(credit_notes), 1)
		self.assertEqual([flt(item.qty) for item in credit_notes[0].items], [-1])
		self.assertEqual(flt(credit_notes[0].grand_total), -ITEM_RATE)

	def test_shipping_and_the_cod_fee_are_never_credited_but_the_tax_on_the_lines_is(self):
		sales_order = make_order(shipping_and_cod=True, tax=True)
		sales_invoice = invoice(sales_order)
		self.assertEqual(
			flt(sales_invoice.grand_total), 2 * ITEM_RATE * (1 + TAX_RATE / 100) + SHIPPING + COD_CHARGE
		)

		return_items(ship(sales_order), 2)

		credit_note = get_credit_notes(sales_invoice)[0]
		self.assertEqual([tax.charge_type for tax in credit_note.taxes], ["On Net Total"])
		self.assertEqual(flt(credit_note.total_taxes_and_charges), -2 * ITEM_RATE * TAX_RATE / 100)
		self.assertEqual(flt(credit_note.grand_total), -2 * ITEM_RATE * (1 + TAX_RATE / 100))

	def test_an_order_discount_is_credited_in_proportion_to_the_returned_lines(self):
		sales_order = make_order(discount=30)
		sales_invoice = invoice(sales_order)

		return_items(ship(sales_order), 1)

		credit_note = get_credit_notes(sales_invoice)[0]
		self.assertEqual(flt(credit_note.discount_amount), -15)
		self.assertEqual(flt(credit_note.grand_total), -(ITEM_RATE - 15))

	def test_two_partial_returns_credit_the_whole_sale_once(self):
		sales_order = make_order(tax=True)
		sales_invoice = invoice(sales_order)
		delivery_note = ship(sales_order)

		return_items(delivery_note, 1)
		return_items(delivery_note, 1)

		credit_notes = get_credit_notes(sales_invoice)
		self.assertEqual(len(credit_notes), 2)
		self.assertEqual(sum(flt(note.grand_total) for note in credit_notes), -flt(sales_invoice.grand_total))
		# //// Neoffice — nobody had paid: both came off the invoice, which upstream left open beside its credit notes.
		self.assertEqual([flt(note.outstanding_amount) for note in credit_notes], [0, 0])
		self.assertEqual(owed_on(sales_invoice), 0)

	# //// Neoffice — a line billed on two invoices was credited on each of them.
	def test_a_line_billed_on_two_invoices_is_credited_once(self):
		sales_order = make_order()
		invoices = []
		for _unit in range(2):
			sales_invoice = make_sales_invoice(sales_order.name)
			sales_invoice.items[0].qty = 1
			sales_invoice.insert()
			sales_invoice.submit()
			invoices.append(sales_invoice)

		delivery_note = ship(sales_order)
		with acting_as("warehouse"):
			return_items(delivery_note, 1)

		credited = [note for sales_invoice in invoices for note in get_credit_notes(sales_invoice)]
		self.assertEqual([flt(note.items[0].qty) for note in credited], [-1])

	# //// Neoffice — "Issue Credit Note" on the return of a billed parcel wrote ERPNext's credit note, and Commera a
	# second one. A CI without our theme has nobody who submits both a return and an invoice.
	def test_a_return_issuing_its_credit_note_is_credited_once(self):  # role-check: ok see above
		# An order of the desk is credited by ERPNext's box alone: Commera only credits the shop's own.
		cases = ((STORE_ORDER_TYPE, False), (STORE_ORDER_TYPE, True), ("Sales", False))
		for order_type, loose_goods in cases:
			with self.subTest(order_type=order_type, loose_goods=loose_goods):
				sales_order = make_order(order_type=order_type)
				parcel = make_delivery_note(sales_order.name)
				if loose_goods:  # Something added to the parcel that nobody had ordered.
					parcel.append(
						"items", {"item_code": sales_order.items[0].item_code, "qty": 1, "rate": 10}
					)
				parcel.insert()
				parcel.submit()
				bill = bill_parcel(parcel.name)
				bill.insert()
				bill.submit()
				return_note = make_delivery_return(parcel.name)
				return_note.issue_credit_note = 1
				return_note.items[0].qty = -1
				return_note.insert()
				return_note.submit()

				self.assertEqual(self.credited_units(sales_order), -1)
				# //// Neoffice — ERPNext writes the credit note of the loose goods, ours that of the order's
				if order_type == STORE_ORDER_TYPE and not loose_goods:
					# Tied to its invoice: a refund settles the one against the other.
					self.assertEqual(len(get_credit_notes(bill)), 1)

	def credited_units(self, sales_order) -> float:
		lines = frappe.get_all(
			"Sales Invoice Item",
			filters={"so_detail": sales_order.items[0].name, "docstatus": 1, "qty": ["<", 0]},
			pluck="qty",
		)
		return sum(flt(qty) for qty in lines)  # //// Neoffice — Frappe 15 takes no aggregate as a field

	def test_a_return_on_an_order_with_no_invoice_makes_no_credit_note(self):
		sales_order = make_order()

		return_note = return_items(ship(sales_order), 1)

		self.assertEqual(return_note.docstatus, 1)
		self.assertFalse(
			frappe.db.exists("Sales Invoice", {"is_return": 1, "customer": sales_order.customer})
		)

	def test_only_a_store_order_return_makes_a_credit_note(self):
		for order_type, credited in ((STORE_ORDER_TYPE, True), ("Sales", False)):
			with self.subTest(order_type=order_type):
				sales_order = make_order(order_type=order_type)
				sales_invoice = invoice(sales_order)

				return_note = return_items(ship(sales_order), 1)

				self.assertEqual(return_note.docstatus, 1)
				self.assertEqual(bool(get_credit_notes(sales_invoice)), credited)

	def test_an_invoice_with_a_zero_total_still_credits_a_return(self):
		sales_order = make_order(discount=10)
		sales_invoice = invoice(sales_order)
		frappe.db.set_value("Sales Invoice", sales_invoice.name, "total", 0)

		return_items(ship(sales_order), 1)

		self.assertEqual(len(get_credit_notes(sales_invoice)), 1)


# //// Neoffice — an open credit note stayed beside an invoice that still asked for the whole sale.
def owed_on(document) -> float:
	return flt(frappe.db.get_value("Sales Invoice", document.name, "outstanding_amount"), 2)


class TestWhatComesBackIsTakenOffTheInvoice(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.shop_admin = make_staff_user(COMMERA_ADMIN)

	def sell(self, paid=0.0, currency=None, rate=1.0):
		"""Two units billed and shipped; `paid` is in the currency of the customer's account."""
		order = make_order()
		if currency:
			order.db_set({"currency": currency, "conversion_rate": rate})
		bill = make_sales_invoice(order.name)
		bill.update({"currency": currency or bill.currency, "conversion_rate": rate})
		bill.insert()
		bill.submit()
		if paid:
			pay(bill, paid)
		return order, bill, ship(order)

	def bring_back(self, delivery_note, qty=1):
		with acting_as("warehouse"):
			return return_items(delivery_note, qty)

	def test_an_unpaid_invoice_asks_for_what_was_kept(self):
		_order, bill, delivery_note = self.sell()

		self.bring_back(delivery_note)
		[note] = get_credit_notes(bill)
		self.assertEqual((owed_on(bill), owed_on(note)), (ITEM_RATE, 0))

		self.bring_back(delivery_note)
		self.assertEqual([owed_on(note) for note in get_credit_notes(bill)], [0, 0])
		self.assertEqual(owed_on(bill), 0)

	def test_a_partly_paid_invoice_is_settled_and_the_rest_is_owed_to_the_buyer(self):
		_order, bill, delivery_note = self.sell(paid=1.5 * ITEM_RATE)

		self.bring_back(delivery_note)

		[note] = get_credit_notes(bill)
		self.assertEqual((owed_on(bill), owed_on(note)), (0, -0.5 * ITEM_RATE))

	def test_the_credit_note_of_a_paid_invoice_is_owed_whole_to_the_buyer(self):
		_order, bill, delivery_note = self.sell(paid=2 * ITEM_RATE)

		self.bring_back(delivery_note)

		[note] = get_credit_notes(bill)
		self.assertEqual((owed_on(bill), owed_on(note)), (0, -ITEM_RATE))

	def test_a_return_is_cancelled_after_its_credit_note_and_the_invoice_asks_again(self):
		"""Cancelled alone, the invoice stayed lowered for goods that never came back, and nothing said it."""
		for paid, asked in ((0, 2 * ITEM_RATE), (1.5 * ITEM_RATE, 0.5 * ITEM_RATE)):
			with self.subTest(paid=paid):
				order, bill, delivery_note = self.sell(paid=paid)
				goods_back = self.bring_back(delivery_note)
				[note] = get_credit_notes(bill)

				with (
					acting_as("stock_manager"),
					self.assertRaisesRegex(frappe.ValidationError, note.name),
				):
					frappe.get_doc("Delivery Note", goods_back.name).cancel()
				self.assertEqual(owed_on(bill), max(asked - ITEM_RATE, 0))

				with acting_as("head_accountant"):
					frappe.get_doc("Sales Invoice", note.name).cancel()
				with acting_as("stock_manager"):
					frappe.get_doc("Delivery Note", goods_back.name).cancel()
				self.assertEqual((owed_on(bill), read_credited_off([order.name])), (asked, {}))

	def test_a_return_with_no_credit_note_is_cancelled_as_before(self):
		first = return_items(ship(make_order()), 1)
		with acting_as("stock_manager"):
			frappe.get_doc("Delivery Note", first.name).cancel()
		self.assertEqual(frappe.db.get_value("Delivery Note", first.name, "docstatus"), 2)

	def test_an_order_by_transfer_is_not_asked_for_what_came_back(self):
		order, _bill, delivery_note = self.sell(paid=ITEM_RATE)
		self.assertTrue(is_still_owed(order.reload()))
		self.bring_back(delivery_note)
		self.assertFalse(is_still_owed(order.reload()))

	def test_two_currencies_are_never_compared_as_one(self):
		"""The invoice is in one currency, the customer's account in another: the credit note is judged in the account's."""
		# //// Neoffice — ERPNext refuses such an invoice until this is ticked: red on a new site
		frappe.db.set_single_value(
			"Accounts Settings", "allow_multi_currency_invoices_against_single_party_account", 1
		)
		for rate, paid, left in (
			(80, 0, (80, 0)),  # nothing paid: one unit of two is still asked
			(80, 1.75, (0, -60)),  # 20 still asked for a unit of 80
			(0.01, 0, (0.01, 0)),
			(0.01, 1.5, (0, -0.005)),
		):
			with self.subTest(rate=rate, paid=paid):
				unit = ITEM_RATE * rate
				_order, bill, delivery_note = self.sell(paid * unit, FOREIGN_CURRENCY, rate)
				self.assertNotEqual(bill.currency, bill.party_account_currency)

				self.bring_back(delivery_note)

				[note] = get_credit_notes(bill)
				self.assertEqual(
					(owed_on(bill), owed_on(note)), tuple(flt(share * ITEM_RATE, 2) for share in left)
				)

	def test_a_payment_booked_meanwhile_is_never_written_over(self):
		"""Seen under the lock and not by what this request read first: the return starts again."""
		_order, bill, delivery_note = self.sell()
		locked = frappe.get_doc("Sales Invoice", bill.name)
		locked.outstanding_amount = ITEM_RATE
		real_get_doc = frappe.get_doc

		def get_doc(*args, **kwargs):
			return locked if kwargs.get("for_update") else real_get_doc(*args, **kwargs)

		with (
			acting_as("accountant"),
			patch.object(frappe, "get_doc", side_effect=get_doc),
			self.assertRaisesRegex(frappe.ValidationError, "balance changed"),
		):
			save_credit_note(bill.name, {delivery_note.items[0].so_detail: 1})
		self.assertEqual(get_credit_notes(bill), [])

	def test_the_store_is_asked_for_what_the_invoice_still_owes(self):
		ensure_bank_account()
		order, bill, delivery_note = self.sell()
		self.bring_back(delivery_note)

		frappe.set_user(self.shop_admin)
		due = get_order(order.name)["amount_due"]
		self.assertEqual(due, ITEM_RATE)
		with self.assertRaisesRegex(frappe.ValidationError, "cannot exceed"):
			record_payment(order.name, 2 * ITEM_RATE, "Bank transfer")
		record_payment(order.name, due, "Bank transfer", expected_due=due)
		detail = get_order(order.name)
		frappe.set_user("Administrator")

		self.assertEqual(owed_on(bill), 0)
		self.assertEqual((detail["amount_due"], detail["payment_state"]["key"]), (0, "paid"))

	def test_the_customer_pays_the_rest_on_the_invoice_and_no_longer_on_the_order(self):
		"""The order's own button asks for its whole amount, what came back included."""
		order, _bill, delivery_note = self.sell()
		# //// Neoffice — an order of the shop is paid on delivery by default, and has no « Pay »
		order.db_set({"owner": make_website_user(), "custom_ecommerce_payment_mode": "Payrexx"})
		join_portal(order.customer, order.owner)

		def pay_url():
			frappe.set_user(order.owner)
			try:
				return build_order_detail_view(order.name)["documents"]["pay_url"]
			finally:
				frappe.set_user("Administrator")

		with patch("erpnext.templates.pages.order.get_payment_details", return_value=(True, 12)):
			self.assertTrue(pay_url())
			self.bring_back(delivery_note)
			self.assertIsNone(pay_url())

	def test_the_customers_page_says_what_is_still_due(self):
		order, bill, delivery_note = self.sell(paid=0.25 * ITEM_RATE)
		self.bring_back(delivery_note)

		order.reload()
		[row] = read_customer_orders([order], read_paid_orders([order.name], orders={order.name: order}))

		self.assertEqual(owed_on(bill), 0.75 * ITEM_RATE)
		self.assertEqual((row["payment_state"]["key"], row["remaining"]), ("partially_paid", owed_on(bill)))

	def test_a_parcel_refused_at_the_door_is_not_a_paid_order(self):
		fired = self.enterContext(patch.object(plugin_events, "fire_event"))
		cash_on_delivery = {"custom_ecommerce_payment_mode": "COD", "order_type": "Shopping Cart"}
		refused, _bill, refused_parcel = self.sell()
		deposit, _bill, deposit_parcel = self.sell(paid=0.5 * ITEM_RATE)
		kept, bill, kept_parcel = self.sell()
		for order in (refused, deposit, kept):
			order.db_set(cash_on_delivery)
		self.bring_back(refused_parcel, 2)
		self.bring_back(deposit_parcel, 2)
		self.bring_back(kept_parcel, 1)
		pay(bill, ITEM_RATE)
		fired.reset_mock()

		plugin_events.sweep_missed_cod_payments()

		paid = [call.args[2] for call in fired.call_args_list if call.args[0] == "order_paid"]
		self.assertIn(kept.name, paid)
		self.assertNotIn(refused.name, paid)
		self.assertNotIn(deposit.name, paid)

	def test_an_order_paid_before_the_return_still_shows_its_refund_to_make(self):
		order, _bill, delivery_note = self.sell(paid=2 * ITEM_RATE)
		self.bring_back(delivery_note)

		self.assertEqual(read_credited_off([order.name]), {})
		self.assertEqual([flt(note.open) for note in get_open_credit_notes(order.name)], [ITEM_RATE])

	def test_a_note_matched_by_hand_counts_like_one_taken_off(self):
		order, bill, _delivery_note = self.sell()
		note = make_sales_return(bill.name)
		note.items[0].qty = -1
		with acting_as("accountant"):
			note.insert()
			note.submit()
		self.assertEqual(read_credited_off([order.name]), {})

		settle(bill.name, note.name)

		self.assertEqual(owed_on(bill), ITEM_RATE)
		self.assertEqual(read_credited_off([order.name]), {order.name: ITEM_RATE})

	def test_an_invoice_of_two_orders_shares_what_came_back_as_it_shares_its_payments(self):
		first, second = make_order(), make_order()
		second.db_set("customer", first.customer)
		bill = make_sales_invoice(second.name, target_doc=make_sales_invoice(first.name))
		bill.insert()
		bill.submit()
		self.bring_back(ship(first))

		self.assertEqual(owed_on(bill), 3 * ITEM_RATE)
		self.assertEqual(
			read_credited_off([first.name, second.name]),
			{first.name: ITEM_RATE / 2, second.name: ITEM_RATE / 2},
		)
		pay(bill)
		self.assertEqual([get_order_due(order) for order in (first, second)], [0, 0])


class TestCodeDiscountCreditNotes(DiscountCodeTestCase):
	def test_a_code_order_discount_is_credited_in_proportion_to_the_returned_lines(self):
		code = self.create_code(percentage=10)
		sales_order = self.place_order(self.create_quotation({self.shirt: 1, self.cap: 1}, (code,)))
		sales_order.submit()
		sales_invoice = make_sales_invoice(sales_order.name)
		sales_invoice.insert(ignore_permissions=True)
		sales_invoice.submit()
		order_discount = flt((SHIRT_RATE + CAP_RATE) / 10)
		self.assertEqual(flt(sales_invoice.discount_amount), order_discount)

		cap_line = self.get_line(sales_order, self.cap).name
		credit_note = save_credit_note(sales_invoice.name, {cap_line: 1})

		cap_discount = flt(order_discount * CAP_RATE / (SHIRT_RATE + CAP_RATE))
		self.assertEqual(flt(credit_note.discount_amount), -cap_discount)
		self.assertEqual(flt(credit_note.net_total), -(CAP_RATE - cap_discount))

	# //// Neoffice — ERPNext puts the whole code on the note, and refuses it above the goods that come back.
	def test_a_code_worth_more_than_what_comes_back_is_credited_by_its_share(self):
		worth = CAP_RATE + 25
		code = self.create_code(amount=worth)
		sales_order = self.place_order(self.create_quotation({self.shirt: 1, self.cap: 1}, (code,)))
		sales_order.submit()
		sales_invoice = make_sales_invoice(sales_order.name)
		sales_invoice.insert(ignore_permissions=True)
		sales_invoice.submit()

		credit_note = save_credit_note(sales_invoice.name, {self.get_line(sales_order, self.cap).name: 1})

		share = flt(worth * CAP_RATE / (SHIRT_RATE + CAP_RATE), 2)
		self.assertEqual((credit_note.docstatus, flt(credit_note.discount_amount)), (1, -share))
		self.assertEqual(flt(credit_note.net_total), -(CAP_RATE - share))
