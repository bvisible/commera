from unittest.mock import patch

import frappe
from frappe.utils.data import today

from commera.api.storefront.browser_checkout import generate_quotation_for_cart
from commera.checkout import neo_payments  # //// Neoffice
from commera.checkout.cod import COD_PAYMENT_MODE
from commera.checkout.payments import open_checkout
from commera.checkout.prices import MARKET_FIELD, get_document_prices, is_priced_in
from commera.checkout.quotation import get_cart_quotation
from commera.checkout.refusals import CheckoutPriceChangedError
from commera.checkout.review import validate_cart_market
from commera.checkout.session import cart_needs_refresh, save_cart_quotation
from commera.commera.doctype.commera_cart.commera_cart import get_session_cart
from commera.discounts.cart_context import get_cart_context
from commera.discounts.codes import add_code
from commera.localization import pin_localization, resolve
from commera.localization.market_prices import MarketPrices
from commera.sdk import cart as cart_sdk

# //// Neoffice — see ignore_erp_rule_options.
from commera.tests import ignore_erp_rule_options, shop_discounts
from commera.tests.test_market_prices import MarketPriceTestCase, make_price_list
from commera.tests.test_markets import make_market
from commera.webshop_catalog import website_items  # //// Neoffice


class MarketCartTestCase(MarketPriceTestCase):
	"""A shopper's cart. Store items sell at 80 (sale) from 100; Gulf items at their market rates."""

	def setUp(self):
		super().setUp()
		self.make_exchange_rate()
		self.addCleanup(frappe.set_user, "Administrator")
		ignore_erp_rule_options(self)  # //// Neoffice

	def make_exchange_rate(self):
		# Named by date and currencies: an earlier test of the class may have made it.
		exchange = {
			"doctype": "Currency Exchange",
			"date": today(),
			"from_currency": self.currency,
			"to_currency": self.store_currency,
			"exchange_rate": 20,
			"for_selling": 1,
		}
		frappe.get_doc(exchange).insert(ignore_permissions=True, ignore_if_duplicate=True)

	def sign_in_shopper(self):
		user = {
			"doctype": "User",
			"email": f"zz-market-cart-{frappe.generate_hash(length=8)}@example.com",
			"first_name": "ZZ Market",
			"send_welcome_email": 0,
			"user_type": "Website User",
			"roles": [{"role": "Customer"}],
		}
		frappe.set_user(frappe.get_doc(user).insert(ignore_permissions=True).name)

	def item(self, label, **market_rates):
		return self.get_item_code(self.make_market_variant(label, **market_rates))

	def add(self, *item_codes):
		return cart_sdk.add_lines([{"item_code": item_code, "qty": 1} for item_code in item_codes])

	def lines(self, priced):
		return {line["item_code"]: line for line in priced["lines"]}

	def stored_cart(self):
		return frappe.db.get_value(
			"Commera Cart", get_session_cart().name, ["market", "discount_codes"], as_dict=True
		)

	def make_code(self, *item_codes, **fields):
		discount = {
			# //// Neoffice — the discounts of this test are ERPNext's records (tests/shop_discounts.py).
			"title": f"ZZ Market {frappe.generate_hash(length=6)}",
			"discount_type": "Amount Off Products",
			"applies_to": "Specific Products",
			"value_type": "Percentage",
			"value": 10,
			"currency": self.store_currency,
			"combines_with_product": 1,
			"targets": [
				{"role": "Applies To", "target_type": "Item", "target": item_code} for item_code in item_codes
			],
			**fields,
		}
		# //// Neoffice — the discounts of this test are ERPNext's records (tests/shop_discounts.py).
		name = shop_discounts.create(discount)
		return add_code(name, f"zz{frappe.generate_hash(length=8)}")

	def set_single(self, doctype, fieldname, value):
		previous = frappe.db.get_single_value(doctype, fieldname)
		self.addCleanup(self.write_single, doctype, fieldname, previous)
		self.write_single(doctype, fieldname, value)

	def write_single(self, doctype, fieldname, value):
		frappe.db.set_single_value(doctype, fieldname, value)
		frappe.clear_document_cache(doctype, doctype)


