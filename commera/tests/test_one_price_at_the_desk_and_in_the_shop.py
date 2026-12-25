# //// Neoffice — added file (no upstream equivalent)
"""The price list the merchant gives to a customer in Commera is the one an order typed at the desk charges: it was kept
in a field that ERPNext does not read, and the same customer had two prices."""

from unittest.mock import patch

import frappe
from erpnext.accounts.party import get_party_details
from frappe.utils import add_days, nowdate

from commera.api.admin import b2b
from commera.commera_b2b import customer_list
from commera.localization.market_prices import MarketPrices
from commera.tests.test_admin_orders import acting_as
from commera.tests.test_buyer_price_list import (
	GROUP_RATE,
	RECORD_RATE,
	RESELLER_RATE,
	SHOP_RATE,
	WHOLESALE_RATE,
	BuyerCase,
)
from commera.tests.test_order_access import make_staff_user

# What the desk charges whoever has no list: its own standard one, which may differ from the shop's public price.
STANDARD_AT_THE_DESK = 1234.0


class DeskCase(BuyerCase):
	def setUp(self):
		super().setUp()
		self.reseller_list = self.priced_list("Reseller", RESELLER_RATE)
		self.desk_list = self.priced_list("Desk", STANDARD_AT_THE_DESK)
		self.company = frappe.get_cached_doc("Commera Settings").company
		# The warehouse of the shop's tests may be another company's, and an order refuses it.
		self.warehouse_of_the_desk = frappe.db.get_value(
			"Warehouse", {"company": self.company, "is_group": 0, "disabled": 0}
		)

	def given_in_commera(self, *args, **kwargs) -> dict:
		frappe.set_user("Administrator")
		saved = b2b.save_customer_b2b(self.customer, *args, **kwargs)
		frappe.clear_document_cache("Customer", self.customer)
		return saved

	def on_the_record(self) -> str | None:
		return frappe.db.get_value("Customer", self.customer, "default_price_list")

	def on_the_card(self) -> dict:
		frappe.set_user("Administrator")
		return b2b.get_customer_b2b(self.customer)

	def ordered_at_the_desk(self) -> float:
		"""What the form of an order does: the customer brings their price list, then the line its price."""
		frappe.set_user("Administrator")
		with acting_as("sales_user"):
			details = get_party_details(
				party=self.customer,
				party_type="Customer",
				company=self.company,
				doctype="Sales Order",
				posting_date=nowdate(),
				price_list=self.desk_list,
			)
			line = {"item_code": self.code, "qty": 1, "warehouse": self.warehouse_of_the_desk}
			order = {"doctype": "Sales Order", "customer": self.customer, "company": self.company}
			order |= {"currency": MarketPrices.of(None).currency, "delivery_date": add_days(nowdate(), 7)}
			order |= {"selling_price_list": details.selling_price_list, "items": [line]}
			return frappe.get_doc(order).insert().items[0].rate

	def ordered_in_the_shop(self) -> float:
		self.pays()
		return self.fills_a_cart().items[0].rate


class TestOnePriceAtTheDeskAndInTheShop(DeskCase):
	def test_the_list_given_in_commera_is_the_price_of_an_order_typed_at_the_desk(self):
		self.given_in_commera("Approved", self.reseller_list)

		self.assertEqual(
			(self.ordered_at_the_desk(), self.ordered_in_the_shop()), (RESELLER_RATE, RESELLER_RATE)
		)

	def test_a_list_changed_in_commera_replaces_the_one_of_the_desk(self):
		self.of_the_buyer(default_price_list=self.record_list)
		self.assertEqual((self.ordered_at_the_desk(), self.pays()), (RECORD_RATE, RECORD_RATE))

		self.assertEqual(self.on_the_card()["price_list"], self.record_list)
		self.given_in_commera("Approved", self.reseller_list)

		self.assertEqual((self.ordered_at_the_desk(), self.pays()), (RESELLER_RATE, RESELLER_RATE))

	def test_a_list_changed_at_the_desk_is_the_price_of_the_shop_and_the_one_the_card_names(self):
		self.given_in_commera("Approved", self.reseller_list)
		self.of_the_buyer(default_price_list=self.record_list)

		self.assertEqual((self.ordered_at_the_desk(), self.pays()), (RECORD_RATE, RECORD_RATE))
		card = self.on_the_card()
		self.assertEqual(card["price_list"], self.record_list)
		self.assertEqual(card["price_list_effective"], {"name": self.record_list, "from": "customer"})

	def test_with_no_list_of_their_own_both_follow_their_group(self):
		self.in_a_group_priced(self.priced_list("Group", GROUP_RATE))
		self.given_in_commera("Approved", self.reseller_list)
		self.given_in_commera(price_list="")

		self.assertIsNone(self.on_the_record())
		self.assertEqual((self.ordered_at_the_desk(), self.pays()), (GROUP_RATE, GROUP_RATE))

	def test_access_taken_back_leaves_the_list_on_neither_side(self):
		for given_at_the_desk in (False, True):
			with self.subTest(given_at_the_desk=given_at_the_desk):
				self.of_the_buyer(default_price_list=self.reseller_list if given_at_the_desk else None)
				self.given_in_commera("Approved", None if given_at_the_desk else self.reseller_list)
				self.assertEqual((self.ordered_at_the_desk(), self.pays()), (RESELLER_RATE, RESELLER_RATE))
				self.given_in_commera("Rejected")

				self.assertEqual((self.ordered_at_the_desk(), self.pays()), (STANDARD_AT_THE_DESK, SHOP_RATE))

	def test_the_merchants_own_account_gives_it(self):
		merchant = make_staff_user("Commera Admin")
		frappe.set_user(merchant)
		b2b.save_customer_b2b(self.customer, "Approved", self.reseller_list)
		frappe.set_user("Administrator")

		self.assertEqual(self.on_the_record(), self.reseller_list)


