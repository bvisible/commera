# //// Neoffice — added file (no upstream equivalent)
"""Money, orders and promises the old shop kept, and Commera must keep (note 118 § A)."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import cint, today

from commera import cart_charges, guest_gates
from commera.api import signup
from commera.api.admin.customers import get_customer
from commera.api.admin.orders import get_order
from commera.checkout import addresses
from commera.commera_b2b import terms
from commera.commera_loyalty import ledger, orders, sales
from commera.neo_storefront_access import get_buying_closure
from commera.orders.return_requests import DEFAULT_REASONS, get_reasons
from commera.roles import COMMERA_ADMIN
from commera.tests import webshop_stand_ins
from commera.tests.guest_gate_support import EVERYONE, set_gate
from commera.tests.test_admin_orders import ensure_fiscal_year
from commera.tests.test_gift_cards import balance_of, make_card
from commera.tests.test_guest_gates import call_api
from commera.tests.test_order_access import make_staff_user, make_website_user
from commera.tests.test_swiss_address import ensure_house_number_field
from commera.utils import get_available_stock
from commera.webshop_catalog import follow, migration, trust

ADD_LINES = "commera.api.storefront.cart.add_lines"
FOLLOW_JOB = "commera.webshop_catalog.follow.follow_website_item"


def get_company() -> str:
	"""The suite's company, else the site's own: a clone of a real site is not seeded."""
	if frappe.db.exists("Company", "Lifestyle Demo"):
		return "Lifestyle Demo"
	return frappe.defaults.get_global_default("company")


def get_item_group() -> str:
	if frappe.db.exists("Item Group", "Interior Accessories"):
		return "Interior Accessories"
	return frappe.db.get_value("Item Group", {"is_group": 0}, "name")


def make_item(is_stock_item: int = 1) -> str:
	code = f"ZZ-PROMISE-{frappe.generate_hash(length=8)}"
	item = {"doctype": "Item", "item_code": code, "item_name": code, "item_group": get_item_group()}
	frappe.get_doc({**item, "stock_uom": "Nos", "is_stock_item": is_stock_item}).insert(
		ignore_permissions=True
	)
	return code


def make_order(submit: bool = True):
	ensure_fiscal_year()
	name = f"ZZ Promise Buyer {frappe.generate_hash(length=8)}"
	buyer = {"doctype": "Customer", "customer_name": name, "customer_type": "Individual"}
	customer = frappe.get_doc(buyer).insert(ignore_permissions=True)
	order = frappe.new_doc("Sales Order")
	order.update({"customer": customer.name, "company": get_company(), "order_type": "Sales"})
	order.update({"transaction_date": today(), "delivery_date": today()})
	order.append("items", {"item_code": make_item(is_stock_item=0), "qty": 2, "rate": 150})
	order.flags.ignore_permissions = True
	order.insert()
	if submit:
		order.submit()
	return order


def make_warehouse(label: str) -> str:
	filters = {"warehouse_name": label, "company": get_company()}
	if existing := frappe.db.get_value("Warehouse", filters):
		return existing
	return frappe.get_doc({"doctype": "Warehouse", **filters}).insert(ignore_permissions=True).name


def put_in_stock(item_code: str, warehouse: str, qty: float):
	row = {"doctype": "Bin", "item_code": item_code, "warehouse": warehouse, "actual_qty": qty}
	frappe.get_doc(row).insert(ignore_permissions=True)


def old_shop_removed():
	"""`bench remove-from-installed-apps webshop`: the app goes, its doctypes, tables and columns stay."""
	return patch("commera.listed_addresses.is_webshop_installed", return_value=False)


class PromiseCase(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")
		self.addCleanup(guest_gates.reset)
		self.addCleanup(frappe.db.rollback)
		guest_gates.reset()


class OldShopCase(PromiseCase):
	"""A site that has the old shop's doctypes: a bench without its app (CI) gets the stand-ins."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		created = webshop_stand_ins.ensure()
		frappe.db.commit()
		cls.addClassCleanup(webshop_stand_ins.drop, created)


