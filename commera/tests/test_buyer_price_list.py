# //// Neoffice — added file (no upstream equivalent)
"""Which price a buyer pays: their own list (record, then group), else the shop's, else a reseller's default
wholesale list. The page, the cart, its document and the quick order say the same."""

import sys
from types import ModuleType
from unittest.mock import patch

import frappe
from frappe.utils.nestedset import get_root_of

from commera import account_menu, quick_order
from commera.api.storefront import checkout as checkout_api
from commera.api.storefront import wholesale as wholesale_api
from commera.b2b.quotes import is_buyer_for_quote
from commera.b2b.settings import get_b2b_context
from commera.cart_prices import get_document_prices
from commera.cart_stock import get_cart_price
from commera.core import get_cart_quotation, get_party
from commera.localization.market_prices import MarketPrices
from commera.sdk import cart as cart_sdk
from commera.storefront_cache import is_retail_cache_user
from commera.tests import test_cart_checkout
from commera.tests.guest_gate_support import VISITOR
from commera.tests.shop_support import use_shop
from commera.tests.test_b2b import BILLING_ADDRESS
from commera.tests.test_multi_shop_catalogue import HERE, ShopCase, make_profile

SHOP_RATE, RECORD_RATE, GROUP_RATE, WHOLESALE_RATE, RESELLER_RATE = 1111.0, 999.0, 888.0, 777.0, 666.0


def ensure_address_template():
	"""A clone of a real site may name no default one, and a document with an address needs it."""
	if frappe.db.exists("Address Template", {"is_default": 1}):
		return
	if name := frappe.db.get_value("Address Template", {}):
		frappe.db.set_value("Address Template", name, "is_default", 1)
		return
	template = {"doctype": "Address Template", "country": "Switzerland", "is_default": 1}
	frappe.get_doc(template).insert(ignore_permissions=True)


class BuyerCase(ShopCase):
	create_shopper = test_cart_checkout.TestCartCheckout.create_shopper

	def setUp(self):
		super().setUp()
		ensure_address_template()
		self.code = self.size_item_codes[0]
		self.shop_list = self.priced_list("Shop", SHOP_RATE)
		self.record_list = self.priced_list("Record", RECORD_RATE)
		self.default_list = self.priced_list("Wholesale", WHOLESALE_RATE)
		# A shop's row is the theme's; without the theme the request's profile alone says the list.
		if frappe.db.exists("DocType", "Website Profile"):
			make_profile(HERE, "zz-trade.test")
			frappe.db.set_value("Website Profile", HERE, "price_list", self.shop_list)
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")
		values = {"b2b_enabled": 1, "b2b_default_price_list": self.default_list, "b2b_require_po_number": 0}
		frappe.db.set_single_value("Commera Settings", values)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		self.buyer = self.create_shopper()
		frappe.set_user(self.buyer)
		self.customer = get_party().name
		frappe.set_user("Administrator")

	def priced_list(self, label: str, rate: float) -> str:
		name = self.make_price_list(label)
		row = {"doctype": "Item Price", "item_code": self.code, "price_list": name, "price_list_rate": rate}
		frappe.get_doc(row).insert()
		return name

	def of_the_buyer(self, **fields):
		frappe.set_user("Administrator")
		frappe.db.set_value("Customer", self.customer, fields)
		frappe.clear_document_cache("Customer", self.customer)

	def in_a_group_priced(self, price_list: str | None) -> str:
		frappe.set_user("Administrator")
		group = {
			"doctype": "Customer Group",
			"customer_group_name": f"ZZ Price Group {frappe.generate_hash(length=6)}",
			"parent_customer_group": get_root_of("Customer Group"),
			"default_price_list": price_list,
		}
		name = frappe.get_doc(group).insert().name
		self.of_the_buyer(customer_group=name)
		return name

	def in_the_shop(self):
		use_shop(self, HERE, price_list=self.shop_list)

	def pays(self, in_the_shop: bool = True) -> float:
		frappe.set_user(self.buyer)
		if in_the_shop:
			self.in_the_shop()
		else:
			use_shop(self, HERE)
		return get_cart_price(self.code)[1]

	def fills_a_cart(self):
		cart_sdk.add_lines([{"item_code": self.code, "qty": 1}])
		checkout_api.set_addresses(frappe.as_json(BILLING_ADDRESS))
		return get_cart_quotation()


