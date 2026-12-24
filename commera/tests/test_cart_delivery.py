# //// Neoffice — added file (no upstream equivalent)

# The delivery line of the cart: what is still missing for a free one, and the lowest price until then.

from unittest.mock import patch

import frappe
from frappe.tests import UnitTestCase

from commera.sdk.lines import get_cart_options
from commera.shipping import cart_delivery, free_delivery
from commera.shop_themes.doctype.shop_theme.shop_theme import build_theme_context, render_theme_context
from commera.tests.test_free_delivery_promise import FreeOptionCase, net_total_rule
from commera.webshop_catalog import product_page

FREE_AT_100 = {"free_delivery_above": 100, "free_delivery_shortfall": 13}
REACHED = {"free_delivery_above": 100, "free_delivery_shortfall": 0}
NEVER = {"free_delivery_above": None, "free_delivery_shortfall": 0}


class TestTheNameOfALine(UnitTestCase):
	def test_an_article_with_no_size_says_nothing_under_its_title(self):
		plain = frappe._dict(title="Mug", attribute_value="Standard", size="One Size")
		self.assertEqual(get_cart_options(plain), "")

		self.assertEqual(get_cart_options(frappe._dict(plain, attribute_value="Red 7")), "Red 7")
		self.assertEqual(get_cart_options(frappe._dict(plain, size="ZZ 1")), "ZZ 1")


class TestTheLowestPrice(UnitTestCase):
	def read(self, free, prices) -> float | None:
		with (
			patch.object(cart_delivery, "has_nothing_to_ship", return_value=False),
			patch.object(cart_delivery, "get_prices", return_value=prices),
		):
			return cart_delivery.describe_cart_delivery(frappe._dict(), free)["delivery_from"]

	def test_the_cheapest_option_is_the_one_said(self):
		self.assertEqual(self.read(NEVER, [9, 7, 15]), 7)

	def test_a_free_delivery_costs_nothing_whatever_the_other_options_ask(self):
		self.assertEqual(self.read(REACHED, [9, 7]), 0)

	def test_a_pickup_at_no_cost_does_not_hide_what_a_delivery_costs_below_the_sum(self):
		self.assertEqual(self.read(FREE_AT_100, [0, 9]), 9)
		self.assertEqual(self.read(FREE_AT_100, [0]), 0)

	def test_a_pickup_at_no_cost_is_not_announced_as_a_free_delivery(self):
		"""No rule says it is a pickup: beside a paid option, only the checkout tells which one the buyer takes."""
		self.assertIsNone(self.read(NEVER, [0, 9]))
		self.assertEqual(self.read(NEVER, [0, 0]), 0)

	def test_a_price_only_the_checkout_can_tell_is_not_guessed(self):
		self.assertEqual(self.read(FREE_AT_100, None), None)
		self.assertEqual(self.read(NEVER, []), None)

	def test_a_cart_of_gift_cards_has_no_delivery_line(self):
		with patch.object(cart_delivery, "has_nothing_to_ship", return_value=True):
			self.assertEqual(cart_delivery.describe_cart_delivery(frappe._dict(), FREE_AT_100), NEVER)


