# //// Neoffice — added file (no upstream equivalent). The discount of an order billed or shipped in several documents.

from itertools import product

import frappe
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from erpnext.stock.doctype.delivery_note.delivery_note import make_sales_return as return_package
from frappe.utils.data import flt, today

from commera.compat import make_delivery_note, make_sales_invoice, make_sales_return
from commera.discounts import document_shares
from commera.doc_events.delivery_note import save_credit_note
from commera.doc_events.neo_delivery_note import count_the_goods_alone
from commera.orders.picking import build_delivery_note_for_picks
from commera.tests import application_order
from commera.tests import test_discount_codes as codes
from commera.tests.test_discount_codes import as_role
from commera.tests.test_discount_codes import make_sales_invoice_from_delivery_note as bill_package


class PackagesCase(codes.DiscountCodeTestCase):
	def setUp(self):
		super().setUp()
		held = frappe.db.get_single_value("Stock Settings", "allow_negative_stock")
		self.addCleanup(frappe.db.set_single_value, "Stock Settings", "allow_negative_stock", held)
		frappe.db.set_single_value("Stock Settings", "allow_negative_stock", 1)  # nothing here is in stock
		frappe.db.set_value("Item", self.shirt, "valuation_rate", 1)


# Who writes each document: without the theme, ERPNext lets no sales role make an invoice or a delivery note.
WRITERS = {"Sales Invoice": "accountant", "Delivery Note": "warehouse"}


