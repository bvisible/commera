# //// Neoffice — added file (no upstream equivalent)
"""What a merchant decides shop by shop: who sees it, how one buys there, the group of a new account, the hour it opens
again. Each is played by the shop's admin on its sheet, then read by a visitor of that shop and of the one beside it."""

from unittest.mock import patch

import frappe
from frappe.model.base_document import get_controller
from frappe.utils import add_to_date, now_datetime

from commera import core, guest_gates, shop_chrome
from commera import shop as shops_module
from commera.api.admin import shops
from commera.commera_loyalty import buyer
from commera.neo_storefront_access import guard_api_request
from commera.tests.guest_gate_support import (
	CUSTOMER,
	EVERYONE,
	IDENTITIES,
	NOBODY,
	SIGNED_IN,
	STAFF,
	VISITOR,
	get_page_of_the_shop,
	offer_quotes_to_visitors,
	prints_a_price,
	set_gate,
)
from commera.tests.shop_support import leave_shop, use_shop
from commera.tests.test_admin_shops import GROUP, MERCHANT, PROFILE, TITLE, ShopScreenCase

BESIDE = "ZZ Shop Beside"
MAPPED = ("b2b_only", "hide_price_for_guest", "maintenance_mode", "maintenance_message", "maintenance_ends")
GET_CART = "commera.api.storefront.cart.get_cart"
LISTING = "commera.api.storefront.products.get_products"


class ShopRulesCase(ShopScreenCase):
	"""Two shops: the one whose sheet is written, and the one beside it, which must not move."""

	def setUp(self):
		super().setUp()
		self.make_shop()
		self.make_shop(BESIDE, "zz-beside.example.test")
		# The theme's guard of going online (a published page, a home that resolves) is the theme's to prove.
		guard = patch.object(get_controller(PROFILE), "_validate_can_go_online", create=True)
		guard.start()
		self.addCleanup(guard.stop)
		for name in (TITLE, BESIDE):
			shops.set_shop_state(name, "online")
		self.choose_the_main_shop(BESIDE)

	def choose_the_main_shop(self, name: str | None) -> None:
		for other in frappe.get_all(PROFILE, filters={"is_default": 1}, pluck="name"):
			frappe.db.set_value(PROFILE, other, "is_default", 0)
		if name:
			frappe.db.set_value(PROFILE, name, {"is_default": 1, "enabled": 1})

	def visit(self, name: str = TITLE) -> None:
		"""The request of the shop `name`, as the theme answers it: its map carries none of Commera's own fields."""
		row = frappe.db.get_value(PROFILE, name, [*MAPPED, "is_default"], as_dict=True)
		if "neoffice_theme" in frappe.get_installed_apps():
			from neoffice_theme import website_profiles

			# Its map opens at the hour itself, before Commera is asked.
			if website_profiles.is_maintenance_over(row):
				row.maintenance_mode = 0
		use_shop(self, name, **row)

	def get_page(self, user: str, path: str, name: str = TITLE):
		self.visit(name)
		response = get_page_of_the_shop(user, path)
		return response.status_code, response.get_data(as_text=True)

	def call(self, user: str, method: str, name: str = TITLE):
		self.visit(name)
		frappe.set_user(user)
		with patch.dict(frappe.local.form_dict, {"cmd": method}, clear=False):
			guard_api_request()

	def save(self, name: str = TITLE, **values) -> dict:
		frappe.set_user(MERCHANT)
		return shops.save_shop(name, values)


