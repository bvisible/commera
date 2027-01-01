# //// Neoffice — added file (no upstream equivalent): what the pages of the shop keep, once the cache of the site is emptied.
"""The shop keeps its answers under numbers that a change moves on, partly in the memory of each web process, which nobody
else can empty: a number given twice brings an old price back."""

import frappe
from frappe.tests import IntegrationTestCase

from commera.storefront import cache as storefront_cache


class TestTheNumbersOfTheShopCache(IntegrationTestCase):
	def setUp(self):
		frappe.flags.enable_storefront_cache_in_test = True
		self.addCleanup(frappe.flags.pop, "enable_storefront_cache_in_test", None)
		self.addCleanup(storefront_cache.clear_all_storefront_caches)

	def read_price(self, price: str) -> str:
		return storefront_cache.get_or_compute("zz-price", {}, ("prices",), lambda: price)

	def change_a_price(self):
		storefront_cache.bump_epochs("prices", immediate=True)

	def test_no_number_is_given_twice_when_the_cache_of_the_site_is_emptied(self):
		for _change in range(3):
			self.change_a_price()
		before = storefront_cache.get_epochs()

		frappe.clear_cache()

		after = storefront_cache.get_epochs()
		self.assertEqual([domain for domain in before if after[domain] <= before[domain]], [])

	def test_a_process_that_still_holds_the_old_price_does_not_show_it(self):
		frappe.clear_cache()
		self.change_a_price()
		self.assertEqual(self.read_price("85.00"), "85.00")
		held_by_another_process = dict(storefront_cache._l1_api)

		frappe.clear_cache()
		storefront_cache._l1_api.update(held_by_another_process)
		self.change_a_price()

		self.assertEqual(self.read_price("55.00"), "55.00")