class TestWhoMayBeGivenAList(DeskCase):
	def test_a_customer_without_access_is_given_none(self):
		"""The page of a colleague, still open when the access was removed, sends a list and no status."""
		for status in ("", "Pending", "Rejected"):
			with self.subTest(status=status):
				self.of_the_buyer(commera_b2b_status=status)
				self.assertRaises(
					frappe.ValidationError, self.given_in_commera, price_list=self.reseller_list
				)
				self.given_in_commera(price_list="")

				self.assertIsNone(self.on_the_record())
				self.assertEqual(self.pays(), SHOP_RATE)

	def test_a_list_no_market_sells_in_is_not_offered_and_approves_nobody(self):
		foreign = self.make_price_list("Foreign")
		currency = "USD" if MarketPrices.of(None).currency != "USD" else "EUR"
		frappe.db.set_value("Price List", foreign, "currency", currency)
		frappe.clear_document_cache("Price List", foreign)
		with patch.object(customer_list, "is_sold_in_a_market", side_effect=lambda name: name != foreign):
			self.assertNotIn(foreign, self.on_the_card()["price_list_options"])
			self.assertIn(self.reseller_list, self.on_the_card()["price_list_options"])

			self.of_the_buyer(default_price_list=foreign, commera_b2b_status="Pending")
			self.assertIn(foreign, self.on_the_card()["price_list_options"])
			frappe.db.set_single_value("Commera Settings", "b2b_default_price_list", None)
			frappe.clear_document_cache("Commera Settings", "Commera Settings")
			self.assertIsNone(self.on_the_card()["price_list_effective"])
			self.assertRaises(frappe.ValidationError, self.given_in_commera, "Approved")


class TestWhatASaveLeavesAlone(DeskCase):
	def test_a_declined_request_takes_nothing_from_a_customer_who_had_a_list(self):
		self.of_the_buyer(default_price_list=self.record_list, commera_b2b_status="Pending")
		self.given_in_commera("Rejected")

		self.assertEqual((self.on_the_record(), self.pays()), (self.record_list, RECORD_RATE))

	def test_an_approval_that_names_no_list_keeps_theirs(self):
		self.of_the_buyer(default_price_list=self.record_list, commera_b2b_status="Pending")
		self.given_in_commera("Approved")

		self.assertEqual((self.on_the_record(), self.pays()), (self.record_list, RECORD_RATE))

	def test_a_list_left_on_upstreams_field_moves_with_the_next_save(self):
		self.of_the_buyer(commera_b2b_status="Approved", commera_b2b_price_list=self.reseller_list)
		self.assertEqual(self.pays(), RESELLER_RATE)
		self.given_in_commera()

		self.assertFalse(frappe.db.get_value("Customer", self.customer, "commera_b2b_price_list"))
		self.assertEqual((self.ordered_at_the_desk(), self.pays()), (RESELLER_RATE, RESELLER_RATE))

	def test_a_list_left_by_a_customer_without_access_is_not_given_back(self):
		self.of_the_buyer(commera_b2b_status="Rejected", commera_b2b_price_list=self.reseller_list)
		self.given_in_commera()

		self.assertIsNone(self.on_the_record())
		self.assertEqual(self.pays(), SHOP_RATE)

	def test_a_list_switched_off_is_passed_over_as_the_desk_does(self):
		self.of_the_buyer(commera_b2b_status="Approved", default_price_list=self.record_list)
		frappe.db.set_value("Price List", self.record_list, "enabled", 0)
		frappe.clear_document_cache("Price List", self.record_list)

		self.assertEqual(self.on_the_card()["price_list"], self.record_list)
		self.assertEqual(self.ordered_at_the_desk(), STANDARD_AT_THE_DESK)
		self.assertEqual(self.pays(in_the_shop=False), WHOLESALE_RATE)