class TestWhoSeesAShop(ShopRulesCase):
	def test_a_shop_for_signed_in_customers_closes_to_its_visitors_and_not_the_one_beside(self):
		self.assertIs(shops.get_shop(TITLE)["login_required"], False)
		self.assertIs(self.save(login_required=1)["login_required"], True)

		for name, user, reason in (
			(TITLE, VISITOR, "login"),
			(TITLE, CUSTOMER, None),
			(TITLE, STAFF, None),
			(BESIDE, VISITOR, None),
		):
			with self.subTest(shop=name, user=user):
				self.visit(name)
				frappe.set_user(user)
				self.assertEqual(guest_gates.get_closure(), reason)

	def test_its_product_its_list_and_its_catalogue_answer_to_nobody_unknown(self):
		self.save(login_required=1)

		for path in ("/products", f"/products/{self.route}", "/cart"):
			with self.subTest(path=path):
				status, body = self.get_page(VISITOR, path)
				self.assertEqual(status, 403)
				self.assertNotIn('href="/products"', body)
				self.assertIn("Sign in to see the shop.", body)
				self.assertNotIn(self.variant.display_name, body)
				self.assertEqual(self.get_page(CUSTOMER, "/products")[0], 200)
		self.assertRaises(frappe.PermissionError, self.call, VISITOR, LISTING)
		self.call(CUSTOMER, LISTING)
		self.call(VISITOR, LISTING, BESIDE)

	def test_the_rule_of_the_whole_store_shows_on_each_sheet_and_a_shop_that_leaves_it_leaves_alone(self):
		frappe.set_user("Administrator")
		set_gate(custom_login_required=1)
		frappe.set_user(MERCHANT)
		self.assertTrue(shops.get_shop(TITLE)["login_required"] and shops.get_shop(BESIDE)["login_required"])

		self.assertIs(self.save(login_required=0)["login_required"], False)

		self.assertIs(shops.get_shop(BESIDE)["login_required"], True)
		self.assertFalse(guest_gates.get_rule(guest_gates.LOGIN_REQUIRED))
		frappe.set_user(VISITOR)
		self.visit(TITLE)
		self.assertIsNone(guest_gates.get_closure())
		self.visit(BESIDE)
		self.assertEqual(guest_gates.get_closure(), "login")

	def test_another_change_leaves_the_rule_of_the_whole_store_where_it_is(self):
		frappe.set_user("Administrator")
		set_gate(custom_login_required=1)
		for values in ({"home_page": ""}, {"login_required": 1}):
			with self.subTest(values=values):
				self.save(**values)
				self.assertTrue(guest_gates.get_rule(guest_gates.LOGIN_REQUIRED))

	def test_the_rule_of_the_whole_store_stays_while_its_own_address_is_no_shop(self):
		self.choose_the_main_shop(None)
		frappe.set_user("Administrator")
		set_gate(custom_login_required=1)
		with self.assertRaisesRegex(frappe.ValidationError, "main"):
			self.save(login_required=0)
		self.assertIs(shops.get_shop(BESIDE)["login_required"], True)
		leave_shop(self)
		frappe.set_user(VISITOR)
		self.assertEqual(guest_gates.get_closure(), "login")

	def test_prices_hidden_in_the_whole_store_follow_the_same_way(self):
		frappe.set_user("Administrator")
		set_gate(custom_prices_shown=SIGNED_IN)
		frappe.set_user(MERCHANT)
		self.assertIs(shops.get_shop(TITLE)["hide_prices"], True)

		self.assertIs(self.save(hide_prices=0)["hide_prices"], False)

		self.assertIs(shops.get_shop(BESIDE)["hide_prices"], True)
		self.assertEqual(guest_gates.get_prices_shown(), EVERYONE)

	def test_prices_shown_to_nobody_are_said_and_not_changed_from_one_shop(self):
		frappe.set_user("Administrator")
		set_gate(custom_prices_shown=NOBODY)
		frappe.set_user(MERCHANT)
		sheet = shops.get_shop(TITLE)
		self.assertEqual((sheet["hide_prices"], sheet["store_wide"]), (True, ["hide_prices"]))
		self.assertRaises(frappe.ValidationError, self.save, hide_prices=0)
		self.assertEqual(guest_gates.get_prices_shown(), NOBODY)