class TestCartPriceRule(MarketCartTestCase):
	def test_a_regular_only_line_sells_at_its_regular_rate_in_the_primary_market(self):
		regular_only = self.get_item_code(self.make_priced_variant("STOREREGULAR", default_rate=100))
		on_sale = self.item("STORESALE")
		self.sign_in_shopper()

		priced = self.add(regular_only, on_sale)

		lines = self.lines(priced)
		self.assertEqual((priced["market"], priced["currency"]), ("primary", self.store_currency))
		self.assertEqual((lines[regular_only]["price"], lines[regular_only]["rate"]), (100, 100))
		self.assertEqual((lines[on_sale]["price"], lines[on_sale]["rate"]), (80, 80))
		self.assertTrue(lines[regular_only]["available"] and lines[on_sale]["available"])
		self.assertEqual(priced["subtotal"], 180)

	def test_a_regular_only_line_sells_at_its_market_regular_rate(self):
		regular_only = self.item("GULFREGULAR", market_compare_at=400)
		on_sale = self.item("GULFSALE", market_sale=300, market_compare_at=400)
		self.sign_in_shopper()

		with self.in_market():
			priced = self.add(regular_only, on_sale)

		lines = self.lines(priced)
		self.assertEqual((priced["market"], priced["currency"]), ("gulf", self.currency))
		self.assertEqual(lines[regular_only]["rate"], 400)
		self.assertEqual((lines[on_sale]["price"], lines[on_sale]["rate"]), (300, 300))
		self.assertEqual(priced["subtotal"], 700)

	def test_an_item_in_neither_list_is_refused_by_product_and_size(self):
		route = self.make_priced_variant("NOPRICE", default_rate=None)
		store_unpriced = self.get_item_code(route)
		gulf_unpriced = self.item("GULFNOPRICE")
		self.sign_in_shopper()

		with self.assertRaises(frappe.ValidationError) as refused:
			self.add(store_unpriced)
		with self.in_market(), self.assertRaises(frappe.ValidationError) as refused_in_market:
			self.add(gulf_unpriced)

		self.assertIn(f"Display {route} - M is not available in this market", str(refused.exception))
		self.assertNotIn(store_unpriced, str(refused.exception))
		self.assertIn("is not available in this market", str(refused_in_market.exception))
		self.assertNotIn(gulf_unpriced, str(refused_in_market.exception))


class TestMarketSwitch(MarketCartTestCase):
	def test_a_switch_reprices_the_same_cart_and_flags_lines_the_market_does_not_price(self):
		priced_there = self.item("SWITCHPRICED", market_sale=300)
		not_priced_there = self.item("SWITCHUNPRICED")
		self.sign_in_shopper()
		cart_name = self.add(priced_there, not_priced_there)["name"]

		with self.in_market():
			priced = cart_sdk.get_priced_cart()

		lines = self.lines(priced)
		self.assertEqual(
			(priced["name"], priced["market"], priced["currency"]), (cart_name, "gulf", self.currency)
		)
		self.assertEqual((lines[priced_there]["rate"], lines[priced_there]["available"]), (300, True))
		self.assertEqual(
			(lines[not_priced_there]["amount"], lines[not_priced_there]["available"]), (0, False)
		)
		self.assertEqual(priced["subtotal"], 300)

	def test_a_read_saves_no_switch_and_the_next_change_does(self):
		item_code = self.item("SWITCHSAVE", market_sale=300)
		self.sign_in_shopper()
		self.add(item_code)

		frappe.form_dict["_country"] = "AE"
		self.addCleanup(frappe.form_dict.pop, "_country", None)
		frappe.local.request_cache.clear()
		self.assertEqual(cart_sdk.get_priced_cart()["currency"], self.currency)
		self.assertEqual(self.stored_cart().market, "primary")

		line_id = get_session_cart().lines[0].name
		cart_sdk.update_lines([{"line_id": line_id, "qty": 2}])

		self.assertEqual(self.stored_cart().market, "gulf")

	def test_a_code_that_takes_nothing_off_after_a_switch_is_dropped_with_its_reason(self):
		priced_there = self.item("CODEPRICED", market_sale=300)
		not_priced_there = self.item("CODEUNPRICED")
		kept = self.make_code(priced_there)
		dropped = self.make_code(not_priced_there)
		self.sign_in_shopper()
		self.add(priced_there, not_priced_there)
		cart_sdk.add_discount_code(kept)
		self.assertTrue(
			all(state["applied"] for state in cart_sdk.add_discount_code(dropped)["discount_codes"])
		)

		with self.in_market():
			priced = cart_sdk.get_priced_cart()
			self.assertEqual(self.stored_cart().discount_codes, f"{kept}\n{dropped}")
			cart_sdk.update_lines([{"line_id": get_session_cart().lines[0].name, "qty": 2}])

		states = {state["code"]: state for state in priced["discount_codes"]}
		self.assertTrue(states[kept]["applied"])
		self.assertFalse(states[kept]["removed"])
		self.assertEqual((states[dropped]["applied"], states[dropped]["removed"]), (False, True))
		self.assertIn("Nothing in your cart qualifies", states[dropped]["reason"])
		self.assertEqual(priced["discounts"], [{"label": kept, "amount": 30}])
		self.assertEqual(self.stored_cart().discount_codes, kept)