class TestWhichPriceABuyerPays(BuyerCase):
	def test_a_buyer_with_no_list_pays_the_shops(self):
		self.assertEqual(self.pays(), SHOP_RATE)

	def test_the_list_on_their_record_beats_the_shops(self):
		self.of_the_buyer(default_price_list=self.record_list)
		self.assertEqual(self.pays(), RECORD_RATE)

	def test_their_groups_list_beats_the_shops_and_their_record_beats_their_group(self):
		self.in_a_group_priced(self.priced_list("Group", GROUP_RATE))
		self.assertEqual(self.pays(), GROUP_RATE)
		self.of_the_buyer(default_price_list=self.record_list)
		self.assertEqual(self.pays(), RECORD_RATE)

	def test_a_reseller_with_no_list_pays_the_shops_before_the_default_wholesale_one(self):
		self.of_the_buyer(commera_b2b_status="Approved")
		self.assertEqual(self.pays(), SHOP_RATE)
		self.assertTrue(MarketPrices.current().wholesale)
		self.assertEqual(get_b2b_context()["price_list"], self.shop_list)
		self.assertEqual(self.pays(in_the_shop=False), WHOLESALE_RATE)

	def test_a_resellers_wholesale_list_beats_their_record_and_the_shop(self):
		own = self.priced_list("Reseller", RESELLER_RATE)
		self.of_the_buyer(
			commera_b2b_status="Approved", commera_b2b_price_list=own, default_price_list=self.record_list
		)
		self.assertEqual(self.pays(), RESELLER_RATE)

	def test_the_cart_and_its_document_charge_what_the_page_shows(self):
		self.of_the_buyer(default_price_list=self.record_list)
		self.assertEqual(self.pays(), RECORD_RATE)
		quotation = self.fills_a_cart()
		self.assertEqual(quotation.items[0].rate, RECORD_RATE)
		self.assertEqual(get_document_prices(quotation).sale_price_list, self.record_list)

	def test_a_reseller_priced_by_the_shop_still_gives_their_order_number(self):
		self.of_the_buyer(commera_b2b_status="Approved")
		self.pays()
		self.assertEqual(self.fills_a_cart().items[0].rate, SHOP_RATE)
		wholesale_api.set_checkout_po_number("PO-D2")
		self.assertEqual(get_cart_quotation().commera_b2b_po_no, "PO-D2")

	def test_a_visitor_never_reads_a_buyers_list(self):
		self.of_the_buyer(default_price_list=self.record_list)
		frappe.set_user(VISITOR)
		self.in_the_shop()
		self.assertEqual(get_cart_price(self.code)[1], SHOP_RATE)

	def test_a_buyer_with_a_list_is_not_served_the_visitors_cache(self):
		self.of_the_buyer(default_price_list=self.record_list)
		frappe.set_user(self.buyer)
		frappe.local._commera_sf_is_retail_user = None
		self.assertFalse(is_retail_cache_user())

	def test_the_quick_order_grid_reads_the_same_list(self):
		self.of_the_buyer(default_price_list=self.record_list)
		retail = {"price": 1.0, "formatted_price": "1.00", "list_price": 2.0, "formatted_list_price": "2.00"}
		grid = {"currency": "CHF", "variants": [{"item_code": self.code, "uom": "Nos", **retail}]}
		names = ("webshop", "webshop.webshop", "webshop.webshop.quick_order")
		old = {name: ModuleType(name) for name in (*names, "webshop.webshop.quick_order.api")}
		old["webshop.webshop.quick_order.api"].get_matrix = lambda template: grid
		old["webshop.webshop.quick_order"].api = old["webshop.webshop.quick_order.api"]
		frappe.set_user(self.buyer)
		self.in_the_shop()
		with (
			patch.dict(sys.modules, old),
			patch.object(account_menu, "shop_account_is_on", return_value=True),
		):
			rows = quick_order.get_matrix("ZZ-TEMPLATE")["variants"]
		self.assertEqual(rows[0]["price"], RECORD_RATE)


class TestWhoIsAReseller(BuyerCase):
	"""An approved business account, or a member of a group the shop for businesses admits (note 116 § 2.3)."""

	def in_a_trade_shop(self, group: str, **fields):
		frappe.set_user(self.buyer)
		use_shop(self, HERE, b2b_only=1, allowed_customer_groups=[group], **fields)

	def test_a_member_of_an_admitted_group_buys_as_a_reseller(self):
		group = self.in_a_group_priced(None)
		self.in_a_trade_shop(group, price_list=self.shop_list)
		self.assertTrue(MarketPrices.current().wholesale)
		self.assertEqual(get_cart_price(self.code)[1], SHOP_RATE)
		self.assertTrue(get_b2b_context()["is_approved_buyer"])
		self.in_a_trade_shop(group)
		self.assertEqual(get_cart_price(self.code)[1], WHOLESALE_RATE)

	def test_such_a_member_asks_for_quotes(self):
		group = self.in_a_group_priced(None)
		frappe.db.set_single_value("Commera Settings", "custom_quote_requests", "Wholesale Customers")
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		self.in_a_trade_shop(group)
		self.assertTrue(get_b2b_context()["quotes_enabled"])
		quote = frappe._dict(quotation_to="Customer", party_name=self.customer, commera_is_b2b_quote=1)
		self.assertTrue(is_buyer_for_quote(quote))

	def test_a_refused_customer_is_not_a_reseller_whatever_their_group(self):
		group = self.in_a_group_priced(None)
		self.of_the_buyer(commera_b2b_status="Rejected")
		self.in_a_trade_shop(group)
		self.assertFalse(MarketPrices.current().wholesale)
		self.assertFalse(get_b2b_context()["is_approved_buyer"])
