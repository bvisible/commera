# //// Neoffice — added file (no upstream equivalent). Gift cards in Commera (commera_loyalty).
"""A gift card pays once, for what it really took off the order, from the balance the database holds.

Both card families are read: the shop's (`coupon_type` "Gift Card") and the till's (`pos_next_gift_card`).
"""

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils.data import add_days, flt, today

from commera.checkout.payments import get_checkout_payment_methods  # //// Neoffice — moved by upstream
from commera.commera_loyalty import cart, ledger
from commera.tests import test_payment_hooks as hooks
from commera.tests.test_offline_payments import make_staff

CARD_CUSTOMER = "ZZ Card Holder"


def make_card(amount, customer=None, **values) -> "frappe._dict":
	code = frappe.generate_hash(length=10).upper()
	rule = frappe.get_doc(
		{
			"doctype": "Pricing Rule",
			"title": f"ZZ Gift Card {code}",
			"apply_on": "Transaction",
			"price_or_product_discount": "Price",
			"rate_or_discount": "Discount Amount",
			"discount_amount": amount,
			"selling": 1,
			"coupon_code_based": 1,
		}
	).insert(ignore_permissions=True)
	card = frappe.get_doc(
		{
			"doctype": "Coupon Code",
			"coupon_name": f"ZZ Gift Card {code}",
			"coupon_type": "Gift Card",
			"customer": customer or ensure_card_customer(),
			"coupon_code": code,
			"pricing_rule": rule.name,
			"maximum_use": 9999,
			"gift_card_amount": amount,
			**values,
		}
	).insert(ignore_permissions=True)
	return frappe._dict(name=card.name, code=card.coupon_code)


def ensure_card_customer() -> str:
	if not frappe.db.exists("Customer", CARD_CUSTOMER):
		frappe.get_doc(
			{"doctype": "Customer", "customer_name": CARD_CUSTOMER, "customer_type": "Individual"}
		).insert(ignore_permissions=True)
	return CARD_CUSTOMER


def balance_of(card) -> float:
	return flt(frappe.db.get_value("Coupon Code", card.name, "gift_card_amount"), 2)


class TestGiftCardLedger(IntegrationTestCase):
	def test_a_card_is_found_by_its_code_and_a_promotion_is_not_a_card(self):
		card = make_card(50)
		self.assertEqual(ledger.get_card(card.code).name, card.name)
		frappe.db.set_value("Coupon Code", card.name, "coupon_type", "Promotional")
		self.assertIsNone(ledger.get_card(card.code))

	def test_a_till_card_is_a_card(self):
		if not frappe.get_meta("Coupon Code").has_field("pos_next_gift_card"):
			self.skipTest("POS Next is not installed")
		card = make_card(20, coupon_type="Promotional", pos_next_gift_card=1)
		self.assertEqual(ledger.get_card(card.code).name, card.name)

	def test_a_card_out_of_date_or_empty_is_refused_with_its_reason(self):
		expired = make_card(50, valid_from=add_days(today(), -30), valid_upto=add_days(today(), -1))
		empty = make_card(50)
		frappe.db.set_value("Coupon Code", empty.name, "gift_card_amount", 0)
		for card, words in ((expired, "expired"), (empty, "balance")):
			with self.assertRaisesRegex(frappe.ValidationError, words):
				ledger.check_usable(ledger.get_card(card.code))

	def test_an_order_takes_its_amount_once(self):
		card = make_card(100)
		self.assertEqual(ledger.spend(card.name, 33.33, "ZZ-ORDER-1"), 33.33)
		self.assertIsNone(ledger.spend(card.name, 33.33, "ZZ-ORDER-1"))
		self.assertEqual(balance_of(card), 66.67)

	def test_a_card_spent_in_full_is_marked_used(self):
		card = make_card(10)
		ledger.spend(card.name, 10, "ZZ-ORDER-2")
		self.assertEqual(frappe.db.get_value("Coupon Code", card.name, "used"), 1)

	def test_a_card_that_no_longer_covers_refuses_the_order(self):
		card = make_card(10)
		with self.assertRaisesRegex(frappe.ValidationError, "no longer covers"):
			ledger.spend(card.name, 11, "ZZ-ORDER-3")
		self.assertEqual(balance_of(card), 10)

	def test_money_already_taken_spends_what_the_card_has(self):
		card = make_card(10)
		self.assertEqual(ledger.spend(card.name, 11, "ZZ-ORDER-4", strict=False), 10)
		self.assertEqual(balance_of(card), 0)

	def test_a_cancelled_order_gives_the_card_back(self):
		card = make_card(40)
		ledger.spend(card.name, 40, "ZZ-ORDER-5")
		ledger.give_back(card.name, "ZZ-ORDER-5", 40)
		self.assertEqual(balance_of(card), 40)
		self.assertEqual(frappe.db.get_value("Coupon Code", card.name, "used"), 0)
		ledger.give_back(card.name, "ZZ-ORDER-5", 40)
		self.assertEqual(balance_of(card), 40)


