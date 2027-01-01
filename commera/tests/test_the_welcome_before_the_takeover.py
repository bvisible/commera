# //// Neoffice — added file (no upstream equivalent)
"""A shop that had a webshop is switched on, welcomed, then taken over: in that order it sold from an empty list the welcome
made. The merchant plays the welcome and the takeover, the buyer reads the page and orders."""

from contextlib import contextmanager
from unittest.mock import patch

import frappe
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.utils import add_to_date, flt

from commera import guest_gates
from commera.api.admin import catalog as catalog_api
from commera.api.admin import onboarding as welcome_api
from commera.api.storefront.browser_checkout import generate_quotation_for_cart
from commera.checkout.cod import COD_PAYMENT_MODE
from commera.checkout.placement import place_order
from commera.checkout.quotation import get_cart_quotation
from commera.patches import sell_at_the_lists_of_the_former_shop
from commera.platform.roles import COMMERA_ADMIN
from commera.sdk import catalog
from commera.storefront.cache import bump_epochs, clear_all_storefront_caches
from commera.tests.test_admin_orders import ensure_fiscal_year
from commera.tests.test_webshop_catalog_migration import MigrationCase
from commera.webshop_catalog import former_shop, migration, sources, takeover

SETTINGS, FORMER = "Commera Settings", "Webshop Settings"
PAGE = "Style Attribute Variant"
MERCHANT, BUYER = "welcome-merchant@example.com", "welcome-buyer@example.com"
STORE = "ZZ Welcomed Shop"
MADE_BY_THE_WELCOME = f"{STORE} Sale"
LISTS = ("sale_price_list", "default_price_list")
DOMAINS = ("catalog", "shop", "prices", "stock", "discounts")
SOLD_AT, STRUCK = 25, 40