class TestHowOneBuysInAShop(ShopRulesCase):
	ADD_TO_CART = "add_to_cart()"

	def test_a_catalogue_shows_its_products_and_their_prices_and_sells_nothing(self):
		self.assertEqual(shops.get_shop(TITLE)["buying"], "online")
		self.assertEqual(self.save(buying="catalogue")["buying"], "catalogue")

		for user in IDENTITIES:
			with self.subTest(user=user):
				status, body = self.get_page(user, f"/products/{self.route}")
				self.assertEqual(status, 200)
				self.assertTrue(prints_a_price(body))
				for gone in (
					self.ADD_TO_CART,
					"$dispatch('open-cart')",
					"Request a quote",
					"Sign in to order",
				):
					self.assertNotIn(gone, body)

	def test_a_catalogue_promises_no_delivery_and_no_return(self):
		for field, value in (("return_period", 30), ("custom_delivery_delay", "2 to 4 working days")):
			frappe.db.set_single_value("Commera Settings", field, value)
		frappe.db.set_single_value("Commera Settings", "custom_promise_note", "Ask us in the workshop.")
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		promises = ("Delivered to you in 2 to 4", "Returns within 30 days", "options are shown at checkout")

		for buying, says in (("online", self.assertIn), ("catalogue", self.assertNotIn)):
			self.save(buying=buying)
			body = self.get_page(VISITOR, f"/products/{self.route}")[1]
			for promise in promises:
				with self.subTest(buying=buying, promise=promise):
					says(promise, body)
			self.assertIn("Ask us in the workshop.", body)

	def test_its_cart_and_its_payment_are_closed_to_everyone_on_the_page_and_on_the_api(self):
		self.save(buying="catalogue")

		for user in IDENTITIES:
			for path in ("/cart", "/cart/checkout", f"/cart/{self.size_item_codes[0]}:1"):
				with self.subTest(user=user, path=path):
					status, body = self.get_page(user, path)
					self.assertEqual(status, 404)
					self.assertIn("This shop shows its products and takes no orders online.", body)
					self.assertIn('href="/products"', body)
					self.assertNotIn("quote", body)
			with self.subTest(user=user, call=GET_CART):
				self.assertRaisesRegex(
					frappe.PermissionError, "takes no orders online", self.call, user, GET_CART
				)
				self.call(user, LISTING)
				self.call(user, GET_CART, BESIDE)

	def test_the_bar_of_the_website_loses_its_cart_there(self):
		self.save(buying="catalogue")
		frappe.set_user(VISITOR)
		with patch.object(shop_chrome, "get_sdk_html", return_value=""):
			for name, closed in ((TITLE, True), (BESIDE, False)):
				self.visit(name)
				bridge = shop_chrome.get_bridge()
				self.assertEqual(
					(bridge["cart_closed"], "header-icon--cart" in str(bridge["head_html"])), (closed, closed)
				)

	def test_a_reseller_shop_in_catalogue_does_not_promise_an_order_to_who_signs_in(self):
		self.save(audience="business", groups=[GROUP], buying="catalogue")
		self.assertNotIn("Sign in to order", self.get_page(VISITOR, f"/products/{self.route}")[1])

	def test_a_shop_on_quotes_takes_the_request_and_no_payment(self):
		self.assertEqual(self.save(buying="quote")["buying"], "quote")

		offer_quotes_to_visitors(self)
		self.assertIn("Add to my request", self.get_page(VISITOR, f"/products/{self.route}")[1])
		self.assertEqual(self.get_page(VISITOR, "/cart")[0], 200)
		self.assertEqual(self.get_page(CUSTOMER, "/cart/checkout")[0], 404)
		self.assertRaises(
			frappe.PermissionError, self.call, CUSTOMER, "commera.api.storefront.checkout.start_payment"
		)

	def test_the_sheet_says_who_may_ask_for_a_quote_and_the_shop_follows_it(self):
		self.save(buying="quote")
		offer_quotes_to_visitors(self)
		# (who may ask, are there wholesale customers) -> what the sheet says, does a visitor keep a cart
		for requesters, wholesale, said, has_cart in (
			("Everyone", 1, "everyone", True),
			("Wholesale Customers", 1, "wholesale", False),
			("Wholesale Customers", 0, "nobody", False),
			("Nobody", 1, "nobody", False),
		):
			with self.subTest(requesters=requesters, wholesale=wholesale):
				frappe.set_user("Administrator")
				set_gate(custom_quote_requests=requesters, b2b_enabled=wholesale)
				frappe.set_user(MERCHANT)
				self.assertEqual(shops.get_shop(TITLE)["quote_requests"], said)
				self.assertEqual(self.get_page(VISITOR, "/cart")[0], 200 if has_cart else 404)

	def with_a_contact(self, path: str) -> str:
		frappe.db.set_single_value("Commera Settings", "contact_email", "zz-shop@example.com")
		self.forget_settings()
		return self.get_page(VISITOR, path)[1]

	def test_what_is_kept_of_one_shop_has_a_key_of_its_own(self):
		"""The pages and the answers a shop keeps are keyed by how one buys there."""
		frappe.set_user(VISITOR)
		self.visit()
		suffixes = {guest_gates.get_cache_suffix()}
		for mode in ("quote", "catalogue"):
			self.save(buying=mode)
			frappe.set_user(VISITOR)
			self.visit()
			suffixes.add(guest_gates.get_cache_suffix())
		self.assertEqual(len(suffixes), 3)

	def test_an_unknown_way_to_buy_is_refused(self):
		self.assertRaises(frappe.ValidationError, self.save, buying="Catalogue only")

	def test_the_rule_of_the_whole_store_shows_and_leaves_the_same_way(self):
		frappe.set_user("Administrator")
		set_gate(custom_quote_mode=1)
		frappe.set_user(MERCHANT)
		self.assertEqual(shops.get_shop(TITLE)["buying"], "quote")

		self.assertEqual(self.save(buying="online")["buying"], "online")

		self.assertEqual(shops.get_shop(BESIDE)["buying"], "quote")
		self.assertFalse(guest_gates.get_rule(guest_gates.QUOTE_MODE))

	def test_a_catalogue_stays_one_when_the_rest_of_the_store_takes_requests(self):
		self.save(BESIDE, buying="catalogue")
		frappe.set_user("Administrator")
		set_gate(custom_quote_mode=1)
		for step in ("the store takes requests", "a shop leaves that rule"):
			with self.subTest(step=step):
				frappe.set_user(MERCHANT)
				self.assertEqual(shops.get_shop(BESIDE)["buying"], "catalogue")
				self.visit(BESIDE)
				self.assertEqual(guest_gates.get_buying_mode(), "catalogue")
				self.save(buying="online")

	def test_a_catalogue_promises_no_points_for_a_purchase(self):
		self.save(buying="catalogue")
		with patch.object(buyer, "get_visitor_offer", side_effect=AssertionError("asked")):
			self.visit(TITLE)
			self.assertIsNone(buyer.get_points_line(10, None))
			self.visit(BESIDE)
			self.assertRaises(AssertionError, buyer.get_points_line, 10, None)

	def test_a_purchase_switched_off_for_the_whole_store_is_said_and_not_changed_from_one_shop(self):
		with patch.object(guest_gates, "is_purchase_switched_off", return_value=True):
			self.assertEqual(shops.get_shop(TITLE)["store_wide"], ["buying"])
			self.assertRaises(frappe.ValidationError, self.save, buying="online")