class TestMarketCheckout(MarketCartTestCase):
	def test_checkout_refuses_a_quotation_priced_in_another_market(self):
		item_code = self.item("CHECKOUTSWITCH", market_sale=300)
		self.sign_in_shopper()
		self.add(item_code)
		quotation = generate_quotation_for_cart({})

		with self.in_market():
			self.assertTrue(cart_needs_refresh(quotation))
			with self.assertRaises(CheckoutPriceChangedError):
				open_checkout(quotation, COD_PAYMENT_MODE)
			rebuilt = generate_quotation_for_cart({})

		self.assertEqual((rebuilt.name, rebuilt.currency), (quotation.name, self.currency))
		self.assertEqual(rebuilt.selling_price_list, self.market_sale)
		self.assertEqual((rebuilt.items[0].rate, rebuilt.total), (300, 300))

	def test_checkout_refuses_a_line_the_market_does_not_price(self):
		priced_there = self.item("CHECKOUTPRICED", market_sale=300)
		route = self.make_market_variant("CHECKOUTUNPRICED")
		self.sign_in_shopper()
		self.add(priced_there, self.get_item_code(route))

		with self.in_market():
			quotation = generate_quotation_for_cart({})
			with self.assertRaisesRegex(frappe.ValidationError, f"Display {route} - M is not available"):
				open_checkout(quotation, COD_PAYMENT_MODE)
			cart_sdk.remove_lines([get_session_cart().lines[1].name])
			validate_cart_market(generate_quotation_for_cart({}))

	# //// Neoffice — a product taken off sale while it waited in the cart of an account was still sold.
	def test_checkout_refuses_what_was_withdrawn_since_it_went_into_the_cart(self):
		kept, *others = (
			self.item(label)
			for label in (
				"CHECKOUTKEPT",
				"CHECKOUTDELETED",
				"CHECKOUTOFFLINE",
				"CHECKOUTUNTICKED",
				"CHECKOUTROW",
			)
		)
		ways = (
			self.delete_the_page,  # first: no quotation is made yet, the cart waits alone
			self.unpublish,
			self.untick_the_size,
			self.untick_the_size_of_a_shop_taken_over,
		)  # //// Neoffice — the last two may skip the test
		self.sign_in_shopper()
		for withdrawn, withdraw in zip(others, ways, strict=True):  # //// Neoffice
			with self.subTest(withdraw.__name__):
				self.add(kept, withdrawn)
				withdraw(withdrawn)

				with self.assertRaisesRegex(frappe.ValidationError, "is no longer for sale"):
					open_checkout(generate_quotation_for_cart({}), COD_PAYMENT_MODE)

				gone = next(row.name for row in get_session_cart().lines if row.item_code == withdrawn)
				cart_sdk.remove_lines([gone])
				validate_cart_market(generate_quotation_for_cart({}))

	# //// Neoffice — added: a seller's line of an article whose page is long gone.
	def test_checkout_sells_a_line_the_buyer_did_not_put_in_the_cart(self):
		kept, sold_by_hand = self.item("CHECKOUTKEPT"), self.item("CHECKOUTBYHAND")
		self.sign_in_shopper()
		self.add(kept)
		self.delete_the_page(sold_by_hand)

		neo_payments.refuse_withdrawn([kept, sold_by_hand])

	def unpublish(self, item_code):
		page = frappe.db.get_value("Color Size Item", {"item_code": item_code}, "parent")
		frappe.db.set_value("Style Attribute Variant", page, "is_published", 0)

	# //// Neoffice — added
	def delete_the_page(self, item_code):
		page = frappe.db.get_value("Color Size Item", {"item_code": item_code}, "parent")
		frappe.delete_doc("Style Attribute Variant", page, ignore_permissions=True)

	def untick_the_size(self, item_code):
		"""The merchant unticks one size: the page stays online for the others."""
		if not website_items.has_website_items():
			self.skipTest("no webshop Website Item on this site")
		product = f"ZZ-TICK-{frappe.generate_hash(length=8)}"
		frappe.db.set_value("Item", item_code, "variant_of", product)
		for code, published in ((product, 1), (item_code, 0)):
			frappe.db.delete("Website Item", {"item_code": code})
			row = frappe.get_doc({"doctype": "Website Item", "item_code": code, "published": published})
			row.name = f"ZZ-{frappe.generate_hash(length=10)}"
			row.db_insert()

	# //// Neoffice — added
	def untick_the_size_of_a_shop_taken_over(self, item_code):
		"""A job then takes its row off the page."""
		self.untick_the_size(item_code)
		frappe.db.delete("Color Size Item", {"item_code": item_code})

	def test_a_regular_only_line_keeps_its_rate_and_adds_no_sale_price(self):
		regular_only = self.get_item_code(self.make_priced_variant("CHECKOUTREGULAR", default_rate=100))
		self.set_single("Stock Settings", "auto_insert_price_list_rate_if_missing", 1)
		self.sign_in_shopper()
		self.add(regular_only)

		quotation = generate_quotation_for_cart({})
		save_cart_quotation(get_cart_quotation())

		quotation.reload()
		self.assertEqual((quotation.items[0].price_list_rate, quotation.items[0].rate), (100, 100))
		self.assertEqual(quotation.total, 100)
		sale_rows = {"item_code": regular_only, "price_list": self.sale_price_list}
		self.assertFalse(frappe.db.exists("Item Price", sale_rows))

	def test_the_primary_market_checkout_is_not_refused(self):
		item_code = self.item("CHECKOUTSTORE")
		self.sign_in_shopper()
		self.add(item_code)

		quotation = generate_quotation_for_cart({})

		validate_cart_market(quotation)
		self.assertEqual((quotation.currency, quotation.total), (self.store_currency, 80))


