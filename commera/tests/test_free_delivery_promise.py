# //// Neoffice — added file (no upstream equivalent)
"""« Free delivery from … »: read from the delivery rules, in the sums a shopper reads, for this shop and this buyer."""

import math
from unittest.mock import patch

import frappe
from frappe.tests import UnitTestCase

from commera.shipping import free_delivery, shown_total
from commera.shipping.pricing import get_enabled_services
from commera.tests.test_delivery_audience import PRO, RETAIL, AudienceCase, get_company, keep_option_to


def net_total_rule(*bands, **fields):
	rows = [
		frappe._dict(from_value=low, to_value=high, shipping_amount=charge, **(extra or {}))
		for low, high, charge, extra in bands
	]
	return frappe._dict(calculate_based_on="Net Total", conditions=rows, **fields)


def constraint(group, kind, low, high, charge):
	return frappe._dict(
		condition_group=group, constraint_type=kind, min_value=low, max_value=high, shipping_amount=charge
	)


def constraints_rule(*rows):
	return frappe._dict(calculate_based_on="Multiple Constraints", condition_multiple_constraints=list(rows))


class TestFromWhichSumARuleIsFree(UnitTestCase):
	def test_the_first_band_that_charges_nothing_gives_the_sum(self):
		ticked = net_total_rule((0, 100, 9, None), (100, 0, 5, {"free_shipping": 1}))
		empty = net_total_rule((0, 80, 9, None), (80, 0, 0, None))

		self.assertEqual(free_delivery.get_free_from(ticked), 100)
		self.assertEqual(free_delivery.get_free_from(empty), 80)

	def test_a_rule_free_from_the_first_franc_promises_no_sum(self):
		self.assertIsNone(free_delivery.get_free_from(net_total_rule((0, 0, 0, None))))
		self.assertIsNone(free_delivery.get_free_from(frappe._dict(calculate_based_on="Fixed")))

	def test_a_rule_that_charges_again_above_promises_nothing(self):
		rule = net_total_rule((0, 100, 9, None), (100, 200, 0, None), (200, 0, 25, None))

		self.assertIsNone(free_delivery.get_free_from(rule))

	def test_a_band_naming_an_option_is_not_the_stores_promise(self):
		rule = net_total_rule((0, 100, 9, None), (100, 0, 0, {"shipping_service": "Express"}))

		self.assertIsNone(free_delivery.get_free_from(rule))

	def test_a_parcel_rule_is_free_when_the_total_alone_decides(self):
		small = constraint("Small", "Weight", 0, 2, 9), constraint("Small", "Price", 0, 99.99, 9)
		free = constraint("Free", "Price", 100, 99999, 0)
		light_and_free = constraint("Free", "Weight", 0, 2, 0)

		self.assertEqual(free_delivery.get_free_from(constraints_rule(*small, free)), 100)
		self.assertIsNone(free_delivery.get_free_from(constraints_rule(*small, free, light_and_free)))

	def test_a_heavy_parcel_still_charged_above_the_sum_breaks_the_promise(self):
		free = constraint("Free", "Price", 100, 99999, 0)
		heavy = constraint("Heavy", "Weight", 30, 99999, 45)

		self.assertIsNone(free_delivery.get_free_from(constraints_rule(free, heavy)))


class TestTheSumAShopperReads(UnitTestCase):
	def test_a_price_with_tax_reaches_the_rules_sum_before_tax(self):
		for net, shown in ((92.5, 100.0), (92.51, 100.0), (100, 108.1)):
			with self.subTest(net=net):
				self.assertEqual(free_delivery.to_shown_sum(net, 1.081, 0.05), shown)

	def test_the_sum_shown_is_never_one_that_misses_the_rule(self):
		for net in (0.01, 1, 49.99, 77.77, 150, 1234.56):
			with self.subTest(net=net):
				shown = free_delivery.to_shown_sum(net, 1.026, 0.05)
				self.assertGreaterEqual(round(shown / 1.026, 2), net)
				self.assertLess(round((shown - 0.05) / 1.026, 2), net)

	def test_of_two_sums_worth_the_same_the_rounder_is_said(self):
		# At 19 %, 99.99 and 100.00 are both worth 84.03 before tax: the page says 100.
		self.assertEqual(free_delivery.to_shown_sum(84.03, 1.19, 0.01), 100)
		self.assertEqual(free_delivery.to_shown_sum(92.5, 1.081, 0.01), 99.99)

	def test_a_price_without_tax_is_the_rules_sum(self):
		self.assertEqual(free_delivery.to_shown_sum(100, 1.0, 0.05), 100)