class WelcomeCase(MigrationCase):
	"""The day Commera is switched on, its settings empty. The former shop sells `self.plain` at 25 in its own list, 40 struck
	through from another, with a rule of 20 % tied to the list it sells at."""

	def setUp(self):
		# Before the parent's, so that both are done once its rollback is.
		self.addCleanup(self.forget)
		self.addCleanup(frappe.defaults.clear_defaults_cache)
		super().setUp()
		self.addCleanup(frappe.set_user, "Administrator")
		self.company = frappe.defaults.get_global_default("company")
		self.currency = frappe.get_cached_value("Company", self.company, "default_currency")
		ensure_fiscal_year()
		self.sells, self.strikes = self.sale_price_list, self.default_price_list
		for price_list in (self.sells, self.strikes):
			frappe.db.set_value("Price List", price_list, "currency", self.currency)
		frappe.db.set_value("Item Price", {"price_list": self.sells}, "currency", self.currency)
		self.set_price(self.plain, STRUCK)
		# The ERP and its tills sell at that list too.
		frappe.db.set_single_value("Selling Settings", "selling_price_list", self.sells)
		frappe.db.set_default("selling_price_list", self.sells)
		self.make_rule_for(self.sells)
		self.warehouse = self.make_warehouse("ZZ Shop Floor")
		# Only the products of the test are online in the former shop, since before Commera came.
		frappe.db.set_value("Website Item", {"published": 1}, "published", 0)
		self.empty_the_settings()
		self.publish(self.plain, website_warehouse=self.warehouse)
		before = add_to_date(takeover.get_first_day(), days=-1)
		frappe.db.set_value("Website Item", {"published": 1}, "creation", before)
		frappe.db.delete("Singles", {"doctype": FORMER})
		frappe.db.set_single_value(
			FORMER,
			{
				"company": self.company,
				"price_list": self.sells,
				"compare_at_price_list": self.strikes,
				**dict.fromkeys(("enabled", "enable_checkout", "show_price"), 1),
			},
		)
		self.put_in_stock(self.warehouse)
		# The site the tests run on may hold websites of its own said offline: this merchant has none.
		none_offline = patch.object(migration, "get_shops_sold_offline", return_value=[])
		none_offline.start()
		self.addCleanup(none_offline.stop)
		create_user(MERCHANT, COMMERA_ADMIN)
		create_user(BUYER, "Customer")
		frappe.db.set_value("User", BUYER, "user_type", "Website User")
		self.forget()

	def empty_the_settings(self):
		fields = ("company", *LISTS, "ecommerce_warehouse", "store_name", "store_setup_status")
		fields += (guest_gates.PRICES_SHOWN, guest_gates.QUOTE_MODE)
		frappe.db.set_single_value(SETTINGS, {field: None for field in fields})
		frappe.db.set_single_value(SETTINGS, "onboarding_completed", 0)
		frappe.db.set_global(takeover.PROGRESS, None)
		self.forget()

	def make_warehouse(self, name, **fields):
		values = {"doctype": "Warehouse", "warehouse_name": f"{name} {self.suffix}", "company": self.company}
		return frappe.get_doc({**values, **fields}).insert(ignore_permissions=True).name

	def put_in_stock(self, warehouse):
		stock = {"doctype": "Bin", "item_code": self.plain, "warehouse": warehouse, "actual_qty": 5}
		frappe.get_doc(stock).insert(ignore_permissions=True)

	def make_list(self, name, **fields):
		values = {"price_list_name": name, "currency": self.currency, "selling": 1, "enabled": 1}
		return frappe.get_doc({"doctype": "Price List", **values, **fields}).insert().name

	def make_rule_for(self, price_list):
		rule = {
			"doctype": "Pricing Rule",
			"title": f"ZZ Former {frappe.generate_hash(length=8)}",
			"apply_on": "Item Code",
			"price_or_product_discount": "Price",
			"selling": 1,
			"company": self.company,
			"currency": self.currency,
			"rate_or_discount": "Discount Percentage",
			"discount_percentage": 20,
			"for_price_list": price_list,
			"items": [{"item_code": self.plain}],
		}
		return frappe.get_doc(rule).insert().name

	def forget(self):
		"""The next read is another request's."""
		for doctype in (SETTINGS, FORMER, "Selling Settings"):
			frappe.clear_document_cache(doctype, doctype)
			frappe.db.value_cache.pop(doctype, None)
		frappe.local._commera_sf_request_memo = {}
		bump_epochs(*DOMAINS, immediate=True)

	@contextmanager
	def run_as(self, user):
		self.forget()
		frappe.set_user(user)
		try:
			yield
		finally:
			frappe.set_user("Administrator")
			self.forget()

	def welcome(self, store=STORE, **picked):
		"""The merchant's first screen, read and sent as StepStore.vue does: what has one answer is not asked and goes empty,
		and what is asked must be one of the names on offer."""
		with self.run_as(MERCHANT):
			proposed = welcome_api.get_onboarding()["existing_store"]
			self.assertEqual(proposed["company"], self.company)
			offered = {
				"price_list": [row.name for row in proposed["price_lists"] if row.currency == self.currency],
				"warehouse": [row.name for row in proposed["warehouses"] if row.company == self.company],
			}
			sent = {field: picked.get(field) or proposed[field] for field in offered}
			for field, names in offered.items():
				if len(names) > 1:
					self.assertIn(sent[field], names, f"the merchant is asked for another {field}")
				else:
					sent[field] = ""
			site = {"country": "Switzerland", "currency": self.currency, "time_zone": "Europe/Zurich"}
			status = welcome_api.start_store_setup(store, **site, company=proposed["company"], **sent)
			self.assertEqual(status["status"], "done")
			welcome_api.complete_onboarding()
		return offered

	def take_over(self):
		with self.run_as(MERCHANT):
			takeover.take_over()

	def replay(self):
		report = migration.run(["settings"])["settings"]["set"]
		self.forget()
		return {field: report[field] for field in LISTS if field in report}

	def roll_back(self):
		migration.rollback(["settings"])
		self.forget()

	def get_lists(self):
		"""(the list it sells at, the one it strikes through)"""
		return tuple(frappe.db.get_single_value(SETTINGS, field) for field in LISTS)

	def set_settings(self, **values):
		frappe.db.set_single_value(SETTINGS, values)
		self.forget()

	def get_page(self):
		return frappe.db.get_value(PAGE, {"item_style": self.plain, "is_published": 1}, ["name", "route"])

	def read_page(self):
		"""(the price, the price struck through) a visitor reads."""
		frappe.set_user("Guest")
		try:
			[size] = catalog.get_product(self.get_page()[1])["variants"]
			return size["price"], size["compare_at_price"]
		finally:
			frappe.set_user("Administrator")

	def order(self):
		"""One piece, from the buyer's cart to the order."""
		with self.run_as(BUYER):
			generate_quotation_for_cart({"items": [{"variant": {"item_code": self.plain}, "qty": 1}]})
			return place_order(get_cart_quotation(), COD_PAYMENT_MODE)

	def read_price(self, price_list, item_code=None):
		filters = {"item_code": item_code or self.plain, "price_list": price_list}
		return flt(frappe.db.get_value("Item Price", filters, "price_list_rate"))