class TestMarketsSharingASaleList(MarketCartTestCase):
	"""Twin shares Gulf's sale list and currency; Store Twin shares the store's. Each has its own
	compare-at list, so only the stored market tells them apart."""

	def setUp(self):
		super().setUp()
		self.twin_compare_at = make_price_list("Twin Compare", self.currency)
		self.store_twin_compare_at = make_price_list("Store Twin Compare", self.store_currency)
		make_market(
			"Twin",
			["Saudi Arabia"],
			"ar",
			["en"],
			handle="twin",
			sale_price_list=self.market_sale,
			compare_at_price_list=self.twin_compare_at,
		)
		make_market(
			"Store Twin",
			["Oman"],
			"ar",
			["en"],
			handle="storetwin",
			sale_price_list=self.sale_price_list,
			compare_at_price_list=self.store_twin_compare_at,
		)

	def test_a_switch_to_a_market_on_the_same_sale_list_reprices_the_cart(self):
		regular_only = self.item("TWINREGULAR", market_compare_at=400)
		self.make_item_price(regular_only, self.twin_compare_at, 500)
		self.sign_in_shopper()
		with self.in_market():
			self.add(regular_only)
			quotation = generate_quotation_for_cart({})

		with self.in_twin():
			self.assertTrue(cart_needs_refresh(quotation))
			with self.assertRaises(CheckoutPriceChangedError):
				validate_cart_market(quotation)
			rebuilt = generate_quotation_for_cart({})
			validate_cart_market(rebuilt)

		self.assertEqual((quotation.commera_market, quotation.items[0].rate), ("gulf", 400))
		self.assertEqual((rebuilt.name, rebuilt.commera_market), (quotation.name, "twin"))
		self.assertEqual((rebuilt.items[0].rate, rebuilt.total), (500, 500))

	def test_a_switch_from_the_primary_market_to_one_on_its_sale_list_reprices_the_cart(self):
		regular_only = self.get_item_code(self.make_priced_variant("STORETWINREGULAR", default_rate=100))
		self.make_item_price(regular_only, self.store_twin_compare_at, 150)
		self.sign_in_shopper()
		self.add(regular_only)
		quotation = generate_quotation_for_cart({})

		with self.in_store_twin():
			self.assertTrue(cart_needs_refresh(quotation))
			rebuilt = generate_quotation_for_cart({})

		self.assertEqual((quotation.commera_market, quotation.items[0].rate), ("primary", 100))
		self.assertEqual((rebuilt.commera_market, rebuilt.currency), ("storetwin", self.store_currency))
		self.assertEqual(rebuilt.items[0].rate, 150)

	def test_sale_status_reads_the_market_the_cart_was_priced_in(self):
		# On sale in Gulf (300 from 400); Twin has no compare-at rate, so 300 is its full price.
		item_code = self.item("TWINSALE", market_sale=300, market_compare_at=400)
		code = self.make_code(item_code, exclude_sale_items=1)
		self.sign_in_shopper()
		with self.in_market():
			self.add(item_code)
			in_gulf = generate_quotation_for_cart({})
			self.assertTrue(get_cart_context(in_gulf).is_on_sale(item_code))
		with self.in_twin():
			in_twin = generate_quotation_for_cart({})
			self.assertFalse(get_cart_context(in_twin).is_on_sale(item_code))
			priced = cart_sdk.add_discount_code(code)

		self.assertEqual(priced["discounts"], [{"label": code, "amount": 30}])

	def test_a_document_with_no_market_reads_the_store_lists(self):
		item_code = self.item("STAFFSALE")
		staff_made = frappe.new_doc("Quotation", selling_price_list=self.market_sale, currency=self.currency)

		prices = get_document_prices(staff_made)

		self.assertEqual((prices.handle, prices.sale_price_list), ("primary", self.sale_price_list))
		self.assertTrue(get_cart_context(staff_made).is_on_sale(item_code))

	def in_twin(self):
		return pin_localization(resolve("/en-sa/")[0])

	def in_store_twin(self):
		return pin_localization(resolve("/en-om/")[0])


class TestBeforeMigrate(MarketCartTestCase):
	"""Code deployed before migrate syncs the new fields."""

	def test_a_cart_without_the_market_field_moves_to_a_market(self):
		cart = frappe.new_doc("Commera Cart")
		cart.__dict__.pop("market", None)

		cart.move_to_market("gulf")

		self.assertEqual(cart.market, "gulf")

	def test_a_quotation_without_the_market_field_matches_on_its_lists(self):
		quotation = frappe.new_doc("Quotation", selling_price_list=self.market_sale, currency=self.currency)
		meta = frappe.get_meta("Quotation")
		has_field = meta.has_field

		with (
			self.in_market(),
			patch.object(type(meta), "has_field", lambda m, name: name != MARKET_FIELD and has_field(name)),
		):
			self.assertTrue(is_priced_in(quotation, MarketPrices.current()))