class TestTheCartsFreeDelivery(UnitTestCase):
	def read(self, lowest, **cart):
		values = {"company": "ZZ", "currency": "CHF", "conversion_rate": 1, **cart}
		with (
			patch.object(shown_total, "get_item_rates", return_value=[]),
			patch.object(shown_total, "get_shop_ratio", return_value=None),
			patch.object(free_delivery, "get_lowest_start", return_value=lowest),
			patch.object(free_delivery, "get_step", return_value=0.05),
			patch.object(free_delivery.frappe, "get_cached_value", return_value="Switzerland"),
		):
			return free_delivery.get_cart_free_delivery(frappe._dict(values))

	def test_what_is_missing_is_said_with_its_tax(self):
		tax = frappe._dict(included_in_print_rate=1, charge_type="On Net Total", account_head="VAT", rate=8.1)
		read = self.read(92.5, total=87, net_total=80.48, base_net_total=80.48, taxes=[tax])

		self.assertEqual(read, {"free_delivery_above": 100.0, "free_delivery_shortfall": 13.0})

	def test_tax_added_at_the_end_leaves_the_sums_alone(self):
		tax = frappe._dict(included_in_print_rate=0, charge_type="On Net Total", account_head="VAT", rate=8.1)
		read = self.read(100, total=87, net_total=87, base_net_total=87, taxes=[tax])

		self.assertEqual(read, {"free_delivery_above": 100, "free_delivery_shortfall": 13})

	def test_the_very_sum_is_free_even_where_a_charged_line_ends_at_it(self):
		"""« 0 to 100: 9 », « from 100: nothing »: the cart said five cents were missing, under a page that says 100."""
		touching = net_total_rule((0, 100, 9, None), (100, 0, 0, None))
		apart = net_total_rule((0, 99.99, 9, None), (100, 0, 0, None))
		cart = frappe._dict(net_total=100, base_net_total=100)

		self.assertEqual(self.read(100, **cart)["free_delivery_shortfall"], 0)
		self.assertGreater(shown_total.get_judged_total(cart, touching), 100)
		self.assertEqual(shown_total.get_judged_total(cart, apart), 100.001)
		self.assertEqual(shown_total.get_judged_total(frappe._dict(net_total=99.99), touching), 99.99)

	def test_a_cart_in_another_currency_is_judged_in_the_companys(self):
		read = self.read(100, currency="EUR", conversion_rate=0.5, net_total=150, base_net_total=75)

		self.assertEqual(read, {"free_delivery_above": 200, "free_delivery_shortfall": 50})

	def test_no_free_delivery_says_nothing(self):
		self.assertEqual(self.read(None), {"free_delivery_above": None, "free_delivery_shortfall": 0})


class FreeOptionCase(AudienceCase):
	def setUp(self):
		super().setUp()
		self.disable(*self.mine)
		frappe.db.set_value("Commera Settings", None, "shipping_rule", None)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")
		self.enterContext(patch.object(free_delivery, "get_store_company", return_value=get_company()))
		self.enterContext(patch.object(free_delivery, "get_shop_ratio", return_value=1.0))
		self.currency = frappe.get_cached_value("Company", get_company(), "default_currency")

	def make_free_option(self, free_from: float, **audience) -> str:
		company = get_company()
		rule = frappe.new_doc("Shipping Rule")
		rule.update(
			{
				"label": f"ZZ Free {frappe.generate_hash(length=6)}",
				"shipping_rule_type": "Selling",
				"calculate_based_on": "Net Total",
				"company": company,
				"account": frappe.db.get_value(
					"Account", {"company": company, "is_group": 0, "root_type": "Income"}
				),
				"cost_center": frappe.get_cached_value("Company", company, "cost_center"),
				"custom_offer_in_shop": 1,
			}
		)
		rule.append("conditions", {"from_value": 0, "to_value": free_from, "shipping_amount": 9})
		rule.append("conditions", {"from_value": free_from, "to_value": 0, "shipping_amount": 0})
		rule.insert(ignore_permissions=True)
		option = frappe.db.get_value("Shipping Service", {"custom_shipping_rule": rule.name})
		keep_option_to(option, **audience)
		get_enabled_services.clear_cache()
		return option


