# //// Neoffice — added file (no upstream equivalent). The amount a shopper chooses for the shop's gift card.
"""The card item sells for the chosen amount: on the cart, at the checkout, and only for amounts the shop offers."""

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils.data import flt

from commera.cart_prices import price_regular_lines
from commera.commera_loyalty.product import get_gift_card_offer
from commera.localization.market_prices import MarketPrices
from commera.tests import test_payment_hooks as hooks
from commera.tests.test_gift_card_sales import CARD_ITEM


class TestChoosingTheAmount(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.clear_cache()
		hooks.TestPaymentHookIdempotency.ensure_price_list()

	def setUp(self):
		self.addCleanup(
			hooks.set_sale_price_list, frappe.db.get_single_value("Commera Settings", "sale_price_list")
		)
		hooks.set_sale_price_list(hooks.PRICE_LIST)
		if not frappe.db.exists("Item", CARD_ITEM):
			item = {"doctype": "Item", "item_code": CARD_ITEM, "item_group": "Products", "stock_uom": "Nos"}
			frappe.get_doc({**item, "is_stock_item": 0}).insert(ignore_permissions=True)
		self.offer(allow_custom_amount=0)

	def offer(self, **values):
		settings = frappe.get_single("Commera Gift Card Settings")
		settings.update({"gift_card_item": CARD_ITEM, "amounts": "50,100", **values})
		settings.save(ignore_permissions=True)

	def cart(self, *amounts):
		cart = frappe.get_doc({"doctype": "Commera Cart", "cart_key": frappe.generate_hash(length=20)})
		cart.add_lines(
			[{"item_code": CARD_ITEM, "qty": 1, "attributes": {"gift_card_amount": a}} for a in amounts]
		)
		return cart.insert(ignore_permissions=True)

	def rates(self, cart):
		return [flt(line["rate"]) for line in cart.get_priced_cart()["lines"]]

	def test_the_offer_names_the_item_and_its_amounts(self):
		offer = get_gift_card_offer()
		self.assertEqual(
			(offer["item_code"], offer["amounts"], offer["allow_custom"]), (CARD_ITEM, [50, 100], False)
		)

	def test_the_card_item_gets_a_price_so_that_the_shop_sells_it(self):
		filters = {"item_code": CARD_ITEM, "price_list": hooks.PRICE_LIST}
		self.assertTrue(frappe.db.exists("Item Price", filters))

	def test_the_chosen_amount_is_the_price_of_the_line(self):
		self.assertEqual(self.rates(self.cart(100)), [100])

	def test_two_amounts_are_two_lines(self):
		cart = self.cart(50, 100)
		self.assertEqual(self.rates(cart), [50, 100])
		self.assertEqual(flt(cart.get_priced_cart()["total"]), 150)

	def test_the_checkout_keeps_both_amounts(self):
		cart = self.cart(50, 100)
		quotation = frappe.new_doc("Quotation")
		quotation.append("items", {"item_code": CARD_ITEM, "qty": 2})
		cart.update_quotation(quotation)
		price_regular_lines(quotation, MarketPrices.current())
		self.assertEqual(
			[(flt(row.qty), flt(row.price_list_rate)) for row in quotation.items], [(1, 50), (1, 100)]
		)

	def test_an_amount_the_shop_does_not_offer_is_refused(self):
		with self.assertRaisesRegex(frappe.ValidationError, "not available"):
			self.cart(75)

	def test_a_free_amount_is_taken_where_the_shop_allows_it(self):
		self.offer(allow_custom_amount=1)
		self.assertEqual(self.rates(self.cart(75)), [75])

	def test_the_card_cannot_go_in_the_cart_without_an_amount(self):
		with self.assertRaisesRegex(frappe.ValidationError, "amount"):
			self.cart(0)