class TestTheWelcomeThenTheTakeover(WelcomeCase):
	def test_the_shop_shows_sells_and_records_at_the_lists_of_the_former_one(self):
		self.welcome()
		self.take_over()

		self.assertEqual(self.get_lists(), (self.sells, self.strikes))
		self.assertEqual(self.read_page(), (20, STRUCK))
		order = self.order()
		[line] = order.items
		self.assertEqual((order.selling_price_list, order.company), (self.sells, self.company))
		self.assertEqual((line.price_list_rate, line.rate, line.warehouse), (SOLD_AT, 20, self.warehouse))

	def test_the_welcome_makes_no_list_beside_those_it_found(self):
		self.make_rule_for(None)  # a rule of every list says nothing of one
		self.welcome()

		self.assertEqual(self.get_lists(), (self.sells, self.strikes))
		self.assertFalse(frappe.db.exists("Price List", MADE_BY_THE_WELCOME))

	def test_the_price_the_merchant_changes_is_the_one_the_till_reads(self):
		self.welcome()
		self.take_over()

		with self.run_as(MERCHANT):
			new = {"item_code": self.plain, "default_rate": 50, "sale_rate": 30}
			catalog_api.save_product_prices(self.get_page()[0], [new])

		self.assertEqual((self.read_price(self.sells), self.read_price(self.strikes)), (30, 50))
		self.assertEqual(self.read_page(), (24, 50))

	def test_a_former_shop_that_struck_nothing_sells_from_one_list(self):
		frappe.db.set_single_value(FORMER, "compare_at_price_list", None)
		self.welcome()
		self.assertEqual(self.get_lists(), (self.sells, self.sells))
		self.welcome()  # he goes back a step: his list is still on offer
		self.assertEqual(self.get_lists(), (self.sells, self.sells))
		self.take_over()

		self.assertEqual(self.read_page(), (20, SOLD_AT))
		with self.run_as(MERCHANT):
			catalog_api.save_product_prices(
				self.get_page()[0], [{"item_code": self.plain, "default_rate": 30}]
			)
		self.assertEqual(self.read_price(self.sells), 30)

	def test_the_welcome_played_twice_or_after_the_takeover_changes_nothing(self):
		self.welcome()
		for _time in range(2):
			self.assertIn(self.sells, self.welcome()["price_list"])
			self.assertEqual(self.get_lists(), (self.sells, self.strikes))
		self.take_over()
		self.welcome()
		self.assertEqual(self.get_lists(), (self.sells, self.strikes))

		self.empty_the_settings()
		migration.save_journal({})
		self.take_over()
		self.welcome()
		self.assertEqual(self.get_lists(), (self.sells, self.strikes))

	def test_another_list_the_merchant_picks_is_the_one_he_sells_at(self):
		his = self.make_list(f"ZZ His Own {self.suffix}")
		self.set_price(self.plain, SOLD_AT, his)  # without one there, the shop would wait for this product
		for picked in (his, self.strikes):
			with self.subTest(picked):
				frappe.db.savepoint("a_pick")
				self.welcome(price_list=picked)
				self.assertEqual(self.get_lists(), (MADE_BY_THE_WELCOME, picked))
				self.welcome(price_list=self.sells)  # he goes back, and takes the former one
				self.assertEqual(self.get_lists(), (self.sells, self.strikes))
				self.welcome(price_list=picked)
				self.assertEqual(self.get_lists(), (MADE_BY_THE_WELCOME, picked))

				self.take_over()
				self.replay()
				self.assertEqual(self.get_lists(), (MADE_BY_THE_WELCOME, picked))
				self.roll_back()
				self.assertEqual(self.get_lists(), (MADE_BY_THE_WELCOME, picked))
				frappe.db.rollback(save_point="a_pick")
				self.forget()

	def test_the_former_list_he_picks_after_the_takeover_comes_back_with_its_struck_one(self):
		self.take_over()
		self.assertEqual(self.get_lists(), (self.sells, self.strikes))
		self.welcome(price_list=self.strikes)
		self.assertEqual(self.get_lists(), (MADE_BY_THE_WELCOME, self.strikes))

		self.welcome(price_list=self.sells)
		self.assertEqual(self.get_lists(), (self.sells, self.strikes))
		self.assertEqual(self.read_page(), (20, STRUCK))

	def test_a_shop_filled_since_the_switch_is_welcomed_twice_the_same_way(self):
		"""Its products younger than Commera, no takeover is awaited once its company is known."""
		frappe.db.set_single_value(FORMER, "compare_at_price_list", None)
		frappe.db.set_value("Website Item", {"published": 1}, "creation", frappe.utils.now())
		self.welcome()
		self.assertFalse(former_shop.is_there())
		self.assertIn(self.sells, self.welcome()["price_list"])
		self.assertEqual(self.get_lists(), (self.sells, self.sells))

	def test_the_former_list_he_picks_as_he_corrects_the_name_of_his_shop_is_the_one_he_sells_at(self):
		self.welcome(store="ZZ Wrong Name", price_list=self.strikes)
		self.assertEqual(self.get_lists(), ("ZZ Wrong Name Sale", self.strikes))

		self.welcome(price_list=self.sells)
		self.assertEqual(self.get_lists(), (self.sells, self.strikes))

	def test_a_struck_list_this_shop_cannot_read_is_left_out(self):
		frappe.db.set_value("Price List", self.strikes, "enabled", 0)
		self.welcome()
		self.assertEqual(self.get_lists(), (self.sells, self.sells))

	def test_a_shop_that_had_no_other_is_welcomed_as_before(self):
		frappe.db.set_value("Website Item", {"published": 1}, "published", 0)
		self.welcome()
		self.assertEqual(self.get_lists(), (MADE_BY_THE_WELCOME, self.sells))

	def test_a_former_shop_that_sold_from_a_group_of_warehouses_sells_from_the_floor_he_picks(self):
		"""ERPNext refuses an order whose line names a group: none is on offer. In a shop of one stock: with several, the line
		names the warehouse of the product itself (sources.py)."""
		group = self.make_warehouse("ZZ All Floors", is_group=1)
		floor = self.make_warehouse("ZZ Floor", parent_warehouse=group)
		self.put_in_stock(floor)
		frappe.db.set_value("Website Item", {"published": 1}, "website_warehouse", group)
		self.assertNotIn(group, self.welcome(warehouse=floor)["warehouse"])
		self.take_over()

		with patch.object(sources.engine_module, "is_enabled", return_value=False):
			[line] = self.order().items
		self.assertEqual((line.warehouse, line.rate), (floor, 20))

	def test_a_list_he_makes_after_the_takeover_is_not_taken_for_the_one_of_the_welcome(self):
		self.welcome()
		self.take_over()
		his = self.make_list(MADE_BY_THE_WELCOME)
		self.set_settings(sale_price_list=his, default_price_list=self.sells)

		self.assertEqual(self.replay(), {})
		sell_at_the_lists_of_the_former_shop.execute()
		self.forget()
		self.assertEqual(self.get_lists(), (his, self.sells))