class TestThePagePromisesWhatThisBuyerIsOffered(FreeOptionCase):
	def promise(self, customer=None) -> float | None:
		buyer = frappe._dict(quotation_to="Customer", party_name=customer) if customer else frappe._dict()
		with patch.object(free_delivery, "get_buyer", return_value=buyer):
			return free_delivery.get_product_threshold(self.currency)

	def test_the_lowest_sum_among_the_options_offered(self):
		self.assertIsNone(self.promise())
		self.make_free_option(150)
		self.make_free_option(100)

		self.assertEqual(self.promise(), 100)

	def test_an_option_kept_to_a_group_promises_nothing_to_the_others(self):
		self.make_free_option(100, groups=[PRO])

		self.assertIsNone(self.promise())
		self.assertIsNone(self.promise(self.make_customer(RETAIL)))
		self.assertEqual(self.promise(self.make_customer(PRO)), 100)

	def test_an_option_kept_to_another_shop_promises_nothing_here(self):
		self.needs_shops()
		self.make_free_option(100, shops=[self.shop_b])

		with patch.object(frappe.local, "website_profile", self.shop_a, create=True):
			self.assertIsNone(self.promise())
		with patch.object(frappe.local, "website_profile", self.shop_b, create=True):
			self.assertEqual(self.promise(), 100)

	def test_a_shop_that_shows_its_tax_promises_the_sum_with_it(self):
		self.make_free_option(92.5)
		with patch.object(free_delivery, "get_step", return_value=0.05):
			with patch.object(free_delivery, "get_shop_ratio", return_value=1.081):
				self.assertEqual(self.promise(), 100)
			# The tax cannot be told without an address.
			with patch.object(free_delivery, "get_shop_ratio", return_value=None):
				self.assertIsNone(self.promise())

	def test_an_unknown_exchange_rate_promises_nothing(self):
		self.make_free_option(100)
		other = "EUR" if self.currency != "EUR" else "USD"
		with patch.object(free_delivery, "get_exchange_rate", return_value=0):
			self.assertIsNone(free_delivery.get_product_threshold(other))
		with patch.object(free_delivery, "get_exchange_rate", return_value=0.5):
			self.assertTrue(math.isclose(free_delivery.get_product_threshold(other), 200))

	def test_a_rule_the_merchant_takes_out_of_the_shop_promises_nothing(self):
		option = self.make_free_option(100)
		rule = frappe.db.get_value("Shipping Service", option, "custom_shipping_rule")
		frappe.db.set_value("Shipping Rule", rule, "custom_offer_in_shop", 0)
		frappe.clear_document_cache("Shipping Rule", rule)

		self.assertIsNone(self.promise())

	def test_the_items_own_tax_template_wins_over_the_shops(self):
		company = get_company()
		accounts = frappe.get_all(
			"Account", {"company": company, "is_group": 0, "account_type": "Tax"}, pluck="name", limit=1
		)
		if not accounts:
			self.skipTest("this company books no tax")
		sales = frappe.get_doc(
			{
				"doctype": "Sales Taxes and Charges Template",
				"title": f"ZZ Sales {frappe.generate_hash(length=6)}",
				"company": company,
				"taxes": [
					{
						"charge_type": "On Net Total",
						"account_head": accounts[0],
						"description": "VAT",
						"rate": 8.1,
					}
				],
			}
		).insert(ignore_permissions=True)
		self.addCleanup(frappe.local.request_cache.clear)
		frappe.local.request_cache.clear()  # the template is kept for the request
		with patch.object(free_delivery, "get_shown_template", return_value=sales.name):
			self.assertEqual(free_delivery.get_tax_rate(self.item, company), 8.1)
			reduced = frappe.get_doc(
				{
					"doctype": "Item Tax Template",
					"title": f"ZZ Reduced {frappe.generate_hash(length=6)}",
					"company": company,
					"taxes": [{"tax_type": accounts[0], "tax_rate": 2.6}],
				}
			).insert(ignore_permissions=True)
			item = frappe.get_doc("Item", self.item)
			item.append("taxes", {"item_tax_template": reduced.name})
			item.save(ignore_permissions=True)

			self.assertEqual(free_delivery.get_tax_rate(self.item, company), 2.6)
			# Without an item (the report of the switch), the shop's own rate.
			self.assertEqual(free_delivery.get_tax_rate(None, company), 8.1)

	def test_a_page_kept_for_visitors_is_drawn_again_when_an_option_changes(self):
		service = frappe.get_doc("Shipping Service", self.make_free_option(100))
		controller = "commera.shipping.doctype.shipping_service.shipping_service"

		with patch(f"{controller}.bump_shop") as bump_shop:
			service.save(ignore_permissions=True)

		bump_shop.assert_called_once_with()
