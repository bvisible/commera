# //// Neoffice — added file (no upstream equivalent). Where POS Next is installed: the money of a pickup is in the till's day.
"""The merchant opens a till, hands an order over against cash, and closes the till: what he counts is what it expects."""

import json
from unittest import skipUnless
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils.data import flt

from commera.api.admin import fulfilment
from commera.api.orders import create_refund_payment_entry
from commera.orders import till
from commera.tests.test_admin_orders import COMPANY
from commera.tests.test_pickup_orders import MERCHANT, PickupCase

FLOAT = 20
CARD = "ZZ Pickup Card"


@skipUnless("pos_next" in frappe.get_installed_apps(), "the till is POS Next")
class TestAPickupInTheTillsDay(PickupCase):
	def setUp(self):
		super().setUp()
		no_commit = patch.object(frappe.local.db, "commit")
		no_commit.start()
		self.addCleanup(no_commit.stop)
		frappe.get_doc("User", MERCHANT).add_roles("POSNext Cashier")
		self.stock(self.place, 5)
		self.order = self.make_order(2)
		self.note = self.make_ready(self.order)
		self.session = self.open_till()

	def set_no_till(self):
		"""The real one."""

	def ensure_card(self):
		if not frappe.db.exists("Mode of Payment", CARD):
			account = frappe.db.get_value(
				"Account", {"company": COMPANY, "account_type": "Bank", "is_group": 0}, "name"
			)
			frappe.get_doc(
				{
					"doctype": "Mode of Payment",
					"mode_of_payment": CARD,
					"type": "Bank",
					"accounts": [{"company": COMPANY, "default_account": account}],
				}
			).insert(ignore_permissions=True)

	def open_till(self) -> str:
		from pos_next.api import shifts

		self.ensure_card()
		cost_center = frappe.db.get_value("Cost Center", {"company": COMPANY, "is_group": 0}, "name")
		profile = frappe.get_doc(
			{
				"doctype": "POS Profile",
				"name": f"ZZ Pickup Till {frappe.generate_hash(length=6)}",
				"company": COMPANY,
				"currency": self.order.currency,
				"warehouse": self.place,
				"selling_price_list": frappe.db.get_value(
					"Price List", {"selling": 1, "enabled": 1, "currency": self.order.currency}, "name"
				),
				"cost_center": cost_center,
				"write_off_account": frappe.db.get_value(
					"Account", {"company": COMPANY, "is_group": 0, "root_type": "Expense"}, "name"
				),
				"write_off_cost_center": cost_center,
				"write_off_limit": 1,
				"payments": [{"mode_of_payment": "Cash", "default": 1}, {"mode_of_payment": CARD}],
				"applicable_for_users": [{"user": MERCHANT}],
			}
		).insert(ignore_permissions=True)
		with self.set_user(MERCHANT):
			opened = shifts.create_opening_shift(
				profile.name,
				COMPANY,
				json.dumps(
					[
						{"mode_of_payment": "Cash", "opening_amount": FLOAT},
						{"mode_of_payment": CARD, "opening_amount": 0},
					]
				),
			)
		return opened["pos_opening_shift"]["name"]

	def close_till(self) -> dict:
		"""The closing the till builds, everything counted at what it expects: {mode of payment: its line}."""
		from pos_next.api import shifts

		with self.set_user(MERCHANT):
			closing = frappe.parse_json(shifts.get_closing_shift_data(self.session))
			for row in closing["payment_reconciliation"]:
				row["closing_amount"] = row["expected_amount"]
			cash = next(row for row in closing["payment_reconciliation"] if row["mode_of_payment"] == "Cash")
			closing["cash_withdrawal_amount"], closing["cash_remaining_balance"] = 0, cash["closing_amount"]
			name = shifts.submit_closing_shift(json.dumps(closing, default=str))["name"]
		rows = frappe.get_all(
			"POS Closing Shift Detail",
			filters={"parent": name},
			fields=["mode_of_payment", "expected_amount", "closing_amount", "difference"],
		)
		return {row.mode_of_payment: row for row in rows}

	def take(self, method: str = "cash", mode_of_payment: str = "Cash") -> dict:
		with self.set_user(MERCHANT):
			counter = fulfilment.get_counter(self.order.name, self.note)
		sessions = [session["name"] for session in counter["tills"]["sessions"]]
		self.assertEqual(sessions, [self.session])
		return self.hand_over(
			self.order,
			self.note,
			method=method,
			amount=counter["to_collect"],
			expected_due=counter["due"],
			mode_of_payment=mode_of_payment,
			till_session=self.session,
			tills_shown=sessions,
		)

	def test_the_closing_expects_the_cash_of_the_pickup_and_finds_no_difference(self):
		self.take()

		counted = self.close_till()["Cash"]

		self.assertEqual((counted.expected_amount, counted.difference), (FLOAT + 62, 0))
		payment = frappe.db.get_value(
			"Payment Entry",
			{till.SESSION_FIELD: self.session},
			["paid_amount", "mode_of_payment"],
			as_dict=True,
		)
		self.assertEqual((flt(payment.paid_amount), payment.mode_of_payment), (62, "Cash"))

	def test_a_card_is_in_the_tills_day_and_not_in_its_drawer(self):
		self.take("card", CARD)

		counted = self.close_till()

		self.assertEqual((counted["Cash"].expected_amount, counted[CARD].expected_amount), (FLOAT, 62))

	def test_money_given_back_leaves_the_same_drawer(self):
		from commera.tests.test_order_refunds import credit_part_of

		self.take()
		credit_part_of(frappe.get_doc("Sales Order", self.order.name), 31)
		with self.set_user(MERCHANT):
			create_refund_payment_entry(
				self.order.name, 31, till_session=self.session, tills_shown=[self.session]
			)

		self.assertEqual(self.close_till()["Cash"].expected_amount, FLOAT + 31)

	def test_a_till_closed_meanwhile_takes_nothing_and_keeps_the_goods(self):
		self.close_till()

		with self.assertRaises(frappe.ValidationError):
			self.hand_over(
				self.order,
				self.note,
				method="cash",
				amount=62,
				expected_due=62,
				mode_of_payment="Cash",
				till_session=self.session,
				tills_shown=[self.session],
			)

		self.assertEqual(frappe.db.get_value("Delivery Note", self.note, "docstatus"), 0)
		self.assertFalse(frappe.db.exists("Payment Entry", {till.SESSION_FIELD: self.session}))