class TestAShopWelcomedBefore(WelcomeCase):
	"""What the welcome left in a shop before it took the lists of the former one."""

	def setUp(self):
		super().setUp()
		self.empty = self.make_list(MADE_BY_THE_WELCOME)
		self.set_settings(
			company=self.company,
			store_name=STORE,
			sale_price_list=self.empty,
			default_price_list=self.sells,
			ecommerce_warehouse=self.warehouse,
			onboarding_completed=1,
		)

	def take_over_as_before(self):
		"""The takeover of before: it left each field that was filled, and held to have seen them all."""
		self.take_over()
		self.set_settings(sale_price_list=self.empty, default_price_list=self.sells)
		journal = migration.get_journal()
		for field in LISTS:
			journal["settings"].pop(field, None)
		journal.pop(former_shop.LOOKED_AT, None)
		migration.save_journal(journal)
		self.forget()

	def sell_a_gift_card(self, rate=50):
		"""Set up while the shop sold at the empty list: until 28.12.2026 the shop itself priced the card there."""
		card = self.make_priced_plain_item()
		frappe.db.delete("Item Price", {"item_code": card})
		frappe.db.set_single_value(
			"Commera Gift Card Settings", {"gift_card_item": card, "amounts": "50,100"}
		)
		self.set_price(card, rate, self.empty)
		self.assertEqual(self.read_price(self.empty, card), rate)
		return card

	def test_the_takeover_sells_at_the_former_lists_and_a_rollback_puts_his_back(self):
		self.take_over()
		self.assertEqual(self.get_lists(), (self.sells, self.strikes))
		self.assertEqual(self.read_page(), (20, STRUCK))
		self.assertEqual(self.order().items[0].rate, 20)

		self.roll_back()
		self.assertEqual(self.get_lists(), (self.empty, self.sells))
		self.assertTrue(frappe.db.exists("Price List", self.empty))
		self.replay()
		self.assertEqual(self.get_lists(), (self.sells, self.strikes))

	def test_a_shop_already_taken_over_is_repaired_once(self):
		self.take_over_as_before()
		self.assertEqual(self.read_page(), (SOLD_AT, None))

		self.assertEqual(self.replay(), {"sale_price_list": self.sells, "default_price_list": self.strikes})
		self.assertEqual(self.read_page(), (20, STRUCK))

		self.set_settings(sale_price_list=self.empty, default_price_list=self.sells)  # he wants them so
		self.assertEqual(self.replay(), {})
		self.assertEqual(self.get_lists(), (self.empty, self.sells))

	def test_an_update_repairs_a_shop_already_taken_over_and_it_can_be_undone(self):
		sell_at_the_lists_of_the_former_shop.execute()
		self.assertEqual(self.get_lists(), (self.empty, self.sells), "its takeover will do it")

		self.take_over_as_before()
		journal = migration.get_journal()
		del journal["settings_seen"]  # taken over before that list was kept
		migration.save_journal(journal)
		sell_at_the_lists_of_the_former_shop.execute()
		self.forget()
		self.assertEqual(self.get_lists(), (self.sells, self.strikes))

		self.roll_back()
		self.assertEqual(self.get_lists(), (self.empty, self.sells))

	def test_the_price_of_the_gift_card_does_not_hold_the_empty_list_nor_follows_the_shop(self):
		self.take_over_as_before()
		card = self.sell_a_gift_card(rate=60)
		repairs = {"an update": sell_at_the_lists_of_the_former_shop.execute, "a takeover again": self.replay}
		for says, repair in repairs.items():
			with self.subTest(says):
				frappe.db.savepoint("a_repair")
				repair()
				self.forget()
				self.assertEqual(self.get_lists(), (self.sells, self.strikes))
				self.assertEqual(self.read_price(self.sells, card), 0)
				self.assertEqual(self.read_page(), (20, STRUCK))

				self.roll_back()
				self.assertEqual(self.get_lists(), (self.empty, self.sells))
				self.assertEqual(self.read_price(self.sells, card), 0)
				frappe.db.rollback(save_point="a_repair")
				self.forget()

	def test_what_visitors_were_shown_is_forgotten_with_the_old_lists(self):
		self.take_over_as_before()
		before = frappe.flags.get("enable_storefront_cache_in_test")
		self.addCleanup(frappe.flags.update, {"enable_storefront_cache_in_test": before})
		clear_all_storefront_caches()
		frappe.flags.enable_storefront_cache_in_test = True
		frappe.local._commera_sf_request_memo = {}
		self.assertEqual(self.read_page(), (SOLD_AT, None))

		with patch.object(former_shop, "enqueue_full_rebuild") as rebuild:
			migration.run(["settings"])

		self.assertEqual(self.read_page(), (20, STRUCK))
		rebuild.assert_called_once_with(deduplicate=True)

		with patch.object(former_shop, "enqueue_full_rebuild") as rebuild:
			migration.rollback(["settings"])

		self.assertEqual(self.read_page(), (SOLD_AT, None))
		rebuild.assert_called_once_with(deduplicate=True)

	def test_a_list_he_uses_or_chose_is_never_replaced(self):
		his = self.make_list(f"ZZ His Own {self.suffix}")

		def price_it():
			price = {"doctype": "Item Price", "item_code": self.plain, "price_list_rate": 9}
			frappe.get_doc({**price, "price_list": self.empty}).insert()

		cases = {
			"it has a price": (price_it, {}),
			"it has a rule": (lambda: self.make_rule_for(self.empty), {}),
			"he sells at another": (None, {"default_price_list": his}),
			"he made it": (None, {"sale_price_list": his}),
			"his shop has no name": (None, {"store_name": None}),
		}
		for taken_over in (False, True):
			if taken_over:
				self.take_over_as_before()
			for says, (act, values) in cases.items():
				with self.subTest(says, taken_over=taken_over):
					frappe.db.savepoint("a_choice")
					if act:
						act()
					self.set_settings(**values)
					chosen = self.get_lists()
					self.assertEqual(self.replay(), {})
					self.assertEqual(self.get_lists(), chosen)
					frappe.db.rollback(save_point="a_choice")
					self.forget()

	def test_a_former_list_this_shop_cannot_sell_at_replaces_nothing(self):
		other = "USD" if self.currency != "USD" else "EUR"
		for wrong in ({"enabled": 0}, {"currency": other}, {"selling": 0, "buying": 1}):
			with self.subTest(wrong):
				frappe.db.savepoint("a_wrong_list")
				frappe.db.set_value("Price List", self.sells, wrong)
				self.assertEqual(self.replay(), {})
				self.assertEqual(self.get_lists(), (self.empty, self.sells))
				frappe.db.rollback(save_point="a_wrong_list")
				self.forget()

	def test_a_repair_that_failed_is_made_by_the_next_run(self):
		self.take_over_as_before()
		rollback = frappe.db.rollback
		frappe.db.savepoint("before_the_repair")  # what a site has saved, and a test never does
		with (
			patch.object(former_shop, "get_lists", side_effect=frappe.ValidationError),
			patch.object(
				frappe.db,
				"rollback",
				side_effect=lambda save_point="before_the_repair": rollback(save_point=save_point),
			),
		):
			self.assertRaises(frappe.ValidationError, self.replay)
		self.forget()
		self.assertEqual(self.get_lists(), (self.empty, self.sells))

		with patch.object(former_shop, "enqueue_full_rebuild") as rebuild:
			self.replay()
		self.forget()
		self.assertEqual(self.get_lists(), (self.sells, self.strikes))
		rebuild.assert_called_once_with(deduplicate=True)