class TestAnOrderInParts(PackagesCase):
	def test_what_staff_give_on_top_of_a_code_is_billed_with_the_goods(self):
		"""The second invoice took off the codes' part whole, and the merchant's own discount with it."""
		for by_hand, shares in (
			(None, [3.75, 3.75, 7.5]),  # as the order is copied
			(12.5, [5, 3.75, 6.25]),  # half of what staff gave, typed on the first invoice
		):
			with self.subTest(first_discount=by_hand):
				sales_order = self.order_with_a_gesture(4)

				invoices = self.bill_as_the_accountant(sales_order, (1, 1, 2), by_hand)

				self.assertEqual([invoice.custom_code_order_discount for invoice in invoices], [2.5, 2.5, 5])
				self.assertEqual([invoice.discount_amount for invoice in invoices], shares)
				self.assertEqual(
					flt(sum(invoice.net_total for invoice in invoices), 2), sales_order.net_total
				)

	def test_goods_credited_then_billed_again_have_their_discount(self):
		"""A credit note gives its part of the discount back, the next invoice takes it again."""
		for credited in (4, 1):
			with self.subTest(credited=credited):
				sales_order = self.order_with_a_gesture(4)
				[first] = self.bill_as_the_accountant(sales_order, (4,))
				with as_role("accountant"):
					credit_note = make_sales_return(first.name)
					credit_note.update_billed_amount_in_sales_order = 1  # the order can be billed again
					credit_note.items[0].qty = -credited
					credit_note.insert()
					credit_note.submit()

				[again] = self.bill_as_the_accountant(sales_order, (credited,))

				self.assertEqual(
					flt(first.net_total + credit_note.net_total + again.net_total, 2), sales_order.net_total
				)

	def test_an_amended_invoice_keeps_its_discount(self):
		"""The copy of a cancelled invoice holds that invoice's share, not the order's discount."""
		sales_order = self.order_with_a_gesture(4)
		_first, second = self.bill_as_the_accountant(sales_order, (1, 3))
		with as_role("head_accountant"):
			frappe.get_doc("Sales Invoice", second.name).cancel()
		with as_role("accountant"):
			amended = frappe.copy_doc(frappe.get_doc("Sales Invoice", second.name))
			amended.update({"amended_from": second.name, "docstatus": 0})
			amended.insert()

		self.assertEqual(
			(amended.discount_amount, amended.net_total), (second.discount_amount, second.net_total)
		)

	def test_a_new_invoice_takes_its_share_of_the_discount_once(self):
		"""The theme counts the fees of a document before our own hook, on the total this leaves."""
		sales_order = self.order_with_a_gesture(4)
		invoice = make_sales_invoice(sales_order.name)
		invoice.items[0].qty = 1

		for _time in range(2):
			document_shares.share_copied_discount(invoice)
			self.assertEqual((invoice.custom_code_order_discount, invoice.discount_amount), (2.5, 3.75))

		with as_role("accountant"):
			invoice.insert()
		self.assertEqual((invoice.custom_code_order_discount, invoice.discount_amount), (2.5, 3.75))

	def test_a_draft_changed_after_it_was_saved_takes_the_discount_of_its_goods(self):
		"""What staff gave was shared once: a draft of 1 raised to 4 kept a quarter of it, and the buyer paid the rest."""
		makers = {"Sales Invoice": make_sales_invoice, "Delivery Note": make_delivery_note}
		for app, doctype in product(application_order.EITHER, makers):
			for already, quantities, discounts in (
				(0, (1, 2, 4), (3.75, 7.5, 15)),
				(1, (1, 3), (3.75, 11.25)),
				(0, (4, 1), (15, 3.75)),
			):
				case = {"first": app, "doctype": doctype, "already": already, "quantities": quantities}
				with self.subTest(**case), application_order.runs_first(app):
					sales_order = self.order_with_a_gesture(4)
					with as_role(WRITERS[doctype]):
						if already:
							self.save_with(makers[doctype](sales_order.name), already).submit()
						draft = makers[doctype](sales_order.name)
						for qty, discount in zip(quantities, discounts, strict=True):
							self.save_with(draft, qty)
							self.assertEqual(draft.discount_amount, discount)
							self.assertEqual(draft.net_total, draft.total - discount)
							draft = frappe.get_doc(doctype, draft.name)

	def test_a_draft_takes_its_part_after_another_document_of_its_order(self):
		"""The other one was submitted since: the part of the draft was taken for an amount somebody typed."""
		makers = {"Sales Invoice": make_sales_invoice, "Delivery Note": make_delivery_note}
		for app, doctype in product(application_order.EITHER, makers):
			with self.subTest(first=app, doctype=doctype), application_order.runs_first(app):
				sales_order = self.order_with_a_gesture(4)
				with as_role(WRITERS[doctype]):
					draft = self.save_with(makers[doctype](sales_order.name), 4)
					others = [self.save_with(makers[doctype](sales_order.name), 1) for _time in range(2)]
					for other, left in zip(others, (3, 2), strict=True):
						other.submit()
						self.save_with(draft, left)
						self.assertEqual(draft.discount_amount, 3.75 * left)

	def test_a_discount_typed_on_a_draft_stays_when_its_goods_change(self):
		sales_order = self.order_with_a_gesture(4)
		with as_role("accountant"):
			draft = self.save_with(make_sales_invoice(sales_order.name), 1)
			draft.discount_amount = 10  # 2.50 of the code, 7.50 by hand
			draft.save()
			self.save_with(draft, 2)
		self.assertEqual((draft.custom_code_order_discount, draft.discount_amount), (5, 12.5))

	def save_with(self, draft, qty):
		draft.items[0].qty = qty
		draft.items[0].allow_zero_valuation_rate = 1
		return draft.save()

	def test_the_packages_of_an_order_share_its_discount(self):
		"""The packages screen gives each package its part of what staff gave (orders/picking.py)."""
		sales_order = self.order_with_a_gesture(4)
		packages = []
		for ratio in (0.5, 1):  # half of the order, then all that is left
			with as_role("warehouse"):
				package = build_delivery_note_for_picks(sales_order, {sales_order.items[0].name: 2}, ratio)
				package.insert()
				package.submit()
			packages.append(package)

		self.assertEqual([package.discount_amount for package in packages], [7.5, 7.5])

	def test_the_payment_fee_of_an_invoice_is_a_part_of_what_it_is_worth(self):
		"""Counted on a total that had lost the discount twice, or not yet."""
		for app in application_order.EITHER:
			sales_order = self.order_with_a_gesture(4)
			self.charge_fees(sales_order.company)
			for qty in (1, 3):
				with self.subTest(first=app, qty=qty), application_order.runs_first(app):
					with as_role("accountant"):
						invoice = make_sales_invoice(sales_order.name)
						invoice.items[0].qty = qty
						invoice.update({"neo_payment_fee_percent": 3, "apply_payment_fee": 1})
						invoice.insert()
						invoice.submit()
					self.assert_fee(invoice)

	def test_the_payment_fee_counts_a_code_typed_at_the_desk(self):
		"""The code comes off after the fee was counted: the first save charged it on the full price."""
		for app in application_order.EITHER:
			order = self.type_an_order(self.create_code(amount=10))
			with self.subTest(first=app), application_order.runs_first(app), as_role("sales_manager"):
				order.insert()
				self.assertEqual(order.discount_amount, 10)
				self.assert_fee(order)
				due = sum(flt(row.payment_amount) for row in order.payment_schedule)
				self.assertEqual(flt(due, 2), flt(order.rounded_total or order.grand_total, 2))

				order.custom_discount_codes = None
				order.save()
				self.assertEqual(flt(order.discount_amount), 0)
				self.assert_fee(order)

	def test_the_payment_fee_leaves_the_discounts_of_a_line_alone(self):
		"""Counting it put ERPNext's own rule back in the place of the code, on a document without VAT."""
		rule = {
			"doctype": "Pricing Rule",
			"title": f"ZZ {frappe.generate_hash(length=6)}",
			"apply_on": "Item Code",
			"items": [{"item_code": self.shirt}],
			"selling": 1,
			"rate_or_discount": "Discount Percentage",
			"discount_percentage": 10,
			"currency": self.currency,
			"company": frappe.db.get_single_value("Commera Settings", "company"),
		}
		frappe.get_doc(rule).insert(ignore_permissions=True)
		code = self.create_code(amount=10, item_codes=(self.shirt,))
		for app in application_order.EITHER:
			with self.subTest(first=app), application_order.runs_first(app), as_role("sales_manager"):
				plain, charged = self.type_an_order(code, percent=0), self.type_an_order(code)
				for order in (plain, charged):
					order.insert()
					order.save()
				self.assertLess(plain.net_total, plain.items[0].price_list_rate * 4 * 0.9)
				self.assertEqual(charged.net_total, plain.net_total)
				self.assert_fee(charged)

	def test_an_invoice_paid_in_advance_keeps_its_payment_fee(self):
		"""Without its fee it was worth less than what was paid: ERPNext refused that, and the fee was gone."""
		for app in application_order.EITHER:
			with self.subTest(first=app), application_order.runs_first(app):
				order = self.order_with_a_fee()
				with as_role("accountant"):
					payment = get_payment_entry("Sales Order", order.name)
					payment.update({"reference_no": "ZZ", "reference_date": today()})
					payment.insert()
					payment.submit()
					invoice = make_sales_invoice(order.name)
					invoice.set_advances()
					invoice.insert()
					invoice.save()
					invoice.submit()
				self.assert_fee(invoice)
				self.assertEqual(invoice.grand_total, order.grand_total)
				self.assertEqual((len(invoice.advances), flt(invoice.outstanding_amount)), (1, 0))

	def test_a_delivery_note_keeps_the_payment_fee_of_its_order(self):
		for app in application_order.EITHER:
			with self.subTest(first=app), application_order.runs_first(app):
				order = self.order_with_a_fee()
				with as_role("warehouse"):
					note = make_delivery_note(order.name)
					note.insert()
					note.submit()
				self.assert_fee(note)
				self.assertEqual(note.grand_total, order.grand_total)

	def type_an_order(self, code, percent=3):
		"""At the desk, with a code and the fee of a payment method. Not saved."""
		company = frappe.db.get_single_value("Commera Settings", "company")
		self.charge_fees(company)
		order = frappe.new_doc("Sales Order")
		order.update({"company": company, "selling_price_list": self.price_list, "delivery_date": today()})
		order.update({"customer": self.customer.name, "custom_discount_codes": code})
		order.update({"neo_payment_fee_percent": percent, "apply_payment_fee": 1})
		order.append("items", {"item_code": self.shirt, "qty": 4, "warehouse": self.warehouse})
		return order

	def order_with_a_fee(self):
		order = self.type_an_order(self.create_code(amount=10))
		with as_role("sales_manager"):
			order.insert()
			order.submit()
		self.assert_fee(order)
		return order

	def charge_fees(self, company):
		if not frappe.get_meta("Sales Invoice").has_field("neo_payment_fee_percent"):
			self.skipTest("neoffice_theme counts the payment fees")
		income = {"company": company, "root_type": "Income", "is_group": 0}
		account = frappe.db.get_value("Account", income, "name")
		frappe.db.set_value("Company", company, "default_payment_fee_account", account)
		frappe.clear_cache(doctype="Company")

	def assert_fee(self, doc):
		fee = sum(flt(row.tax_amount) for row in doc.taxes if row.get("is_payment_fee"))
		self.assertAlmostEqual(fee, doc.net_total * 0.03, delta=0.02)

	def order_with_a_gesture(self, qty: int):
		"""10 off by a code, 5 more by staff."""
		sales_order = self.place_order(
			self.create_quotation({self.shirt: qty}, (self.create_code(amount=10),))
		)
		sales_order.discount_amount = 15
		sales_order.save()
		sales_order.submit()
		return sales_order

	def bill_as_the_accountant(self, sales_order, quantities, first_discount=None) -> list:
		invoices = []
		for qty in quantities:
			with as_role("accountant"):
				invoice = make_sales_invoice(sales_order.name)
				invoice.items[0].qty = qty
				if first_discount and not invoices:
					invoice.discount_amount = first_discount
				invoice.insert()
				invoice.submit()
			invoices.append(invoice)
		return invoices