class TestTheGroupOfANewAccount(ShopRulesCase):
	OWN = "ZZ Screen Members"

	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		if not frappe.db.exists("Customer Group", self.OWN):
			group = {"doctype": "Customer Group", "customer_group_name": self.OWN, "is_group": 0}
			frappe.get_doc(group).insert(ignore_permissions=True)

	def join(self, email: str, name: str = TITLE) -> str:
		"""The group of the customer who orders in the shop `name` for the first time."""
		self.visit(name)
		frappe.set_user(VISITOR)
		customer, _contact = core.create_party(email, "ZZ Newcomer " + email)
		return customer.customer_group

	def test_a_newcomer_joins_the_group_of_the_shop_he_came_by(self):
		self.save(new_account_group=self.OWN)

		self.assertEqual(self.join("zz-new-a@example.com"), self.OWN)
		self.assertEqual(self.join("zz-new-b@example.com", BESIDE), core.get_default_customer_group())

	def test_a_shop_for_businesses_gives_its_group_on_approval_only(self):
		self.save(audience="business", groups=[GROUP], new_account_group=GROUP)
		self.assertNotEqual(self.join("zz-new-c@example.com"), GROUP)

	def test_a_shop_that_opens_to_everyone_does_not_give_them_the_group_of_its_resellers(self):
		self.save(audience="business", groups=[GROUP], new_account_group=GROUP)
		self.assertIsNone(self.save(audience="everyone")["new_account_group"])
		self.assertEqual(self.join("zz-new-d@example.com"), core.get_default_customer_group())

	def test_a_group_written_for_the_businesses_an_open_shop_approves_is_not_given_to_who_signs_up(self):
		"""The theme offers it on approval in any shop, and records hold one since before this sheet."""
		frappe.db.set_value(PROFILE, TITLE, "default_customer_group", GROUP)
		frappe.set_user(MERCHANT)
		self.assertIsNone(shops.get_shop(TITLE)["new_account_group"])
		self.assertEqual(self.join("zz-new-e@example.com"), core.get_default_customer_group())
		self.save(new_account_group=self.OWN)
		self.assertEqual(frappe.db.get_value(PROFILE, TITLE, "default_customer_group"), GROUP)

	def test_the_group_of_the_whole_store_opens_no_shop_for_businesses_either(self):
		frappe.set_user("Administrator")
		set_gate(custom_default_customer_group=self.OWN)
		with self.assertRaisesRegex(frappe.ValidationError, self.OWN):
			self.save(BESIDE, audience="business", groups=[self.OWN])
		self.save(BESIDE, audience="business", groups=[GROUP])

	def test_an_open_shop_gives_nobody_the_group_that_enters_a_shop_for_businesses(self):
		self.save(BESIDE, audience="business", groups=[GROUP])

		with self.assertRaisesRegex(frappe.ValidationError, BESIDE):
			self.save(new_account_group=GROUP)
		self.save(new_account_group=self.OWN)
		with self.assertRaisesRegex(frappe.ValidationError, TITLE):
			self.save(BESIDE, groups=[GROUP, self.OWN])
		self.assertEqual(shops.get_shop(BESIDE)["groups"], [GROUP])
		with self.assertRaisesRegex(frappe.ValidationError, TITLE):
			self.make_shop("ZZ Third", "zz-third.example.test", audience="business", groups=[self.OWN])


