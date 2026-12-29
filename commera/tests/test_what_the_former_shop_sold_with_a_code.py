# //// Neoffice — added file (no upstream equivalent)
"""A code of the former shop becomes this one's, and ERPNext no longer applies its rule: it took back what the rule had given to a
cart paid before, or to an order billed after. And the code was counted twice, or refused for a single use."""

from contextlib import contextmanager

import frappe
from erpnext.selling.doctype.quotation.quotation import make_sales_order
from erpnext.selling.doctype.sales_order.sales_order import make_sales_invoice
from frappe.utils.data import flt, today

from commera.discounts import records
from commera.tests import test_payment_hooks as hooks
from commera.tests.test_coupon_migration import CouponMigrationCase, make_coupon
from commera.webshop_catalog import coupons

FRAPPE_15 = int(frappe.__version__.split(".")[0]) < 16
# What a code of the ERP's own gave to an article, ERPNext 15 takes back on the invoice, whatever shop sold it: it refuses to bill.
GIVEN_TO_AN_ARTICLE = ("on an article", "an amount on an article")


class TestItsSales(CouponMigrationCase):  # role-check: ok a payment that comes back makes the order
	TAX, DELIVERY = ("On Net Total", {"rate": 8.1}), ("Actual", {"tax_amount": 9})
	# (what it is, its rule, its uses, a charge of the cart, what is paid for goods of 100)
	KINDS = (
		("a percentage", {"apply_discount_on": "Grand Total"}, 100, None, 90),
		("an amount", {"rate_or_discount": "Discount Amount", "discount_amount": 7}, 100, None, 93),
		("a single use", {"apply_discount_on": "Net Total"}, 1, None, 90),
		("on an article", {"apply_on": "Item Code"}, 1, TAX, 97.29),
		(
			"an amount on an article",
			{"apply_on": "Item Code", "rate_or_discount": "Discount Amount", "discount_amount": 7},
			100,
			None,
			86,
		),
		("before the tax", {"apply_discount_on": "Net Total"}, 1, TAX, 97.29),
		(
			"an amount before the tax",
			{"apply_discount_on": "Net Total", "rate_or_discount": "Discount Amount", "discount_amount": 10},
			100,
			TAX,
			97.29,
		),
		("the goods, not their delivery", {"apply_discount_on": "Net Total"}, 100, DELIVERY, 99),
		("the delivery too", {"apply_discount_on": "Grand Total"}, 100, DELIVERY, 98.1),
	)

	charge, is_counted_first = None, False

	def setUp(self):
		super().setUp()
		price_list = frappe.db.get_single_value("Selling Settings", "selling_price_list")
		price = {"item_code": self.item_code, "price_list": price_list}
		frappe.db.delete("Item Price", price)
		frappe.get_doc({"doctype": "Item Price", **price, "price_list_rate": 50}).insert()

	def play(self, order_it, priced_here=False, left_out=()):
		for by_its_page in (True, False):
			for kind, rule, uses, charge, paid in self.KINDS:
				if kind in left_out:
					continue
				with self.subTest(kind=kind, by_its_page=by_its_page), self.taken_back():
					self.charge = charge
					if priced_here and paid == 98.1:
						paid = 99  # a code of this shop takes nothing off the delivery
					rule = {"discount_percentage": 0 if "discount_amount" in rule else 10, **rule}
					if rule.get("apply_on"):
						rule["items"] = [{"item_code": self.item_code}]
					coupon = make_coupon(self.get_code(), rule, maximum_use=uses)
					order = order_it(coupon, by_its_page)
					self.assertEqual((order.docstatus, flt(order.grand_total, 2)), (1, paid))
					self.assertEqual(self.bill(order), paid)
					self.assertEqual(frappe.db.get_value("Coupon Code", coupon.name, "used"), 1)

	def get_code(self) -> str:
		return f"ZZ {frappe.generate_hash(length=8)}".upper()  # that shop took one with a space

	@contextmanager
	def taken_back(self):
		frappe.db.savepoint("zz_sold")
		try:
			yield
		finally:
			frappe.db.rollback(save_point="zz_sold")
			frappe.clear_cache()  # the rules are read from it

	def fill_a_cart(self, coupon):
		cart = frappe.new_doc("Quotation")
		cart.update({"quotation_to": "Customer", "party_name": self.customer, "order_type": "Shopping Cart"})
		cart.update({"company": hooks.COMPANY, "coupon_code": coupon.name})
		cart.append("items", {"item_code": self.item_code, "qty": 2, "rate": 50, "price_list_rate": 50})
		if self.charge:
			how, values = self.charge
			account = {"company": hooks.COMPANY, "is_group": 0, "root_type": "Expense"}
			account = frappe.db.get_value("Account", account)
			cart.append("taxes", {"charge_type": how, "account_head": account, "description": how, **values})
		cart.flags.ignore_permissions = True
		cart.insert()
		cart.save()
		self.make_an_order(cart).insert(set_name=f"PENDING-{cart.name}")  # what its payment is asked on
		return cart

	def make_an_order(self, cart):
		order = frappe.new_doc("Sales Order")
		order.update({"customer": self.customer, "company": cart.company, "order_type": "Shopping Cart"})
		order.update({"delivery_date": today(), "discount_amount": cart.discount_amount})
		for row in cart.items:
			order.append("items", {"item_code": row.item_code, "qty": row.qty, "rate": row.rate})
			order.items[-1].prevdoc_docname = cart.name
		order.flags.ignore_permissions = True
		return order

	def conclude(self, cart, coupon, by_its_page):
		"""A payment that came back (payment_handler.handle_payment_success), or its page for orders (cart.place_order)."""
		cart = frappe.get_doc("Quotation", cart.name)
		cart.flags.ignore_permissions = True
		cart.submit()
		order = make_sales_order(cart.name)
		order.flags.ignore_permissions = True
		order.update({"order_type": "Shopping Cart", "transaction_date": today(), "delivery_date": today()})
		order.payment_schedule = []
		if by_its_page:
			order.coupon_code = coupon.name
		if cart.discount_amount:
			order.apply_discount_on = (
				"Grand Total" if by_its_page else cart.apply_discount_on or "Grand Total"
			)
			order.discount_amount = cart.discount_amount
		if self.is_counted_first:
			order.calculate_taxes_and_totals()
		if by_its_page:
			order.save()
		order.submit()
		frappe.delete_doc("Sales Order", f"PENDING-{cart.name}", force=True, ignore_permissions=True)
		return frappe.get_doc("Sales Order", order.name)

	def bill(self, order) -> float:
		invoice = make_sales_invoice(order.name, ignore_permissions=True)
		invoice.flags.ignore_permissions = True
		invoice.insert()
		invoice.submit()
		return flt(invoice.grand_total, 2)

	def test_paid_before_and_ordered_after(self):
		def order_it(coupon, by_its_page):
			cart = self.fill_a_cart(coupon)
			self.migrate()
			return self.conclude(cart, coupon, by_its_page)

		self.play(order_it)

	def test_paid_before_and_ordered_after_on_a_site_with_other_apps(self):
		"""One of them may count the order before this shop reads it: a percentage of the total is another amount by then."""
		self.is_counted_first = True
		self.test_paid_before_and_ordered_after()

	def test_ordered_before_and_billed_after(self):
		def order_it(coupon, by_its_page):
			order = self.conclude(self.fill_a_cart(coupon), coupon, by_its_page)
			self.migrate()
			return order

		# Its only use is spent, so the code stays the ERP's.
		self.play(order_it, left_out=GIVEN_TO_AN_ARTICLE[:1] if FRAPPE_15 else ())

	def test_a_code_given_back_after_its_cart_was_saved(self):
		"""A takeover that stops at its very end, or a way back. The cart is ordered at once, or saved again first."""
		for is_saved_again in (False, True):

			def order_it(coupon, by_its_page, is_saved_again=is_saved_again):
				cart = self.fill_a_cart(coupon)
				self.migrate()
				cart = frappe.get_doc("Quotation", cart.name)
				cart.flags.ignore_permissions = True
				cart.save()
				self.assertFalse(cart.coupon_code, "it was priced as one of this shop")
				cart.temp_coupon_code = coupon.name  # a field of the webshop
				coupons.undo_codes(self.journal)
				if is_saved_again:
					cart.save()
				return self.conclude(cart, coupon, by_its_page)

			left_out = GIVEN_TO_AN_ARTICLE if FRAPPE_15 and is_saved_again else ()
			with self.subTest(is_saved_again=is_saved_again):
				self.play(order_it, priced_here=not is_saved_again, left_out=left_out)

	def test_a_code_given_back_is_not_put_on_a_cart_that_cannot_have_it(self):
		"""Spent or run out since, it would refuse each save of the cart, then its order. Taken off by its buyer, it would come
		back. A gift card added after it is written in its place."""
		card = make_coupon(self.get_code()).name
		for values, held, total in (
			({"used": 1}, None, 100),
			({"valid_upto": "2020-01-01"}, None, 100),
			({"used": 0}, "", 100),
			({"used": 0}, card, 90),
		):
			with self.subTest(values=values, held=held), self.taken_back():
				coupon = make_coupon(self.get_code(), maximum_use=1)
				cart = self.fill_a_cart(coupon)
				self.migrate()
				cart = frappe.get_doc("Quotation", cart.name)
				cart.flags.ignore_permissions = True
				cart.save()
				coupons.undo_codes(self.journal)
				frappe.db.set_value("Coupon Code", coupon.name, values)
				cart.temp_coupon_code = coupon.name if held is None else held
				cart.save()
				self.assertEqual(cart.coupon_code or None, coupon.name if total == 90 else None)
				self.assertEqual(cart.temp_coupon_code or None, held or None)
				self.assertFalse(cart.custom_discount_codes)
				self.assertEqual(flt(cart.grand_total, 2), total)
				# The page of that shop reads its own field first.
				named = cart.coupon_code if held == card else cart.temp_coupon_code or cart.coupon_code
				order = self.conclude(cart, frappe._dict(name=named), by_its_page=True)
				self.assertEqual((order.docstatus, flt(order.grand_total, 2)), (1, total))

	def test_what_its_order_takes_off_is_not_always_what_the_cart_did(self):
		"""A colleague amends it, or orders it at the desk. And that shop books a gift card as a payment: the order takes off
		nothing for it."""
		rule = {"rate_or_discount": "Discount Amount", "discount_amount": 7, "discount_percentage": 0}
		for amends in (True, False):
			for taken_off in (0, 20):
				with self.subTest(amends=amends, taken_off=taken_off), self.taken_back():
					coupon = make_coupon(self.get_code(), rule, maximum_use=100)
					cart = self.fill_a_cart(coupon)
					self.migrate()
					if amends:
						sold = self.conclude(cart, coupon, by_its_page=True)
						sold.flags.ignore_permissions = True
						sold.cancel()
						order = frappe.copy_doc(sold)
						order.update({"amended_from": sold.name, "docstatus": 0})
					else:
						cart.reload()
						cart.flags.ignore_permissions = True
						cart.submit()
						order = make_sales_order(cart.name)
						order.update({"delivery_date": today(), "coupon_code": coupon.name})
					order.discount_amount = taken_off
					order.flags.ignore_permissions = True
					order.insert()
					self.assertEqual(flt(order.grand_total, 2), 100 - taken_off)

	def test_an_order_given_a_percentage_of_its_own_counts_it_as_asked(self):
		"""By a program, on the cart of a code given to an article. An app may have counted the order before, or not."""
		rule = {"apply_on": "Item Code", "items": [{"item_code": self.item_code}], "discount_percentage": 10}
		self.charge = self.DELIVERY
		for is_counted_first in (True, False):
			with self.subTest(is_counted_first=is_counted_first), self.taken_back():
				coupon = make_coupon(self.get_code(), rule, maximum_use=100)
				cart = self.fill_a_cart(coupon)
				self.migrate()
				cart.reload()
				cart.flags.ignore_permissions = True
				cart.submit()
				order = make_sales_order(cart.name)
				order.update({"delivery_date": today(), "coupon_code": coupon.name})
				order.update({"apply_discount_on": "Net Total", "additional_discount_percentage": 10})
				if is_counted_first:
					order.calculate_taxes_and_totals()
				order.flags.ignore_permissions = True
				order.insert()
				# Goods of 90 less 10 %, and their delivery at 9.
				self.assertEqual(flt(order.grand_total, 2), 90)

	def test_its_code_keeps_its_number_of_uses_when_the_discount_is_saved(self):
		coupon = make_coupon(self.get_code(), maximum_use=1)
		self.migrate()
		records.save({"title": "ZZ Renamed"}, coupon.pricing_rule, ignore_permissions=True)
		self.assertEqual(frappe.db.get_value("Coupon Code", coupon.name, "maximum_use"), 1)
		for limit in (5, 0):
			records.save({"usage_limit": limit}, coupon.pricing_rule, ignore_permissions=True)
			self.assertEqual(frappe.db.get_value("Coupon Code", coupon.name, "maximum_use"), limit)

	def test_an_order_typed_in_the_erp_and_amended_after(self):
		coupon = make_coupon("ZZAMENDED", {"apply_discount_on": "Net Total"}, maximum_use=100)
		order = frappe.new_doc("Sales Order")
		order.update({"customer": self.customer, "company": hooks.COMPANY, "order_type": "Sales"})
		order.update({"delivery_date": today(), "coupon_code": coupon.name})
		order.append("items", {"item_code": self.item_code, "qty": 2, "rate": 50, "price_list_rate": 50})
		order.flags.ignore_permissions = True
		order.insert()
		order.submit()
		self.assertEqual(flt(order.grand_total, 2), 90)
		self.migrate()
		order.reload()
		order.flags.ignore_permissions = True
		order.cancel()

		amended = frappe.copy_doc(order)
		amended.update({"amended_from": order.name, "docstatus": 0})
		amended.flags.ignore_permissions = True
		amended.insert()
		amended.submit()

		self.assertEqual(flt(amended.grand_total, 2), 90)
		self.assertEqual(self.bill(amended), 90)
		self.assertEqual(frappe.db.get_value("Coupon Code", coupon.name, "used"), 1)

	def test_a_code_given_as_the_takeover_ends(self):
		"""That shop still serves for a moment once the codes are ours: its cart is priced as one of this shop."""

		def order_it(coupon, by_its_page):
			self.migrate()
			return self.conclude(self.fill_a_cart(coupon), coupon, by_its_page)

		self.play(order_it, priced_here=True)