class TestOnlinePurchaseSwitchedOff(PromiseCase):
	"""A3: the theme's « online purchase » switch saves the webshop's `enabled`."""

	def setUp(self):
		super().setUp()
		if not (frappe.db.exists("DocType", "Webshop Settings") and frappe.db.exists("Role", "Admin")):
			self.skipTest("the switch is the webshop's setting, turned by the client's administrator")
		self.buyer = make_website_user()
		self.site_manager = make_staff_user("Admin")  # the client's administrator
		frappe.db.set_single_value("Commera Settings", "storefront_published", 1)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		set_gate(enabled=1, custom_quote_mode=0, custom_prices_shown=EVERYONE, custom_login_required=0)
		set_gate(custom_maintenance=0)

	def switch_purchase(self, on: bool):
		frappe.set_user(self.site_manager)
		settings = frappe.get_doc("Webshop Settings")
		settings.enabled = cint(on)
		settings.save()
		frappe.set_user("Administrator")
		guest_gates.reset()

	def test_nobody_puts_anything_in_a_cart(self):
		self.switch_purchase(False)
		for user in ("Guest", self.buyer):
			with self.subTest(user=user):
				self.assertRaises(frappe.PermissionError, call_api, user, ADD_LINES)

	def test_the_cart_and_checkout_pages_are_closed_and_cached_apart(self):
		frappe.set_user("Guest")
		selling = guest_gates.get_cache_suffix()
		self.switch_purchase(False)
		for user in ("Guest", self.buyer):
			frappe.set_user(user)
			with self.subTest(user=user):
				self.assertIsNotNone(get_buying_closure())
		frappe.set_user("Guest")
		self.assertNotEqual(guest_gates.get_cache_suffix(), selling)

	def test_switched_back_on_the_shop_sells(self):
		self.switch_purchase(False)
		self.switch_purchase(True)
		set_gate(custom_quote_mode=0)
		call_api(self.buyer, ADD_LINES)
		self.assertIsNone(get_buying_closure())


class TestTheReturnPeriodPromisedIsTheOneKept(OldShopCase):
	"""A4: the product page read `custom_return_days`, a return request `return_period`."""

	def settings(self):
		return frappe.get_doc("Commera Settings")

	def set_days(self, promised, enforced):
		frappe.db.set_single_value("Commera Settings", "custom_return_days", promised)
		frappe.db.set_single_value("Commera Settings", "return_period", enforced)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def test_the_migration_carries_the_period_to_both(self):
		self.set_days(0, 0)
		webshop = frappe._dict(return_days=30)
		with patch.object(migration, "get_webshop_settings", return_value=webshop):
			migration.run_settings({}, [], {})
		self.assertEqual(cint(frappe.db.get_single_value("Commera Settings", "return_period")), 30)

	def test_the_migration_brings_the_first_reasons_of_a_return_and_takes_them_back(self):
		self.set_days(0, 0)
		frappe.db.delete("Return Reason", {"parent": "Commera Settings"})
		journal, webshop = {}, frappe._dict(return_days=30)
		with patch.object(migration, "get_webshop_settings", return_value=webshop):
			migration.run_settings(journal, [], {})
		self.assertEqual(len(get_reasons()), len(DEFAULT_REASONS))
		migration.undo_settings(journal)
		self.assertEqual(get_reasons(), [])

	def test_a_promise_typed_alone_is_also_kept(self):
		self.set_days(0, 0)
		settings = self.settings()
		settings.custom_return_days = 20
		settings.save()
		self.assertEqual(cint(frappe.db.get_single_value("Commera Settings", "return_period")), 20)

	def test_the_page_shows_the_period_that_is_kept(self):
		self.set_days(30, 14)
		self.assertEqual(cint(trust.get_trust()["return_days"]), 14)


class TestClosedSignupsOpenNoAccount(PromiseCase):
	"""A7: Website Settings « Disable Signup »."""

	def setUp(self):
		super().setUp()
		frappe.db.set_single_value("Website Settings", "disable_signup", 1)
		frappe.clear_document_cache("Website Settings", "Website Settings")
		self.addCleanup(frappe.clear_document_cache, "Website Settings", "Website Settings")
		self.email = f"zz-closed-{frappe.generate_hash(length=8)}@example.test"
		for name in ("verify_otp", "start_shopper_session"):
			patcher = patch.object(signup, name)
			patcher.start()
			self.addCleanup(patcher.stop)
		frappe.set_user("Guest")

	def assert_no_account(self, call, *args):
		self.assertRaises(frappe.ValidationError, call, *args)
		frappe.set_user("Administrator")
		self.assertFalse(frappe.db.exists("User", self.email))

	def test_the_checkout_code_opens_none(self):
		self.assert_no_account(signup.verify_checkout_otp, self.email, "123456")

	def test_the_signup_form_opens_none(self):
		self.assert_no_account(signup.verify_signup_otp, self.email, "Zoe", "Closed", "123456")

	def test_an_existing_account_still_signs_in(self):
		frappe.set_user("Administrator")
		buyer = make_website_user()
		frappe.set_user("Guest")
		signup.verify_checkout_otp(buyer, "123456")
		signup.start_shopper_session.assert_called_once_with(buyer)