class TestTheHourAShopOpensAgain(ShopRulesCase):
	def close(self, hours: int) -> str:
		"""Closed by its sheet, with an hour `hours` from now; one already past is what the clock makes of it."""
		frappe.set_user(MERCHANT)
		ends = add_to_date(now_datetime(), hours=hours).replace(microsecond=0)
		soon = add_to_date(now_datetime(), hours=1).replace(microsecond=0)
		shops.set_shop_state(TITLE, "maintenance", "Stock count", ends=str(soon))
		frappe.db.set_value(PROFILE, TITLE, "maintenance_ends", ends)
		return str(ends)

	def test_the_sheet_keeps_the_hour_and_the_closed_page_says_it(self):
		ends = self.close(2)

		sheet = shops.get_shop(TITLE)
		self.assertEqual(sheet["state"], "maintenance")
		self.assertEqual(sheet["maintenance"], {"on": True, "message": "Stock count", "ends": ends})
		status, body = self.get_page(VISITOR, "/products")
		self.assertEqual(status, 503)
		# The page is the theme's where it is installed, else Commera's: each writes the day its own way.
		self.assertIn(ends[11:16], body)
		self.assertEqual(self.get_page(VISITOR, "/products", BESIDE)[0], 200)

	def test_at_the_hour_the_shop_is_open_to_its_visitors_and_on_its_sheet(self):
		self.close(-1)

		sheet = shops.get_shop(TITLE)
		self.assertEqual((sheet["state"], sheet["maintenance"]["on"]), ("online", False))
		self.assertEqual(self.get_page(VISITOR, "/products")[0], 200)

	def test_the_message_changes_without_the_hour_and_the_hour_can_be_taken_back(self):
		ends = self.close(2)
		self.assertEqual(
			shops.set_shop_state(TITLE, "maintenance", "Second day")["maintenance"]["ends"], ends
		)
		self.assertIsNone(shops.set_shop_state(TITLE, "maintenance", ends="")["maintenance"]["ends"])
		self.assertRaises(frappe.ValidationError, shops.set_shop_state, TITLE, "maintenance", ends="tomorrow")

	def test_a_word_corrected_on_a_sheet_left_open_does_not_close_the_shop_again(self):
		ends = self.close(2)
		answer = shops.set_shop_state(TITLE, message="Back at two")
		self.assertEqual(answer["maintenance"], {"on": True, "message": "Back at two", "ends": ends})
		self.assertIsNone(shops.set_shop_state(TITLE, ends="")["maintenance"]["ends"])
		self.close(-1)
		for values in ({"message": "Back at three"}, {"ends": str(add_to_date(now_datetime(), hours=3))}):
			with self.subTest(values=values):
				frappe.set_user(MERCHANT)
				self.assertEqual(shops.set_shop_state(TITLE, **values)["state"], "online")
				self.assertEqual(self.get_page(VISITOR, "/products")[0], 200)

	def test_a_shop_closed_again_does_not_open_at_the_hour_of_the_time_before(self):
		self.close(-1)
		closed = shops.set_shop_state(TITLE, "maintenance")
		self.assertEqual((closed["state"], closed["maintenance"]["ends"]), ("maintenance", None))
		self.close(2)
		self.assertIsNone(shops.set_shop_state(TITLE, "online")["maintenance"]["ends"])

	def test_a_store_closed_as_a_whole_shows_on_each_sheet(self):
		frappe.set_user("Administrator")
		set_gate(custom_maintenance=1)
		frappe.set_user(MERCHANT)
		sheet = shops.get_shop(TITLE)
		self.assertEqual(
			(sheet["state"], sheet["maintenance"]["on"], sheet["store_wide"]),
			("maintenance", True, ["maintenance"]),
		)


class TestTheThemesFields(ShopRulesCase):
	def test_a_request_with_no_shop_reads_no_shops_rule(self):
		self.save(login_required=1, buying="catalogue")
		for profile in (None, frappe._dict(name="ZZ Nobody", is_default=1)):
			with (
				self.subTest(profile=profile),
				patch.object(shops_module, "get_profile", return_value=profile),
			):
				frappe.set_user(VISITOR)
				self.assertIsNone(guest_gates.get_closure())
				self.assertFalse(guest_gates.takes_no_order())