class TestSeveralOnOneInvoice(PackagesCase):
	def setUp(self):
		super().setUp()
		self.leggings = self.create_item(2999)
		self.shorts = self.create_item(3399)

	def test_an_invoice_of_two_orders_is_worth_what_they_were_paid(self):
		"""ERPNext keeps the discount of each order on its lines, tax excluded. The codes wiped it."""
		with_code, plain = self.place_two()
		for orders in ((with_code, plain), (plain, with_code)):
			with self.subTest(made_first=orders[0].name):
				invoice = self.bill_together(*orders)
				with as_role("accountant"):
					invoice.save()
				self.assertAlmostEqual(
					invoice.grand_total, with_code.grand_total + plain.grand_total, delta=0.02
				)
				self.assertAlmostEqual(invoice.custom_code_order_discount, 200 / 1.18, delta=0.02)

		with as_role("accountant"):
			invoice.submit()
			credit_note = make_sales_return(invoice.name)
			credit_note.insert()
			credit_note.submit()
		self.assertEqual(credit_note.grand_total, -invoice.grand_total)

	def test_a_discount_typed_on_two_orders_is_the_one_they_have(self):
		"""The code came back with its VAT on a total without it: 330.50 for 300 typed."""
		orders = self.place_two()
		for last in orders:
			for is_saved in (True, False):
				with self.subTest(last=last.name, is_saved=is_saved):
					first = next(order for order in orders if order is not last)
					invoice = self.bill_together(first, last, insert=is_saved)
					with as_role("accountant"):
						invoice.discount_amount = 300
						for item in invoice.items:
							item.mapped_additional_discount_amount = 0  # as the form does
						for _time in range(2):
							invoice.save()
							self.assertEqual(invoice.discount_amount, 300)
					self.assertAlmostEqual(invoice.custom_code_order_discount, 200 / 1.18, delta=0.02)

	def test_goods_of_the_order_without_a_discount_come_back_at_their_price(self):
		"""The code of the other order was spread on them: 95 was credited for goods paid 100."""
		with_code, plain = self.place_two()
		invoice = self.bill_together(with_code, plain)
		with as_role("accountant"):
			invoice.submit()
		for by_the_shop in (False, True):
			with self.subTest(by_the_shop=by_the_shop), as_role("accountant"):
				credit_note = make_sales_return(invoice.name)
				credit_note.items = [row for row in credit_note.items if row.sales_order == plain.name]
				if by_the_shop:
					count_the_goods_alone(credit_note, invoice)
				credit_note.insert()
				self.assertEqual(credit_note.grand_total, -plain.grand_total)
				self.assertEqual(flt(credit_note.custom_code_order_discount), 0)
		credit_note = save_credit_note(invoice.name, {plain.items[0].name: 1})
		self.assertEqual(credit_note.grand_total, -plain.grand_total)

	def test_the_shop_credits_the_goods_without_a_discount_at_their_price(self):
		"""It had put a share of the total on them already, which was taken for a typed one: 2903.26 for goods paid 2999."""
		for by_hand, typed in product((0, 300), (None, -50)):
			with self.subTest(by_hand=by_hand, typed=typed):
				code = () if by_hand else (self.create_code(amount=200),)
				first = self.place_with_vat({self.leggings: 1, self.shorts: 1}, *code, discount=by_hand)
				plain = self.place_with_vat({self.leggings: 1})
				invoice = self.bill_together(first, plain)
				with as_role("accountant"):
					invoice.submit()
					if typed:
						back = make_sales_return(invoice.name)
						back.items = [row for row in back.items if row.so_detail == first.items[0].name]
						back.items[0].mapped_additional_discount_amount = 0  # as the form does
						back.discount_amount = typed
						back.insert()
						back.submit()
						self.assertEqual(back.discount_amount, typed)
				credit_note = save_credit_note(invoice.name, {plain.items[0].name: 1})
				self.assertEqual(credit_note.grand_total, -plain.grand_total)

	def test_goods_of_the_order_with_the_code_come_back_at_what_they_were_paid(self):
		"""ERPNext gives each line back with its own part of the code: shared once more, it was another amount."""
		for by_the_shop in (False, True):
			with self.subTest(by_the_shop=by_the_shop):
				with_code, plain = self.place_two()
				invoice, back = self.bill_together(with_code, plain), []
				with as_role("accountant"):
					invoice.submit()
				for line in with_code.items:
					if by_the_shop:
						back.append(save_credit_note(invoice.name, {line.name: 1}))
						continue
					with as_role("accountant"):
						credit_note = make_sales_return(invoice.name)
						credit_note.items = [row for row in credit_note.items if row.so_detail == line.name]
						credit_note.insert()
						credit_note.submit()
					back.append(credit_note)
				paid = [with_code.grand_total * line.rate / with_code.total for line in with_code.items]
				for credit_note, amount in zip(back, paid, strict=True):
					self.assertAlmostEqual(credit_note.grand_total, -amount, delta=0.02)

	def test_a_discount_typed_on_their_return_is_the_one_it_has(self):
		"""The form takes the discounts off the lines when somebody types another: 300 typed gave 0, 9397 back for 9197."""
		with_code, plain = self.place_two()
		documents = {"Sales Invoice": self.bill_together(with_code, plain)}
		with as_role("accountant"):
			documents["Sales Invoice"].submit()
		with as_role("warehouse"):
			note = make_delivery_note(plain.name, target_doc=make_delivery_note(with_code.name))
			documents["Delivery Note"] = self.ship(note)
		one = with_code.items[0].name
		returns = {"Sales Invoice": make_sales_return, "Delivery Note": return_package}
		for app, (doctype, document) in product(application_order.EITHER, documents.items()):
			for typed, lines, worth in (
				({"discount_amount": -300}, None, 9043),
				({"discount_amount": -300}, [one], 2645),
				({"discount_amount": -50}, [plain.items[0].name], 2940),
				({"apply_discount_on": "Grand Total"}, None, 9197),
			):
				with self.subTest(first=app, doctype=doctype, typed=typed, lines=lines and len(lines)):
					with application_order.runs_first(app), as_role(WRITERS[doctype]):
						back = returns[doctype](document.name)
						back.items = [row for row in back.items if not lines or row.so_detail in lines]
						for item in back.items:
							item.mapped_additional_discount_amount = 0
							item.allow_zero_valuation_rate = 1
						back.update(typed)
						for _time in range(2):
							back.save()
							self.assertAlmostEqual(back.grand_total, -worth, delta=0.02)
					if "discount_amount" in typed:
						self.assertEqual(back.discount_amount, typed["discount_amount"])

	def test_an_amended_return_keeps_the_discount_typed_on_it(self):
		invoice = self.bill_together(*self.place_two())
		with as_role("head_accountant"):
			invoice.submit()
			back = make_sales_return(invoice.name)
			back.insert()
			back.discount_amount = -300
			for item in back.items:
				item.mapped_additional_discount_amount = 0  # as the form does
			back.save()
			self.assertAlmostEqual(back.grand_total, -9043, delta=0.02)
			back.submit()
			back.cancel()
			amended = frappe.copy_doc(frappe.get_doc("Sales Invoice", back.name))
			amended.update({"amended_from": back.name, "docstatus": 0})
			amended.insert()
		self.assertAlmostEqual(amended.grand_total, -9043, delta=0.02)

	def test_a_return_left_with_the_goods_without_a_discount_holds_no_code(self):
		"""The lines of the order with the code are taken out of a draft that was saved."""
		with_code, plain = self.place_two()
		invoice = self.bill_together(with_code, plain)
		with as_role("accountant"):
			invoice.submit()
			back = make_sales_return(invoice.name)
			back.insert()
			back.items = [row for row in back.items if row.sales_order == plain.name]
			back.save()
		self.assertEqual((flt(back.discount_amount), flt(back.custom_code_order_discount)), (0, 0))
		self.assertEqual(back.grand_total, -plain.grand_total)

	def test_goods_billed_again_have_their_part_of_the_code_and_not_of_the_other_discount(self):
		"""The part of the code in a credit note was counted on the goods of both orders."""
		with_code = self.place_with_vat({self.leggings: 2}, self.create_code(amount=200))
		plain = self.place_with_vat({self.shorts: 1}, discount=300)
		invoice = self.bill_together(with_code, plain)
		with as_role("accountant"):
			invoice.submit()
			credit_note = make_sales_return(invoice.name)
			credit_note.update_billed_amount_in_sales_order = 1
			self.get_line(credit_note, self.leggings).qty = -1
			credit_note.insert()
			credit_note.submit()
			again = make_sales_invoice(with_code.name)
			again.insert()
		self.assertAlmostEqual(again.grand_total, with_code.grand_total / 2, delta=0.02)

	def test_the_rest_of_an_order_billed_with_another_one_has_its_part_of_the_code(self):
		# the last order added writes its codes over ours
		on_goods = self.create_code(amount=50, item_codes=(self.shorts,))
		codes_of_the_other = ((), (on_goods,))
		for typed in codes_of_the_other:
			with self.subTest(typed=typed):
				sales_order = self.place_with_vat({self.leggings: 4}, self.create_code(amount=200))
				other = self.place_with_vat({self.shorts: 1}, *typed)
				with as_role("accountant"):
					first = make_sales_invoice(sales_order.name)
					first.items[0].qty = 1
					first.calculate_taxes_and_totals()
					first = make_sales_invoice(other.name, target_doc=first)
					first.insert()
					first.submit()
					rest = make_sales_invoice(sales_order.name)
					rest.insert()
					rest.submit()
				whole = sales_order.grand_total + other.grand_total
				self.assertAlmostEqual(first.grand_total + rest.grand_total, whole, delta=0.02)

	def test_an_invoice_of_two_packages_is_worth_their_order(self):
		sales_order, notes = self.ship_in_two()
		with as_role("accountant"):
			invoice = bill_package(notes[1].name, target_doc=bill_package(notes[0].name))
			invoice.insert()
			invoice.save()
			invoice.submit()
		self.assertAlmostEqual(invoice.grand_total, sales_order.grand_total, delta=0.02)

	def test_a_discount_typed_on_two_packages_is_the_one_they_have(self):
		"""Typed before the first save: the codes of the first package were added to it."""
		_order, notes = self.ship_in_two()
		with as_role("accountant"):
			invoice = bill_package(notes[1].name, target_doc=bill_package(notes[0].name))
			invoice.discount_amount = 300
			for item in invoice.items:
				item.mapped_additional_discount_amount = 0  # as the form does
			for _time in range(2):
				invoice.save()
				self.assertEqual(invoice.discount_amount, 300)

	def test_an_invoice_takes_of_the_code_what_its_package_took(self):
		"""The package of two orders has the whole code. Billed last, the other one had taken a part of it again."""
		sales_order = self.place_with_vat({self.leggings: 4}, self.create_code(amount=200))
		plain = self.place_with_vat({self.shorts: 1})
		with as_role("warehouse"):
			both = make_delivery_note(sales_order.name)
			both.items[0].qty = 1
			both.calculate_taxes_and_totals()
			both = make_delivery_note(plain.name, target_doc=both)
			self.ship(both)
			rest = self.ship(make_delivery_note(sales_order.name))
		billed = 0
		for note in (rest, both):
			with as_role("accountant"):
				invoice = bill_package(note.name)
				if note is rest:  # a line of no order: nothing to do with the packages
					invoice.append("items", {"item_code": self.shorts, "qty": 1, "rate": 5000})
				invoice.insert()
				invoice.submit()
			billed += invoice.grand_total - sum(
				item.amount for item in invoice.items if not item.delivery_note
			)
		self.assertAlmostEqual(billed, sales_order.grand_total + plain.grand_total, delta=0.02)

	def test_goods_of_one_package_billed_again_have_their_part_of_the_code(self):
		"""The invoice held another package too: the whole of its code was counted against this one, 90 for 95."""
		sales_order = self.place_with_vat({self.leggings: 4}, self.create_code(amount=200))
		notes = []
		for qty in (1, 3):
			with as_role("warehouse"):
				note = make_delivery_note(sales_order.name)
				note.items[0].qty = qty
				notes.append(self.ship(note))
		with as_role("accountant"):
			invoice = bill_package(notes[1].name, target_doc=bill_package(notes[0].name))
			invoice.insert()
			invoice.submit()
			credit_note = make_sales_return(invoice.name)
			credit_note.items = [row for row in credit_note.items if row.delivery_note == notes[1].name]
			credit_note.items[0].qty = -2
			credit_note.update_billed_amount_in_delivery_note = 1
			credit_note.insert()
			credit_note.submit()
			again = bill_package(notes[1].name)
			again.items[0].qty = 1
			again.insert()
		self.assertAlmostEqual(again.grand_total, sales_order.grand_total / 4, delta=0.02)

	def ship_in_two(self) -> tuple:
		sales_order = self.place_with_vat({self.leggings: 1, self.shorts: 1}, self.create_code(amount=200))
		notes = []
		for item_code in (self.leggings, self.shorts):
			with as_role("warehouse"):
				note = make_delivery_note(sales_order.name)
				note.items = [self.get_line(note, item_code)]
				notes.append(self.ship(note))
		return sales_order, notes

	def ship(self, note):
		for item in note.items:
			item.allow_zero_valuation_rate = 1
		note.insert()
		note.submit()
		return note

	def place_two(self) -> tuple:
		with_code = self.place_with_vat({self.leggings: 1, self.shorts: 1}, self.create_code(amount=200))
		return with_code, self.place_with_vat({self.leggings: 1})

	def bill_together(self, first, last, insert=True):
		with as_role("accountant"):
			invoice = make_sales_invoice(last.name, target_doc=make_sales_invoice(first.name))
			if insert:
				invoice.insert()
		return invoice

	def place_with_vat(self, lines: dict, *typed, discount=0):
		vat = codes.TestTaxInclusiveDiscounts.get_inclusive_tax(self)
		sales_order = self.place_order(self.create_quotation(lines, typed, taxes=[vat]))
		if discount:
			sales_order.discount_amount = discount
			sales_order.save()
		sales_order.submit()
		return sales_order