class TestThePricesOfferedToACart(UnitTestCase):
	def read(self, services=(), rules=(), store_rule=None, open_profiles=()):
		cart = frappe._dict(company="ZZ")
		with (
			patch.object(cart_delivery, "get_open_rate_profiles", return_value=list(open_profiles)),
			patch.object(cart_delivery, "get_enabled_services", return_value=[]),
			patch.object(cart_delivery, "keep_offered", return_value=list(services)),
			patch.object(cart_delivery, "get_offered_rules", return_value=list(rules)),
			patch.object(
				cart_delivery,
				"get_shipping_rule",
				side_effect=lambda _name, country: None if country == "Elsewhere" else store_rule,
			),
			patch.object(cart_delivery, "get_store_shipping_rule", return_value=None),
			patch.object(cart_delivery, "is_offline_provider", side_effect=lambda name: name == "Own"),
			patch.object(cart_delivery, "price_rule", side_effect=lambda rule, doc: rule.price),
			patch.object(cart_delivery, "get_cart_context", return_value={"base_net_total": 87}),
		):
			return cart_delivery.get_prices(cart)

	def test_a_rule_that_does_not_cover_the_cart_gives_no_price(self):
		rules = [frappe._dict(price=9), frappe._dict(price=None), frappe._dict(price=0)]

		self.assertEqual(self.read(rules=rules), [9, 0])

	def test_an_option_of_the_shops_own_costs_its_charge(self):
		own = {"name": "Own", "provider": "Own", "backup_charge": 12}

		self.assertEqual(self.read([own, {"name": "Unpriced"}]), [12])

	def test_an_option_with_a_rule_of_its_own_is_priced_by_that_rule_alone(self):
		ruled = {"name": "Ruled", "provider": "Carrier", "custom_shipping_rule": "ZZ", "backup_charge": 1}

		self.assertEqual(self.read([ruled], rules=[frappe._dict(price=9)]), [9])

	def test_the_price_of_a_rule_is_the_sum_the_erp_books_its_vat_included(self):
		rows = [{"tax_amount": 9}, {"tax_amount": 0.729}]
		with (
			patch.object(cart_delivery, "get_rule_amount", return_value=9),
			patch.object(cart_delivery, "build_rows", return_value=rows),
		):
			self.assertEqual(cart_delivery.price_rule(None, None), 9.73)

	def test_the_stores_rule_prices_the_option_it_names(self):
		own = {"name": "Express", "provider": "Own", "backup_charge": 12}
		rule = net_total_rule(
			(0, 80, 25, {"shipping_service": "Express"}), (80, 0, 18, {"shipping_service": "Express"})
		)

		self.assertEqual(self.read([own], store_rule=rule), [18])
		# In a country the rule does not list, the option costs its own charge, as at the checkout.
		with patch.object(cart_delivery, "get_delivery_country", return_value="Elsewhere"):
			self.assertEqual(self.read([own], store_rule=rule), [12])

	def test_a_carriers_live_price_is_left_to_the_checkout(self):
		live = {"name": "Live", "provider": "Carrier", "backup_charge": 12}

		self.assertIsNone(self.read([live], rules=[frappe._dict(price=9)]))
		self.assertIsNone(self.read(rules=[frappe._dict(price=9)], open_profiles=["Carrier"]))


class TestTheCartOfARealRule(FreeOptionCase):
	"""The same rules as the product page's promise, this time with a cart that ERPNext computes."""

	def make_cart(self, total: float):
		cart = frappe.new_doc("Quotation")
		cart.update(
			{
				"company": free_delivery.get_store_company(),
				"currency": self.currency,
				"conversion_rate": 1,
				"net_total": total,
				"base_net_total": total,
			}
		)
		cart.append("items", {"item_code": self.item, "qty": 1})
		return cart

	def test_the_price_falls_to_nothing_at_the_very_sum_the_page_promised(self):
		self.make_free_option(100)
		below, above = self.make_cart(87), self.make_cart(100.5)

		free = free_delivery.get_cart_free_delivery(below)
		self.assertEqual(free["free_delivery_shortfall"], 13)
		price = cart_delivery.describe_cart_delivery(below, free)["delivery_from"]
		# The charge of 9, with the VAT the ERP adds to it where the company books one.
		self.assertGreaterEqual(price, 9)
		self.assertLess(price, 10)

		free = free_delivery.get_cart_free_delivery(above)
		self.assertEqual(cart_delivery.describe_cart_delivery(above, free)["delivery_from"], 0)
		self.assertEqual(cart_delivery.get_prices(above), [0])

	def test_a_rule_the_erp_cannot_compute_is_left_out_without_a_word_to_the_buyer(self):
		self.make_free_option(100)
		shown = len(frappe.local.message_log)
		with patch.object(cart_delivery, "get_rule_amount", side_effect=lambda rule, doc: frappe.throw("No")):
			self.assertEqual(cart_delivery.get_prices(self.make_cart(87)), [])
		self.assertEqual(len(frappe.local.message_log), shown)


class TestTheSettingOfTheMerchant(UnitTestCase):
	def shows(self, settings) -> bool:
		layout = {"sections": [{"id": "main", "type": "main_product", "settings": settings}]}
		with (
			render_theme_context(build_theme_context("Commera Standard")),
			patch.object(product_page, "get_page_layout", return_value=layout),
		):
			return product_page.shows_free_delivery()

	def test_one_switch_answers_for_the_page_and_the_cart(self):
		self.assertTrue(self.shows({}))
		self.assertTrue(self.shows({"show_free_delivery": True}))
		self.assertFalse(self.shows({"show_free_delivery": False}))

	def test_a_shop_whose_product_page_has_no_such_section_says_it(self):
		with (
			render_theme_context(build_theme_context("Commera Standard")),
			patch.object(product_page, "get_page_layout", return_value={"sections": []}),
		):
			self.assertTrue(product_page.shows_free_delivery())