class TestTheMerchantReadsTheHouseNumber(PromiseCase):
	"""A9: erpnextswiss keeps the number apart from the street."""

	def setUp(self):
		super().setUp()
		ensure_house_number_field()
		self.order = make_order()
		address = {"doctype": "Address", "address_title": self.order.customer, "address_type": "Shipping"}
		address.update(address_line1="Rue des Essais", custom_house_number="12", pincode="1003")
		address.update(city="Lausanne", country="Switzerland")
		address["links"] = [{"link_doctype": "Customer", "link_name": self.order.customer}]
		self.address = frappe.get_doc(address).insert(ignore_permissions=True).name
		self.order.db_set("shipping_address_name", self.address)
		self.merchant = make_staff_user(COMMERA_ADMIN)

	def test_on_the_order_screen(self):
		frappe.set_user(self.merchant)
		self.assertIn("Rue des Essais 12", get_order(self.order.name)["shipping_address"])

	def test_on_the_customer_record(self):
		frappe.set_user(self.merchant)
		self.assertIn("Rue des Essais 12", get_customer(self.order.customer)["address"])


class TestABundleIsSoldWithItsComponents(PromiseCase):
	"""A10: the bundle itself keeps no stock, its components do."""

	def setUp(self):
		super().setUp()
		self.store = make_warehouse("ZZ Promise Store")
		self.component = make_item()
		self.bundle = make_item(is_stock_item=0)
		pack = {"doctype": "Product Bundle", "new_item_code": self.bundle}
		pack["items"] = [{"item_code": self.component, "qty": 2}]
		frappe.get_doc(pack).insert(ignore_permissions=True)

	def stock(self) -> dict:
		return get_available_stock(self.bundle, self.store)

	def test_without_its_component_it_is_out_of_stock(self):
		self.assertFalse(self.stock()["in_stock"])

	def test_it_is_sold_as_many_times_as_its_components_allow(self):
		put_in_stock(self.component, self.store, 5)
		self.assertEqual((self.stock()["in_stock"], self.stock()["stock_qty"]), (1, 2))


class TestGoodsHeldForALineElsewhereAreNotSoldAgain(PromiseCase):
	"""A11: received for an order whose line stays on the supplier's warehouse."""

	def setUp(self):
		super().setUp()
		self.store = make_warehouse("ZZ Promise Store")
		self.item = make_item()
		put_in_stock(self.item, self.store, 2)

	def hold_for_a_line_elsewhere(self, qty: float):
		order = make_order(submit=False)
		order.items[0].warehouse = make_warehouse("ZZ Promise Supplier")
		order.save(ignore_permissions=True)
		row = {"doctype": "Stock Reservation Entry", "name": f"ZZ-SRE-{frappe.generate_hash(length=8)}"}
		row.update(docstatus=1, status="Reserved", item_code=self.item, warehouse=self.store)
		row.update(voucher_type="Sales Order", voucher_no=order.name, voucher_detail_no=order.items[0].name)
		row.update(reserved_qty=qty, delivered_qty=0, company=get_company())
		frappe.get_doc(row).db_insert()

	def test_they_are_free_until_held(self):
		self.assertEqual(get_available_stock(self.item, self.store)["stock_qty"], 2)

	def test_the_storefront_leaves_them_out(self):
		self.hold_for_a_line_elsewhere(2)
		stock = get_available_stock(self.item, self.store)
		self.assertEqual((stock["stock_qty"], stock["in_stock"]), (0, 0))


class TestAGiftCardNeedsNoDelivery(PromiseCase):
	"""A6: a cart of gift cards is sent by email."""

	def setUp(self):
		super().setUp()
		self.card = make_item(is_stock_item=0)
		frappe.db.set_single_value("Commera Gift Card Settings", "gift_card_item", self.card)
		self.cart = frappe.new_doc("Quotation")
		self.cart.append("items", {"item_code": self.card, "qty": 1, "rate": 50})
		self.cart.shipping_address_name = "ZZ Promise Address"
		post = [{"title": "ZZ Post", "amount": 9}]
		priced = (("has_delivery_options", True), ("get_delivery_options", post), ("delivers", True))
		# The rule is a name only: its rows on the cart are not what this test is about.
		rows = (("remove_shipping_rule_row", None),)
		fees = patch("commera.checkout_hooks.apply_plugin_fees")
		fees.start()
		self.addCleanup(fees.stop)
		for name, result in (*priced, *rows):
			patcher = patch.object(cart_charges, name, return_value=result)
			patcher.start()
			self.addCleanup(patcher.stop)
		frappe.db.set_single_value("Commera Settings", "shipping_rule", "ZZ Promise Rule")
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def test_no_delivery_is_asked_for(self):
		options = cart_charges.get_cart_shipping_options(self.cart)
		self.assertEqual((options["options"], options.get("nothing_to_ship")), ([], True))
		self.assertFalse(cart_charges.is_delivery_unavailable(self.cart))

	def test_it_is_placed_without_choosing_an_option(self):
		rules = {"has_rule_options": True, "get_store_shipping_rule": None, "is_delivery_unavailable": False}
		for name, result in rules.items():
			patcher = patch.object(addresses, name, return_value=result)
			patcher.start()
			self.addCleanup(patcher.stop)
		addresses.validate_delivery_available(self.cart)

		self.cart.append("items", {"item_code": make_item(), "qty": 1, "rate": 10})
		with self.assertRaises(frappe.ValidationError):
			addresses.validate_delivery_available(self.cart)

	def test_no_shipping_is_charged(self):
		cart_charges.set_charges(self.cart, recalculate=False)
		self.assertFalse(self.cart.shipping_rule)

	def test_another_item_beside_it_is_delivered(self):
		self.cart.append("items", {"item_code": make_item(), "qty": 1, "rate": 10})
		self.assertEqual(cart_charges.get_cart_shipping_options(self.cart)["options"][0]["title"], "ZZ Post")


