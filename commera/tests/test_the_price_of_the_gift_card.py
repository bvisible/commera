# //// Neoffice — added file (no upstream equivalent)
"""The amount of a gift card is the buyer's choice among those of its settings. The price list is also the till's, where the card
stays at 0.00 for the till to ask the amount: the shop sells it all the same, and writes nothing there."""

from unittest import skipUnless
from unittest.mock import patch

import frappe
from erpnext.stock import get_item_details
from frappe.tests import IntegrationTestCase
from frappe.utils.data import flt

from commera.api.admin import gift_cards as api
from commera.api.admin.catalog import get_products
from commera.api.admin.fulfilment import record_payment
from commera.api.admin.price_gap import get_wholesale_price_gap
from commera.b2b.neo_quotes import read_request
from commera.b2b.quote_request_page import describe_product
from commera.checkout import item_price_guard
from commera.commera_loyalty import account, card_price, ledger
from commera.localization.market_prices import MarketPrices
from commera.patches import give_the_gift_card_its_price_back
from commera.quick_order import get_rates as get_quick_rates
from commera.sdk import cart as cart_sdk
from commera.sdk import catalog, checkout
from commera.search import price_markets, price_sync
from commera.tests import test_the_condition_is_on_the_website_item as sleep
from commera.tests.refund_support import create_refund_payment_entry
from commera.tests.shop_sheet_support import use_sheets
from commera.tests.test_buyer_price_list import ensure_address_template
from commera.tests.test_checkout_charges import ShippingRuleTestCase
from commera.tests.test_offline_payments import TRANSFER, make_staff
from commera.tests.test_sdk_checkout import BILLING_ADDRESS
from commera.tests.test_shown_prices import ShownPriceCase
from commera.webshop_catalog import migration, shop_sheet
from commera.webshop_catalog.storefront import find_unpriced_sizes

SETTINGS = "Commera Gift Card Settings"
HAS_THE_TILL = "pos_next" in frappe.get_installed_apps()
# The base price of an article, which our theme keeps beside the lists of the ERP.
HAS_A_BASE_PRICE = "neoffice_theme" in frappe.get_installed_apps() and frappe.get_meta("Item").has_field(
	"view_item_price"
)
IN_THE_LIST = {"at zero": 0, "without a price": None, "at a price of the till": 30}


def sell_as_card(item_code: str, **values):
	"""The merchant's settings of the gift card, saved as his screen saves them."""
	settings = frappe.get_single(SETTINGS)
	offered = {"amounts": "100, 50", "allow_custom_amount": 1, "min_amount": 20, "max_amount": 300}
	settings.update({"gift_card_item": item_code, "valid_months": 24, **offered, **values})
	settings.save(ignore_permissions=True)


def write_price(item_code: str, rate: float | None, *price_lists):
	"""What the ERP has for the item in these lists: a rate, or nothing."""
	for price_list in {*price_lists} - {None}:
		where = {"item_code": item_code, "price_list": price_list}
		frappe.db.delete("Item Price", where)
		if rate is not None:
			price = frappe.get_doc({"doctype": "Item Price", "price_list_rate": rate, "selling": 1, **where})
			if frappe.db.get_value("Item", item_code, "has_variants"):
				price.db_insert()  # ERPNext refuses one today, and older sites have some
			else:
				price.insert(ignore_permissions=True)


def read_prices(item_code: str) -> dict:
	fields = ["price_list", "price_list_rate"]
	return dict(frappe.get_all("Item Price", {"item_code": item_code}, fields, as_list=True))


def make_till(cashier: str, company: str, price_list: str) -> str:
	"""A till of this company that sells at this list, and its cashier."""

	def find(doctype, **filters):
		return frappe.db.get_value(doctype, {"company": company, "is_group": 0, **filters}, "name")

	frappe.get_doc("User", cashier).add_roles("POSNext Cashier")
	# Of its own: the one ERPNext makes has the name of the site's language.
	cash = frappe.new_doc("Mode of Payment")
	cash.update({"mode_of_payment": f"ZZ Card Cash {frappe.generate_hash(length=6)}", "type": "Cash"})
	cash.append("accounts", {"company": company, "default_account": find("Account", account_type="Cash")})
	cash.insert(ignore_permissions=True)
	profile = {
		"doctype": "POS Profile",
		"name": f"ZZ Card Till {frappe.generate_hash(length=6)}",
		"company": company,
		"currency": frappe.get_cached_value("Company", company, "default_currency"),
		"warehouse": find("Warehouse"),
		"selling_price_list": price_list,
		"cost_center": find("Cost Center"),
		"write_off_account": find("Account", root_type="Expense"),
		"write_off_cost_center": find("Cost Center"),
		"write_off_limit": 1,
		"payments": [{"mode_of_payment": cash.name, "default": 1}],
		"applicable_for_users": [{"user": cashier}],
	}
	return frappe.get_doc(profile).insert(ignore_permissions=True).name