class GiftCardCartCase(IntegrationTestCase):
	"""A cart of a shopper with a 100.- product."""

	create_item = hooks.TestPaymentHookIdempotency.create_item
	create_customer = hooks.TestPaymentHookIdempotency.create_customer
	create_contact = hooks.TestPaymentHookIdempotency.create_contact
	create_cart_quotation = hooks.TestPaymentHookIdempotency.create_cart_quotation

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.clear_cache()
		hooks.TestPaymentHookIdempotency.ensure_price_list()
		hooks.TestPaymentHookIdempotency.ensure_fiscal_year()

	def setUp(self):
		self.addCleanup(frappe.set_user, frappe.session.user)
		self.addCleanup(
			hooks.set_sale_price_list, frappe.db.get_single_value("Commera Settings", "sale_price_list")
		)
		hooks.set_sale_price_list(hooks.PRICE_LIST)
		self.item_code = self.create_item()
		self.customer = self.create_customer()
		self.contact_email = self.create_contact(self.customer)
		self.quotation = self.create_cart_quotation()

	def with_card(self, card):
		frappe.set_user(make_staff())  # setUp restores the user
		quotation = frappe.get_doc("Quotation", self.quotation.name)
		quotation.custom_gift_card = card.name
		quotation.save()
		return quotation


class TestGiftCardOnTheCart(GiftCardCartCase):
	def test_a_card_takes_its_balance_off_the_total(self):
		total = flt(self.quotation.grand_total)
		quotation = self.with_card(make_card(30))
		self.assertEqual(flt(quotation.grand_total, 2), flt(total - 30, 2))
		self.assertEqual(flt(quotation.custom_gift_card_amount, 2), 30)

	def test_a_card_bigger_than_the_cart_takes_the_cart_only(self):
		total = flt(self.quotation.grand_total)
		quotation = self.with_card(make_card(total + 500))
		self.assertEqual(flt(quotation.grand_total, 2), 0)
		self.assertEqual(flt(quotation.custom_gift_card_amount, 2), total)

	def test_a_cart_in_another_currency_takes_nothing_and_says_why(self):
		card = make_card(30)
		company_currency = frappe.get_cached_value("Company", hooks.COMPANY, "default_currency")
		other = "USD" if company_currency != "USD" else "EUR"
		self.quotation = self.create_cart_quotation(currency=other, conversion_rate=0.9)
		quotation = self.with_card(card)
		self.assertEqual(flt(quotation.custom_gift_card_discount), 0)
		self.assertEqual(flt(quotation.custom_gift_card_amount), 0)
		state = cart.get_card_states(quotation, quotation)[0]
		reason = f"A gift card pays in {company_currency} only."
		self.assertEqual((state["applied"], state["reason"]), (False, reason))

	def test_saving_again_takes_the_card_once(self):
		total = flt(self.quotation.grand_total)
		quotation = self.with_card(make_card(30))
		quotation.save()
		self.assertEqual(flt(quotation.grand_total, 2), flt(total - 30, 2))

	def test_a_card_removed_leaves_the_cart_at_its_price(self):
		total = flt(self.quotation.grand_total)
		quotation = self.with_card(make_card(30))
		quotation.custom_gift_card = None
		quotation.save()
		self.assertEqual(flt(quotation.grand_total, 2), total)
		self.assertEqual(flt(quotation.custom_gift_card_amount), 0)

	def test_a_card_that_ran_out_leaves_the_cart_at_its_price(self):
		total = flt(self.quotation.grand_total)
		card = make_card(30)
		quotation = self.with_card(card)
		frappe.db.set_value("Coupon Code", card.name, "gift_card_amount", 0)
		quotation.save()
		self.assertEqual(flt(quotation.grand_total, 2), total)
		self.assertFalse(quotation.custom_gift_card)


class TestGiftCardCode(GiftCardCartCase):
	"""The code field of the cart takes a gift card."""

	def shopping_cart(self):
		return frappe.get_doc(
			{
				"doctype": "Commera Cart",
				"cart_key": frappe.generate_hash(length=20),
				"lines": [{"item_code": self.item_code, "qty": 1, "selected": 1}],
			}
		)

	def test_a_card_code_pays_the_cart_and_is_listed_with_the_codes(self):
		cart = self.shopping_cart()
		total = cart.get_priced_cart()["total"]
		card = make_card(30)
		cart.add_discount_code(card.code)
		priced = cart.get_priced_cart()
		self.assertEqual(flt(priced["total"], 2), flt(total - 30, 2))
		shown = [state for state in priced["discount_codes"] if state["applied"]]
		self.assertEqual([state["code"] for state in shown], [ledger.masked(card.code)])
		row = next(row for row in priced["discounts"] if row.get("kind") == "gift_card")
		self.assertEqual((row["amount"], row["left"]), (30, 0))
		self.assertEqual(row["label"], f"Gift Card {ledger.masked(card.code)}")
		self.assertEqual(shown[0]["kind"], "gift_card")
		self.assertIn("<svg", shown[0]["drawing"])
		self.assertNotIn(card.code, frappe.as_json(priced), "the cart never holds the whole code")

	def test_a_card_is_removed_by_the_code_shown(self):
		cart = self.shopping_cart()
		card = make_card(30)
		cart.add_discount_code(card.code)
		cart.remove_discount_code(ledger.masked(card.code))
		self.assertIsNone(cart.custom_gift_card)

	def test_an_empty_card_is_refused_at_the_code_field(self):
		card = make_card(30)
		frappe.db.set_value("Coupon Code", card.name, "gift_card_amount", 0)
		with self.assertRaisesRegex(frappe.ValidationError, "balance"):
			self.shopping_cart().add_discount_code(card.code)

	def test_a_card_covering_the_cart_is_the_only_way_to_pay(self):
		quotation = self.with_card(make_card(5000))
		self.assertEqual(get_checkout_payment_methods(quotation), ["Gift Card"])
		self.assertTrue(frappe.db.exists("Mode of Payment", "Gift Card"))