class TestAUsedUnitSoldLeavesTheShop(PromiseCase):
	"""A8: the webshop marks a used unit sold without saving the Website Item."""

	def test_its_product_follows_the_flag(self):
		if not frappe.db.exists("DocType", "Website Item"):
			self.skipTest("used units are the webshop's")
		if not frappe.get_meta("Website Item").has_field("item_condition"):
			self.skipTest("this webshop keeps no used units")
		from webshop.webshop.utils import used_items

		store = make_warehouse("ZZ Promise Store")
		item = make_item()
		page = {"doctype": "Website Item", "item_code": item, "web_item_name": item, "published": 1}
		name = frappe.get_doc(page).insert(ignore_permissions=True).name
		fields = {"item_condition": "Second-hand", "website_warehouse": store, "sold": 0}
		frappe.db.set_value("Website Item", name, fields)

		with patch.object(frappe, "enqueue") as enqueue:
			self.assertEqual(used_items.refresh_sold_flag(name), 1)

		jobs = [(call.args[0], call.kwargs.get("product")) for call in enqueue.call_args_list if call.args]
		self.assertIn(FOLLOW_JOB, [job for job, _product in jobs])


class TestGiftCardsOutliveTheOldShop(PromiseCase):
	"""A1, A2: the gift cards once the webshop is removed."""

	def test_the_card_item_makes_cards_again(self):
		if not frappe.db.exists("DocType", "Website Item"):
			self.skipTest("the old shop's doctypes are not on this site")
		item = make_item(is_stock_item=0)
		page = {"doctype": "Website Item", "item_code": item, "web_item_name": item, "published": 1}
		name = frappe.get_doc(page).insert(ignore_permissions=True).name
		frappe.db.set_value("Website Item", name, "is_gift_card", 1)
		frappe.db.set_single_value("Commera Gift Card Settings", "gift_card_item", item)
		with old_shop_removed():
			self.assertEqual(sales.get_minted_item(), item)

	def test_an_order_the_old_shop_s_card_paid_gives_it_back(self):
		if not frappe.db.has_column("Sales Order", "gift_card_paid_with"):
			self.skipTest("the old shop's columns are not on this site")
		order = make_order()
		card = make_card(30)
		# The old shop's note on the card and its two fields on the order.
		ledger.spend(card.name, 30, order.name)
		paid = {"gift_card_paid_with": card.name, "gift_card_paid_amount": 30}
		frappe.db.set_value("Sales Order", order.name, paid, update_modified=False)
		self.assertEqual(balance_of(card), 0)
		with old_shop_removed():
			# Nothing took the old shop's cards over before this.
			getattr(orders, "adopt_old_shop_cards", lambda: None)()
		frappe.set_user(make_staff_user("Sales Manager"))
		frappe.get_doc("Sales Order", order.name).cancel()
		self.assertEqual(balance_of(card), 30)


class TestTheRemovedShopWritesNothing(PromiseCase):
	def test_its_pages_no_longer_write_over_commera_s(self):
		# //// Neoffice — the follow asks whether the Website Item loads, not whether the app is installed (R14, step 1).
		with old_shop_removed(), patch("commera.doctype_owner.is_doctype_loadable", return_value=False):
			self.assertEqual(follow.sync_product("ZZ-PROMISE-NONE"), {})


class TestTheMigrationCarriesTheTermsOfSale(OldShopCase):
	"""A5: the terms the old checkout asked the buyer to accept."""

	def test_the_new_checkout_asks_for_them(self):
		title = f"ZZ Terms {frappe.generate_hash(length=6)}"
		conditions = {"doctype": "Terms and Conditions", "title": title, "selling": 1, "terms": "Terms"}
		frappe.get_doc(conditions).insert(ignore_permissions=True)
		frappe.db.set_single_value("Commera Settings", "custom_checkout_terms", None)
		webshop = frappe._dict(checkout_cgv=title)
		with patch.object(migration, "get_webshop_settings", return_value=webshop):
			migration.run_settings({}, [], {})
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		self.assertEqual(terms.get_checkout_terms(), title)