def read_at_the_till(till: str, cashier: str, item_code: str) -> float:
	"""The rate the till has for an item found by its code: it asks the cashier for the amount at 0."""
	from pos_next.api.items import get_items

	user = frappe.session.user
	frappe.set_user(cashier)
	try:
		found = get_items(till, search_term=item_code)
	finally:
		frappe.set_user(user)
	[item] = [row for row in found if row["item_code"] == item_code]
	return flt(item.get("price_list_rate") or item.get("rate"))


class CardInTheShopCase(ShownPriceCase):
	"""`self.second` is the page of the card; `self.variant` that of another product."""

	def setUp(self):
		super().setUp()
		self.card, self.other = self.second_size, self.size_item_codes[0]
		# A card is on no shelf.
		frappe.db.set_value("Item", self.card, "is_stock_item", 0)
		frappe.clear_document_cache("Item", self.card)
		sell_as_card(self.card)
		self.list_card_at(0)

	def list_card_at(self, rate, item_code=None):
		write_price(item_code or self.card, rate, self.default_price_list, self.sale_price_list)
		self.refresh()

	def in_each_list(self, check):
		for says, rate in IN_THE_LIST.items():
			with self.subTest(says):
				self.list_card_at(rate)
				check()


class TestTheCardIsSoldAtItsAmounts(CardInTheShopCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		use_sheets(cls)

	def test_the_page_the_card_of_the_product_and_the_lists_say_its_smallest_amount(self):
		def check():
			self.assertEqual(self.read_page()[self.card], (50, None))
			self.assertEqual(self.read_card(), (50, None))
			self.assertEqual(self.list_pages(min_price=45, max_price=55), [self.second.name])
			self.assertEqual(self.list_pages(max_price=45), [self.variant.name])
			self.assertEqual(self.list_pages("price_high"), [self.second.name, self.variant.name])

		self.in_each_list(check)

	def test_a_free_amount_alone_starts_at_the_smallest_one(self):
		sell_as_card(self.card, amounts="")
		self.list_card_at(0)
		self.assertEqual((self.read_page()[self.card], self.read_card()), ((20, None), (20, None)))

	def test_what_reads_a_price_outside_the_page_says_the_same(self):
		def check():
			prices = MarketPrices.current()
			self.assertEqual(prices.get_unavailable([self.card]), set())
			self.assertEqual(get_quick_rates([self.card], prices), {self.card: (50, None)})
			[item] = catalog.get_items([self.card]).values()
			self.assertEqual((item["price"], item["list_price"]), (50, None))

		self.in_each_list(check)

	def test_the_search_index_holds_it(self):
		def check():
			markets = {price_markets.SHOP_WIDE: MarketPrices.of(None)}
			sizes = {self.second.name: [{"item_code": self.card}]}
			one = price_markets.prices_for_variants([self.second.name], sizes, markets)
			product = frappe.qb.DocType(price_markets.PRODUCT_DOCTYPE)
			products = frappe.qb.from_(product).select(product.name).where(product.name == self.second.name)
			for read in (one, price_markets.all_card_prices(products, markets)):
				shown = read[self.second.name][price_markets.SHOP_WIDE]
				self.assertEqual((shown["effective_price"], shown["has_discount"]), (50, 0))

		self.in_each_list(check)

	def test_the_card_alone_needs_no_price(self):
		"""Another item at zero, or without a price, stays as it was."""
		self.list_card_at(None, self.other)
		prices = MarketPrices.current()
		self.assertEqual(prices.get_unavailable([self.card, self.other]), {self.other})
		self.assertEqual(find_unpriced_sizes([self.card, self.other]), {self.other})
		self.list_card_at(0, self.other)
		self.assertEqual(prices.get_base_rates([self.other])[0], {self.other: 0})
		self.assertEqual(find_unpriced_sizes([self.card, self.other]), {self.other})

	def test_a_shop_that_sells_no_card_reads_its_lists(self):
		self.list_card_at(None)
		sell_as_card(self.card, gift_card_item=None)
		self.refresh()
		self.assertEqual(MarketPrices.current().get_unavailable([self.card]), {self.card})
		self.assertEqual(self.read_page()[self.card], (None, None))

	def test_an_item_that_is_the_card_no_more_is_not_given_away(self):
		"""Its list is read again, where it is at 0.00 for the tills, by its own price or its template's: its page leaves the shop."""
		for own, of_the_template, online in (
			(30, None, 1),
			(0, None, 0),
			(None, 0, 0),
			(30, 0, 1),
			(None, None, 1),
		):
			with self.subTest(own=own, of_the_template=of_the_template):
				sell_as_card(self.card)
				self.put_online()
				self.list_card_at(of_the_template, self.second_template)
				self.list_card_at(own)
				sell_as_card(self.card, gift_card_item=None)
				self.assertEqual(self.is_online(), online)

	def test_the_one_whose_price_is_on_request_stays(self):
		shop_sheet.write_item(self.card, {"price_on_request": 1})
		sell_as_card(self.card, gift_card_item=None)
		self.assertEqual(self.is_online(), 1)

	def test_the_settings_of_a_takeover_undone_alone_give_no_card_away(self):
		"""The merchant's settings are not saved there, and the pages of the shop still sell."""
		former = {"gift_card_item": None}
		self.keep_journal({"settings": {}, "products": {"created": {}}, "gift_card_settings": former})
		migration.rollback(["settings"])
		self.assertEqual(self.is_online(), 0)

	def test_a_price_put_back_by_the_update_gives_no_article_away(self):
		"""The takeover raised it as the card of the shop, and the merchant has chosen another one since."""
		where = {"item_code": self.card, "price_list": self.default_price_list}
		self.list_card_at(50)
		price = frappe.db.get_value("Item Price", where)
		frappe.db.set_single_value(SETTINGS, "gift_card_item", None)
		self.keep_journal({"gift_card_prices": {price: {"old": 0.0, "written": 50.0}}})
		give_the_gift_card_its_price_back.execute()
		self.assertEqual((read_prices(self.card)[self.default_price_list], self.is_online()), (0, 0))

	def keep_journal(self, journal: dict):
		commit = patch.object(frappe.db, "commit")
		commit.start()
		self.addCleanup(commit.stop)
		self.addCleanup(migration.save_journal, migration.get_journal())
		migration.save_journal(journal)

	def is_online(self) -> int:
		return frappe.db.get_value("Style Attribute Variant", self.second.name, "is_published")

	def put_online(self):
		frappe.db.set_value("Style Attribute Variant", self.second.name, "is_published", 1)

	def test_a_quote_names_an_amount_the_shop_offers_or_leaves_it_to_the_merchant(self):
		"""The link of its page names none."""

		def ask(amount):
			attributes = {"gift_card_amount": amount} if amount else None
			return read_request([{"item_code": self.card, "qty": 1, "attributes": attributes}])

		for amount in (10, 301):
			with self.subTest(amount=amount), self.assertRaises(frappe.ValidationError):
				ask(amount)
		self.assertEqual(ask(75).on_request, set())
		self.assertEqual(ask(None).on_request, {self.card})
		self.assertTrue(describe_product(self.card, 1)["on_request"])
		if shop_sheet.has_field(shop_sheet.PRICE_ON_REQUEST):
			shop_sheet.write_item(self.card, {shop_sheet.PRICE_ON_REQUEST: 1})
			self.refresh()
			self.assertEqual(ask(None).on_request, {self.card})

	def test_a_card_the_merchant_set_on_request_stays_so(self):
		if not shop_sheet.has_field(shop_sheet.PRICE_ON_REQUEST):
			self.skipTest("this site has no price on request")
		shop_sheet.write_item(self.card, {shop_sheet.PRICE_ON_REQUEST: 1})
		self.refresh()
		self.assertEqual(self.read_page()[self.card], (None, None))
		self.assertEqual(MarketPrices.current().get_unavailable([self.card]), {self.card})

	def test_the_card_is_never_on_request_for_want_of_a_price(self):
		def check():
			route = frappe.db.get_value("Style Attribute Variant", self.second.name, "route")
			page = catalog.get_product(route)
			self.assertFalse(page.get("price_on_request"))
			self.assertTrue(page["available"])

		self.in_each_list(check)

	def test_a_list_in_another_currency_does_not_sell_it(self):
		"""The card holds the company's money."""
		other = self.make_list("Elsewhere", currency=self.get_another_currency())
		self.assertEqual(self.sell_from(other).get_unavailable([self.card]), {self.card})
		page = {self.second.name: [{"item_code": self.card}]}
		read = price_markets.prices_for_variants(list(page), page, {"zz": self.sell_from(other)})
		self.assertEqual(read, {self.second.name: {}})
		same = self.make_list("Here")
		self.assertEqual(self.sell_from(same).get_base_rates([self.card]), ({self.card: 50}, {}))

	def get_another_currency(self) -> str:
		own = frappe.db.get_value("Price List", self.default_price_list, "currency")
		return "USD" if own != "USD" else "EUR"

	def make_list(self, name, currency=None):
		listed = {"doctype": "Price List", "price_list_name": f"ZZ {name} {self.suffix}", "enabled": 1}
		currency = currency or frappe.db.get_value("Price List", self.default_price_list, "currency")
		return frappe.get_doc({**listed, "currency": currency, "selling": 1}).insert().name

	def sell_from(self, price_list) -> MarketPrices:
		currency = frappe.db.get_value("Price List", price_list, "currency")
		return MarketPrices("zz", False, price_list, None, currency)

	def test_the_merchant_reads_it_too(self):
		"""His list of products, his filter « To complete » and what a list of resellers leaves out."""
		wholesale = self.make_list("Resellers")
		with patch("commera.api.admin.price_gap.is_b2b_enabled", return_value=True):
			self.list_card_at(None)
			before = get_wholesale_price_gap(wholesale)["unpriced"]
			sell_as_card(self.card, gift_card_item=None)
			self.assertEqual(get_wholesale_price_gap(wholesale)["unpriced"], before + 1)
		sell_as_card(self.card)
		self.list_card_at(0)
		[row] = get_products(search=self.second_template)["products"]
		self.assertEqual((row["price_from"], row["price_to"], row["compare_at"]), (50, 100, None))


class TestWhatTheSettingsWrite(CardInTheShopCase):
	def test_saving_the_settings_leaves_the_price_lists_alone(self):
		for rate in IN_THE_LIST.values():
			self.list_card_at(rate)
			before = read_prices(self.card)
			for amounts in ([10, 75], [100, 150]):
				with self.subTest(rate=rate, amounts=amounts), self.set_user(make_staff()):
					api.save_gift_card_settings({"amounts": amounts})
				self.assertEqual(read_prices(self.card), before)

	def test_the_card_the_shop_makes_costs_nothing_in_the_list(self):
		"""0.00 and not nothing: ERPNext adds the price a line is sold at where a list has none (its Stock Settings), and the
		next card would cost that."""
		sell_as_card(self.card, gift_card_item=None, amounts="")
		with self.set_user(make_staff()):
			made = api.start_gift_card()["item"]
		self.assertEqual(set(read_prices(made).values()), {0})
		self.assertEqual(flt(frappe.db.get_value("Item", made, "standard_rate")), 0)
		self.assertEqual(find_unpriced_sizes([made]), set())

	def test_new_amounts_are_shown_at_once(self):
		self.assertEqual(self.read_page()[self.card][0], 50)
		with patch.object(price_sync, "queue_price_reindex") as reindex:
			sell_as_card(self.card, amounts="30, 60")
		told = {price for call in reindex.call_args_list for price in call.args[0]}
		self.assertEqual(told, {(self.card, name) for name in MarketPrices.of(None).price_lists})
		with self.cache_on():
			self.assertEqual(self.read_page()[self.card][0], 30)
			sell_as_card(self.card, amounts="40, 60")
			frappe.db.after_commit.run()
			self.forget_the_request()
			self.assertEqual(self.read_page()[self.card][0], 40)

	def test_no_sale_of_the_erp_prices_the_card(self):
		"""ERPNext writes the rate of a line in a list without a price, or over it (its Stock Settings): the till would ask the
		amount of the next card no more."""
		for hook in ("before_request", "before_job"):
			self.assertIn("commera.commera_loyalty.card_price.guard_price_lists", frappe.get_hooks(hook))
		item_price_guard.install_guard()
		card_price.guard_price_lists()
		for box in ("auto_insert_price_list_rate_if_missing", "update_existing_price_list_rate"):
			frappe.db.set_single_value("Stock Settings", box, 1)
		frappe.clear_document_cache("Stock Settings", "Stock Settings")
		self.addCleanup(frappe.clear_document_cache, "Stock Settings", "Stock Settings")

		def sell(item_code):
			line = {"item_code": item_code, "rate": 40, "price_list_rate": 40, "stock_uom": "Nos"}
			sold_at = {"price_list": self.default_price_list, "currency": self.get_currency()}
			# Its keys are attributes, and one it does not have reads None: a plain dict in Frappe 15, ItemDetailsCtx in 16.
			get_item_details.insert_item_price(frappe._dict(line, **sold_at, conversion_factor=1))

		for rate in IN_THE_LIST.values():
			for item_code, sold_at in ((self.card, rate), (self.other, 40)):
				with self.subTest(rate=rate, item_code=item_code):
					self.list_card_at(rate, item_code)
					sell(item_code)
					self.assertEqual(read_prices(item_code).get(self.default_price_list), sold_at)

	def get_currency(self) -> str:
		return frappe.db.get_value("Price List", self.default_price_list, "currency")


class CardOrderCase(ShippingRuleTestCase):
	def setUp(self):
		super().setUp()
		from commera.api.admin.payments import save_payment_integration
		from commera.tests.test_swiss_payments import ensure_bank_account

		self.addCleanup(setattr, frappe.flags, "mute_emails", frappe.flags.mute_emails)
		frappe.flags.mute_emails = True
		ensure_bank_account()
		ensure_address_template()
		self.shelf = frappe.db.get_value("Warehouse", {"company": self.company, "is_group": 0})
		self.set_settings(
			shipping_rule=None, cod_enabled=0, custom_checkout_terms=None, ecommerce_warehouse=self.shelf
		)
		frappe.db.set_value("Pricing Rule", {"disable": 0}, "disable", 1)  # the site's own
		for fieldname in ("mode_of_payment", "only_customer_group", "payment_terms_template"):
			frappe.db.set_single_value("Transfer Before Shipping Payment Settings", fieldname, None)
		save_payment_integration("transfer_before_shipping", 1, {})
		self.card = self.create_item(sale_rate=None, is_stock_item=0)
		self.list_item(self.card)
		sell_as_card(self.card)

	def buy(self, amount) -> "frappe.model.document.Document":
		"""The shopper chooses an amount on the page of the card, and pays by transfer."""
		with self.set_user(self.shopper):
			line = {"item_code": self.card, "qty": 1, "attributes": {"gift_card_amount": str(amount)}}
			cart = cart_sdk.add_lines([line])
			self.assertEqual([row["rate"] for row in cart["lines"]], [amount])
			self.assertTrue(cart["lines"][0]["available"])
			state = checkout.set_addresses(BILLING_ADDRESS)
			self.assertEqual(state["summary"]["total"], amount)
			session = checkout.start_payment(TRANSFER, amount, state["version"])
			name = checkout.complete(session["reference_id"])["order"]["name"]
		return frappe.get_doc("Sales Order", name)

	def read_cards(self, order) -> list[float]:
		return [
			flt(frappe.db.get_value("Coupon Code", card, ledger.BALANCE))
			for card in account.get_sold_cards(order.name)
		]


class TestACardBought(CardOrderCase):
	def test_a_card_is_bought_at_the_amount_chosen_and_given_back_at_that_amount(self):
		for says, rate in IN_THE_LIST.items():
			write_price(self.card, rate, self.default_price_list, self.sale_price_list)
			before = read_prices(self.card)
			for amount in (50, 75):  # one the shop offers, then one the shopper writes
				with self.subTest(says, amount=amount):
					order = self.buy(amount)
					self.assertEqual((order.grand_total, order.items[0].rate), (amount, amount))
					self.assertEqual(self.read_cards(order), [])

					with self.set_user(make_staff()):
						record_payment(order.name, amount, "Wire Transfer")
					self.assertEqual(self.read_cards(order), [amount])

					with self.set_user(make_staff()):
						entry = create_refund_payment_entry(order.name)
					self.assertEqual(frappe.db.get_value("Payment Entry", entry, "paid_amount"), amount)
					self.assertEqual(self.read_cards(order), [0])
			self.assertEqual(read_prices(self.card), before)

	def test_a_card_waiting_in_a_cart_is_not_given_once_the_item_is_the_card_no_more(self):
		write_price(self.card, 0, self.default_price_list, self.sale_price_list)
		line = {"item_code": self.card, "qty": 1, "attributes": {"gift_card_amount": "50"}}
		with self.set_user(self.shopper):
			cart_sdk.add_lines([line])
		sell_as_card(self.card, gift_card_item=None)
		with self.set_user(self.shopper), self.assertRaises(frappe.ValidationError):
			state = checkout.set_addresses(BILLING_ADDRESS)
			checkout.start_payment(TRANSFER, state["summary"]["total"], state["version"])
		self.assertFalse(frappe.db.exists("Sales Order Item", {"item_code": self.card}))


@skipUnless(HAS_THE_TILL, "the till is POS Next")
class TestTheTillAsksTheAmount(CardOrderCase):
	"""At a rate of 0.00 the till opens its pad and the cashier types the amount; above, it sells at that rate."""

	def setUp(self):
		super().setUp()
		write_price(self.card, 0, self.default_price_list, self.sale_price_list)
		self.cashier = make_staff()
		self.till = make_till(self.cashier, self.company, self.sale_price_list)

	def read_at_the_till(self, item_code) -> float:
		return read_at_the_till(self.till, self.cashier, item_code)

	def test_the_till_reads_nothing_after_the_settings_are_saved_nor_for_a_new_card(self):
		self.assertEqual(self.read_at_the_till(self.card), 0)
		with self.set_user(self.cashier):
			api.save_gift_card_settings({"amounts": [10, 75]})
		self.assertEqual(self.read_at_the_till(self.card), 0)
		sell_as_card(self.card, gift_card_item=None)
		with self.set_user(self.cashier):
			made = api.start_gift_card()["item"]
		self.assertEqual(self.read_at_the_till(made), 0)

	def test_the_till_still_reads_the_price_of_another_article(self):
		self.assertGreater(self.read_at_the_till(self.item), 0)


class TestAPriceTheShopWrote(IntegrationTestCase):
	"""An update puts back what an earlier takeover wrote in the list, and nothing the merchant changed since."""

	LIST = "ZZ Card List"

	def setUp(self):
		commit = patch.object(frappe.db, "commit")
		commit.start()
		self.addCleanup(commit.stop)
		if not frappe.db.exists("Price List", self.LIST):
			listed = {"doctype": "Price List", "price_list_name": self.LIST, "currency": "CHF", "selling": 1}
			frappe.get_doc({**listed, "enabled": 1}).insert(ignore_permissions=True)
		migration.save_journal({})

	def make_price(self, rate) -> str:
		item = {"doctype": "Item", "item_code": f"ZZ-CARD-{frappe.generate_hash(length=8)}"}
		group = frappe.db.get_value("Item Group", {"is_group": 0})
		code = frappe.get_doc({**item, "item_group": group, "stock_uom": "Nos"}).insert().name
		price = {"doctype": "Item Price", "item_code": code, "price_list": self.LIST}
		return frappe.get_doc({**price, "price_list_rate": rate}).insert().name

	def get_rate(self, name) -> float | None:
		return frappe.db.get_value("Item Price", name, "price_list_rate")

	def test_the_update_puts_back_the_price_it_wrote_and_that_one_only(self):
		raised, made, his, gone = (self.make_price(rate) for rate in (10, 10, 25, 10))
		noted = {
			raised: {"old": 0.0, "written": 10.0},
			made: {"old": None, "written": 10.0},
			his: {"old": 0.0, "written": 10.0},
			gone: {"old": 0.0, "written": 10.0},
		}
		frappe.delete_doc("Item Price", gone)
		journal = {"settings": {}, "gift_card_prices": noted}
		migration.save_journal(journal)

		give_the_gift_card_its_price_back.execute()

		self.assertEqual([self.get_rate(name) for name in (raised, made, his, gone)], [0, None, 25, None])
		self.assertNotIn("gift_card_prices", migration.get_journal())
		frappe.db.set_value("Item Price", raised, "price_list_rate", 10)  # he types it himself
		give_the_gift_card_its_price_back.execute()
		migration.rollback(["settings"])
		self.assertEqual(self.get_rate(raised), 10)

	def test_the_search_shows_the_amounts_of_the_card_after_the_update(self):
		"""An update says nothing to the index of what it changes: it is built again, where a card is sold."""
		for card, times in ((None, 0), ("ZZ-CARD", 1)):
			with (
				self.subTest(card=card),
				patch("commera.commera_loyalty.sales.get_card_item", return_value=card),
				patch("commera.search.build.enqueue_full_rebuild") as rebuild,
			):
				give_the_gift_card_its_price_back.execute()
				self.assertEqual(rebuild.call_count, times)

	def test_the_price_made_by_the_first_takeovers_goes_too(self):
		"""They noted the rows they made, not at what rate: one saved again since is the merchant's."""
		made, his = self.make_price(10), self.make_price(10)
		price = frappe.get_doc("Item Price", his)
		price.price_list_rate = 25
		price.save()
		rows = {"gift_card_price": [made, his], "trust": []}
		migration.save_journal({"settings": {}, "settings_rows": rows})
		give_the_gift_card_its_price_back.execute()
		self.assertEqual((self.get_rate(made), self.get_rate(his)), (None, 25))
		self.assertEqual(migration.get_journal()["settings_rows"], {"trust": []})

	def take_back(self, back, *raised):
		noted = {name: {"old": 0.0, "written": 10.0} for name in raised}
		migration.save_journal({"settings": {}, "gift_card_prices": noted})
		back()

	BACK = (give_the_gift_card_its_price_back.execute, lambda: migration.rollback(["settings"]))

	def test_the_erp_hears_of_the_price_put_back(self):
		"""What it keeps of a price elsewhere follows the document, not the row."""
		for back in self.BACK:
			raised, heard = self.make_price(10), {}
			with (
				self.subTest(back=back),
				patch(
					"commera.storefront.cache.bump_prices",
					lambda doc, *_: heard.update({doc.name: doc.price_list_rate}),
				),
			):
				self.take_back(back, raised)
				self.assertEqual(heard, {raised: 0})

	@skipUnless(HAS_A_BASE_PRICE, "the theme keeps the base price of an article")
	def test_the_base_price_of_the_card_follows(self):
		frappe.db.set_single_value("Selling Settings", "selling_price_list", self.LIST)
		for back in self.BACK:
			with self.subTest(back=back):
				raised = self.make_price(10)
				card = frappe.db.get_value("Item Price", raised, "item_code")
				self.assertEqual(frappe.db.get_value("Item", card, "view_item_price"), 10)
				self.take_back(back, raised)
				self.assertEqual(frappe.db.get_value("Item", card, "view_item_price"), 0)

	def test_a_price_the_erp_would_refuse_today_is_put_back_all_the_same(self):
		"""Its list is off since: neither an update nor a way back stops there, and the row keeps the rest."""
		for back in self.BACK:
			with self.subTest(back=back):
				raised = self.make_price(10)
				frappe.db.set_value("Item Price", raised, "item_name", "As it was")
				frappe.db.set_value("Price List", self.LIST, "enabled", 0)
				self.take_back(back, raised)
				frappe.db.set_value("Price List", self.LIST, "enabled", 1)
				kept = frappe.db.get_value("Item Price", raised, ["price_list_rate", "item_name"])
				self.assertEqual(kept, (0, "As it was"))

	def test_a_shop_updated_in_its_sleep_has_it_back_when_it_wakes_up(self):
		"""Its patches are marked as done there, and none is run."""
		raised = self.make_price(10)
		migration.save_journal({"gift_card_prices": {raised: {"old": 0.0, "written": 10.0}}})
		sleep.TestWhatTheItemSaid.wake_up(self)
		self.assertEqual(self.get_rate(raised), 0)

	def test_a_site_without_a_takeover_is_left_alone(self):
		price = self.make_price(10)
		give_the_gift_card_its_price_back.execute()
		self.assertEqual((self.get_rate(price), migration.get_journal()), (10, {}))
