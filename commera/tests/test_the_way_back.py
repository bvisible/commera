# //// Neoffice — added file (no upstream equivalent)
"""The site goes back to its former shop: that one serves at once, what the takeover made is cleaned behind it, a stop on
the way loses nothing, and whoever was paying ends with an order."""

from contextlib import contextmanager
from unittest.mock import MagicMock, patch

import frappe
from frappe.utils import add_to_date, cstr, now_datetime, set_request
from frappe.utils.data import cint, flt

from commera import invoice_payments, neo_storefront_access, site_menu_links, unplaced_payments
from commera.api.admin.payments import save_payment_integration
from commera.checkout.payments import open_checkout
from commera.commera_b2b.offline import CHOICE_FIELD, get_qr_modes
from commera.commera_b2b.terms import record_acceptance
from commera.discounts import records
from commera.discounts.codes import add_code
from commera.orders.access import set_order_access_key
from commera.orders.status import get_fulfilment_status
from commera.platform.session import system_user_session
from commera.setup.onboarding import get_default_company
from commera.storefront import access as storefront_access
from commera.storefront.cache import bump_epochs
from commera.tests import ignore_erp_rule_options, shop_discounts
from commera.tests import test_payment_hooks as hooks
from commera.tests.guest_gate_support import VISITOR, get_page_of_the_shop
from commera.tests.test_account_papers import bill
from commera.tests.test_admin_orders import make_test_sales_order
from commera.tests.test_offline_payments import TRANSFER, OfflineCase
from commera.tests.test_swiss_payments import ensure_bank_account
from commera.tests.test_webshop_catalog_migration import MigrationCase
from commera.webshop_catalog import (
	follow,
	left_behind,
	lots,
	migration,
	takeover,
	way_back,
	website_items,
)

API = "commera.api.storefront."
REQUEST = "Gateway Payment Request"
UPDATE_CART = "webshop.webshop.shopping_cart.cart.update_cart"
# What a takeover writes, compared after two ways back. A name drawn at random and a date of change say nothing.
COMPARED = (
	"Item",
	"Item Price",
	"Item Group",
	"Website Item",
	"Pricing Rule",
	"Style Attribute Configurator",
	"Style Attribute Variant",
	"Color Size Item",
	"Website Slideshow Item",
	"Commera Collection",
	"Collection Product",
	"Commera Menu",
	"Commera Old Address",
	"Commera Trust Item",
	"Product Review",
	"Commera Wishlist Item",
	"Shipping Service",
	"Return Reason",
	"Payment Gateway Profile",
	"Site Menu",
	"Website Menu Item",
	"Singles",
	"DefaultValue",
	migration.JOURNAL,
)
UNTOLD = ("modified", "modified_by", "creation")


def read_tables() -> dict[str, list]:
	"""Every row of what a takeover writes, as text."""
	tables = {}
	for doctype in COMPARED:
		table = "tabSingles" if doctype == "Singles" else f"tab{doctype}"
		if not frappe.db.sql("show tables like %s", table):
			continue
		rows = frappe.db.sql(f"select * from `{table}`", as_dict=True)  # nosemgrep: a name of the list above
		random_name = doctype == "DefaultValue"
		told = (
			{
				key: cstr(value)
				for key, value in row.items()
				if key not in UNTOLD and not (random_name and key == "name")
			}
			for row in rows
			if row.get("field") not in UNTOLD
		)
		tables[doctype] = sorted(str(sorted(row.items())) for row in told)
	return tables


class WayBackCase(MigrationCase):
	def setUp(self):
		super().setUp()
		self.hide_the_other_gift_cards()
		self.open_the_old_shop()
		serving = patch.object(takeover, "is_serving", side_effect=takeover.read_awaited)
		serving.start()
		self.addCleanup(serving.stop)
		self.addCleanup(bump_epochs, *takeover.DOMAINS, immediate=True)

	def take_over(self):
		"""The former shop sells a model by its sizes alone, and an item; both are brought over."""
		self.publish(self.template, *self.variants)
		frappe.db.set_value("Website Item", {"item_code": self.template}, "published", 0)
		self.publish(self.plain, web_item_name="Oak Table", route="products/old-shop/oak-table")
		# Made by the former shop, before this one was there: that one is awaited for them.
		before = add_to_date(takeover.get_first_day(), days=-1)
		frappe.db.set_value("Website Item", {"name": ("in", self.own_website_items)}, "creation", before)
		self.sheets = self.read_sheets()
		migration.run()
		self.assertEqual(takeover.get_progress(), takeover.DONE)
		self.assertNotEqual(self.read_sheets(), self.sheets)

	def read_sheets(self) -> list[tuple]:
		codes = [self.template, *self.variants, self.plain]
		fields = ["item_code", "published", "route"]
		rows = frappe.get_all(
			"Website Item", {"item_code": ("in", codes)}, fields, as_list=True, order_by="name"
		)
		return [tuple(row) for row in rows]

	def go_back_in_one_go(self):
		migration.rollback(list(migration.STEPS))
		left_behind.forget()  # what belongs to no step stays when the steps are named

	def look_at_each_commit(self, look) -> list:
		"""What `look` sees at each point somebody else can read."""
		seen = []
		frappe.db.commit.side_effect = lambda: seen.append(look())
		self.addCleanup(setattr, frappe.db.commit, "side_effect", None)
		return seen


class TestTheFormerShopFirst(WayBackCase):  # role-check: ok we run the way back, or a job
	def test_it_serves_before_anything_is_cleaned_and_until_the_end(self):
		self.take_over()
		pages = {page.name for page in self.get_pages(self.plain)}

		def look():
			left = frappe.db.count("Style Attribute Variant", {"name": ("in", list(pages))})
			return takeover.read_awaited(), self.read_sheets() == self.sheets, left

		seen = self.look_at_each_commit(look)
		migration.rollback()

		self.assertEqual(seen[0][:2], (False, False), "nothing has moved yet")
		self.assertEqual(
			seen[1], (True, True, len(pages)), "the former shop serves, whole, all is left to clean"
		)
		self.assertEqual({state[:2] for state in seen[1:]}, {(True, True)})
		self.assertEqual(seen[-1][2], 0)
		self.assertEqual(takeover.get_progress(), takeover.GIVEN_BACK)
		self.assertEqual(migration.get_journal(), {})

	def test_what_was_made_goes_by_small_lots(self):
		self.take_over()
		made = migration.get_journal()["products"]["created"]["Style Attribute Variant"]
		self.assertGreater(len(made), 1)
		seen = self.look_at_each_commit(
			lambda: frappe.db.count("Style Attribute Variant", {"name": ("in", made)})
		)
		with patch.object(lots, "AT_ONCE", 1):
			migration.rollback()
		self.assertEqual(sorted(set(seen), reverse=True), list(range(len(made), -1, -1)))

	def test_the_end_is_the_one_of_a_way_back_in_one_go(self):
		self.take_over()
		self.go_back_in_one_go()
		in_one_go = read_tables()

		migration.run()
		migration.rollback()

		by_lots = read_tables()
		for doctype, rows in in_one_go.items():
			with self.subTest(doctype=doctype):
				self.assertEqual(by_lots[doctype], rows)

	def test_a_stop_loses_nothing_and_it_goes_on_where_it_stopped(self):
		self.take_over()
		self.go_back_in_one_go()
		in_one_go = read_tables()
		migration.run()

		with patch.dict(migration.UNDO, categories=MagicMock(side_effect=ValueError)):
			self.assertRaises(ValueError, migration.rollback)
		self.assertTrue(takeover.is_returning())
		self.assertEqual(self.read_sheets(), self.sheets)
		left = migration.get_journal()
		self.assertNotIn("pages", left)
		self.assertIn("categories", left)
		self.assertTrue(self.get_pages(self.plain))
		# The merchant works in his former shop meanwhile: what is left to clean does not touch his sheets again.
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "route", "products/moved-since")

		way_back.go_on()

		self.assertEqual(takeover.get_progress(), takeover.GIVEN_BACK)
		self.assertEqual(
			frappe.db.get_value("Website Item", {"item_code": self.plain}, "route"), "products/moved-since"
		)
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "route", "products/old-shop/oak-table")
		by_two = read_tables()
		for doctype, rows in in_one_go.items():
			with self.subTest(doctype=doctype):
				self.assertEqual(by_two[doctype], rows)

	def test_the_switch_is_one_transaction(self):
		self.take_over()
		seen = self.look_at_each_commit(takeover.get_progress)
		with patch.object(takeover, "change_shop", side_effect=ValueError):
			self.assertRaises(ValueError, migration.rollback)
		self.assertEqual(seen, [takeover.DONE], "saved before the first write, and not again")

	def test_a_shop_that_cannot_serve_is_not_given_back_to(self):
		self.take_over()
		frappe.db.set_value("Website Item", {"published": 1}, "published", 0)
		# Ticked by the takeover alone: the way back unticks it.
		frappe.db.set_value("Website Item", {"item_code": self.template}, "published", 1)
		before = read_tables()
		self.assertRaisesRegex(frappe.ValidationError, "no product online", migration.rollback)

		frappe.db.set_value("Website Item", {"item_code": self.plain}, "published", 1)
		with patch("commera.listed_addresses.is_webshop_installed", return_value=False):
			self.assertRaisesRegex(frappe.ValidationError, "no longer installed", migration.rollback)
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "published", 0)

		self.assertEqual(read_tables(), before)
		self.assertEqual(takeover.get_progress(), takeover.DONE)


class TestWhatHappensMeanwhile(WayBackCase):  # role-check: ok we run the way back, or a job
	def stop_before(self, step: str):
		with patch.dict(migration.UNDO, {step: MagicMock(side_effect=ValueError)}):
			self.assertRaises(ValueError, migration.rollback)

	def test_a_sheet_saved_makes_no_page_again(self):
		self.take_over()
		self.stop_before("reviews")
		sheet = frappe.get_doc("Website Item", {"item_code": self.plain})
		journal = migration.get_journal()
		with patch.object(follow, "queue_follow") as queued:
			sheet.published = 0
			sheet.save()
			frappe.db.after_commit.run()
		queued.assert_not_called()
		self.assertTrue(all(page.is_published for page in self.get_pages(self.plain)), "left to the cleaning")
		self.assertEqual(follow.sync_product(self.plain), {})
		self.assertEqual(migration.get_journal(), journal)

	def test_a_product_followed_at_the_switch_does_not_write_its_old_journal_back(self):
		self.take_over()

		def switch(journal, included, left_out):
			frappe.db.set_global(takeover.PROGRESS, takeover.RETURNING)
			migration.save_journal({"reviews": {}})
			return {}

		with (
			patch.dict(migration.RUNNERS, pages=MagicMock(side_effect=switch)),
			patch.object(frappe.db, "rollback") as undone,
			patch.object(migration.shop_listing, "sync_products") as listed,
		):
			follow.sync_product(self.plain)
		undone.assert_called_once_with()
		listed.assert_not_called()
		self.assertEqual(migration.get_journal(), {"reviews": {}})

	def follow_while(self, state: str | None, journal: dict, becomes: str) -> bool:
		"""Whether the follow of a product keeps its work when the shop goes from `state` to `becomes` meanwhile."""

		def move(_journal, included, left_out):
			frappe.db.set_global(takeover.PROGRESS, becomes)
			return {}

		migration.save_journal(journal)
		frappe.db.set_global(takeover.PROGRESS, state)
		with (
			patch.dict(migration.RUNNERS, pages=MagicMock(side_effect=move)),
			patch.object(frappe.db, "rollback") as undone,
			patch.object(migration.shop_listing, "sync_products"),
		):
			follow.sync_product(self.plain)
		return not undone.called

	def test_nor_once_the_way_back_has_ended(self):
		self.take_over()
		taken_over = {"settings": {}, "settings_seen": ["company"]}
		# A shop taken over before its progress was noted, and one filled product by product, have their journal alone.
		for state, journal in ((takeover.DONE, taken_over), (None, taken_over), (None, {})):
			with self.subTest(state=state, journal=journal):
				self.assertFalse(self.follow_while(state, journal, takeover.GIVEN_BACK))
			with self.subTest(state=state, journal=journal, taken_over="meanwhile"):
				self.assertFalse(self.follow_while(state, journal, takeover.RUNNING))

	def test_a_product_followed_in_a_shop_that_stays_open_keeps_its_pages(self):
		self.take_over()
		self.assertTrue(self.follow_while(takeover.DONE, {"settings": {}}, takeover.DONE))
		self.assertTrue(self.follow_while(None, {}, None), "one filled product by product")

	def test_the_shop_is_taken_over_again_in_the_middle_of_it(self):
		self.take_over()
		self.stop_before("products")

		migration.run()

		self.assertEqual(takeover.get_progress(), takeover.DONE)
		self.assertFalse(takeover.read_awaited())
		self.assertEqual(len(self.get_pages(self.plain)), 1)
		self.assertTrue(self.get_pages(self.plain)[0].is_published)

		migration.rollback()
		self.assertEqual(self.read_sheets(), self.sheets)
		self.assertFalse(self.get_pages(self.plain))

	def test_one_at_a_time(self):
		self.take_over()
		with way_back.one_at_a_time(), patch.object(way_back, "PATIENCE", 0):
			self.assertRaises(frappe.ValidationError, migration.rollback)
		self.assertEqual(takeover.get_progress(), takeover.DONE)
		self.stop_before("reviews")
		with way_back.one_at_a_time():
			way_back.go_on()  # the hourly job lets the other one work
		self.assertTrue(takeover.is_returning())

	def test_a_former_shop_goes_on_serving_once_its_last_product_has_a_page_here_too(self):
		"""Its products are still followed: the day all of them have a page again, both shops would be shut."""
		self.take_over()
		migration.rollback()
		with patch.object(takeover, "has_a_product_left_behind", return_value=False):
			self.assertTrue(takeover.read_awaited())

	def test_a_step_played_again_leaves_the_shop_as_it_was(self):
		self.take_over()
		migration.rollback(["settings"])
		migration.run(["settings"])
		self.assertFalse(takeover.read_awaited(), "open before, open after")

		migration.rollback()
		migration.run(["settings"])
		self.assertTrue(takeover.read_awaited())
		migration.run()
		self.assertEqual(takeover.get_progress(), takeover.DONE)

	def test_a_shop_never_taken_over_has_nothing_to_undo(self):
		"""One filled product by product, whose takeover stopped before its first step or never began."""
		migration.save_journal({})
		for state in (None, takeover.RUNNING, takeover.STOPPED):
			frappe.db.set_global(takeover.PROGRESS, state)
			migration.rollback()
			self.assertIsNone(takeover.get_progress())

	def test_what_a_step_refuses_is_told(self):
		"""The hourly job is silent for the one at work, and for nothing else."""
		self.take_over()
		self.stop_before("reviews")
		refused = MagicMock(side_effect=frappe.LinkExistsError)
		with patch.dict(migration.UNDO, reviews=refused):
			self.assertRaises(frappe.LinkExistsError, way_back.go_on)

	def test_a_site_without_a_table_of_menus_goes_back_too(self):
		with patch.dict(migration.OLD_VALUES, {"ZZ No Such Table": "zz_nothing"}):
			self.assertEqual(migration.give_back_values({"pages": {}}, ["ZZ No Such Table"]), 0)

	def test_a_former_shop_whose_products_are_all_younger_goes_on_serving(self):
		self.take_over()
		frappe.db.set_value("Website Item", {"published": 1}, "creation", frappe.utils.now_datetime())

		migration.rollback()

		self.assertTrue(takeover.read_awaited())
		self.assertEqual(migration.get_journal(), {})
		migration.rollback()
		self.assertTrue(takeover.read_awaited(), "nothing is left to undo")
		migration.run()
		self.assertEqual(takeover.get_progress(), takeover.DONE)


class TestTheMenusOfTheSite(WayBackCase):  # role-check: ok we run the way back, or a job
	def test_a_category_opens_where_the_shop_that_serves_shows_it(self):
		if not frappe.db.exists("DocType", "Site Menu"):
			self.skipTest("the Builder here has no menu of the site")
		with patch.object(takeover, "is_serving", return_value=False):
			self.assertIn("category", site_menu_links.kinds())
		with (
			patch.object(takeover, "is_serving", return_value=True),
			patch.object(storefront_access, "is_storefront_published", return_value=False),
		):
			kinds = site_menu_links.kinds()
			self.assertEqual(set(kinds), {"url"}, "the former shop says where its own lead")
			open_there = {"/", "/about", "/products", "/cart", "https://example.com/account/wishlist"}
			typed = [*open_there, "/account/wishlist", "/products/no-sheet-of-the-former-shop"]
			frappe.set_user(VISITOR)
			self.addCleanup(frappe.set_user, "Administrator")
			self.assertEqual(set(kinds["url"]["resolve"](typed)), open_there)

	def test_a_copy_the_merchant_chose_stays_and_is_said(self):
		self.take_over()
		roots = migration.get_journal()["categories"]["created"].get("Commera Menu")
		if not roots or not frappe.db.exists("DocType", "Site Menu"):
			self.skipTest("no menu of the site was made here")
		refused = MagicMock(side_effect=frappe.LinkExistsError)
		with patch("commera.commera.doctype.commera_menu.site_menus.forget_copies", refused):
			report = migration.rollback()
		self.assertEqual(report["categories"]["menus_kept"], [migration.MENU_TITLE])
		self.assertEqual(takeover.get_progress(), takeover.GIVEN_BACK)


class PaymentCase(WayBackCase):
	"""A buyer whose cart holds a product the takeover brought over, and who pays it by card."""

	create_customer = hooks.TestPaymentHookIdempotency.create_customer
	create_contact = hooks.TestPaymentHookIdempotency.create_contact
	create_cart_quotation = hooks.TestPaymentHookIdempotency.create_cart_quotation
	create_shopper_user = hooks.TestPaymentHookIdempotency.create_shopper_user
	create_pending_payment_request = hooks.TestPaymentHookIdempotency.create_pending_payment_request
	submitted_sales_orders = hooks.TestPaymentHookIdempotency.submitted_sales_orders
	ENDINGS = (f"{API}checkout.complete", "commera.api.storefront.browser_checkout.confirm_payment")

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		frappe.clear_cache()
		hooks.configure_stripe_gateway()
		hooks.TestPaymentHookIdempotency.ensure_mode_of_payment()
		hooks.TestPaymentHookIdempotency.ensure_price_list()
		hooks.TestPaymentHookIdempotency.ensure_fiscal_year()

	@classmethod
	def tearDownClass(cls):
		super().tearDownClass()
		frappe.db.rollback()
		hooks.remove_stripe_gateway()
		frappe.db.commit()

	def setUp(self):
		super().setUp()
		hooks.StubStripeClient.reset()
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(setattr, frappe.flags, "mute_emails", frappe.flags.mute_emails)
		frappe.flags.mute_emails = True
		address = patch.object(frappe.local, "request_ip", "127.0.0.1", create=True)
		address.start()
		self.addCleanup(address.stop)
		hooks.set_sale_price_list(hooks.PRICE_LIST)
		self.item_code = self.plain
		self.set_price(self.plain, hooks.ITEM_RATE, hooks.PRICE_LIST)
		self.take_over()
		# As in those tests: the stock and its warehouse are not what is under test.
		frappe.db.set_value("Item", self.plain, "is_stock_item", 0)
		frappe.clear_document_cache("Item", self.plain)
		self.customer = self.create_customer()
		self.contact_email = self.create_contact(self.customer)
		self.quotation = self.create_cart_quotation()
		self.shopper = self.create_shopper_user(self.contact_email)

	def call(self, user: str, method: str, **values) -> None:
		"""The two guards of the API, as Frappe runs them for a call of `method`."""
		frappe.set_user(user)
		request = patch.object(storefront_access, "get_api_method", return_value=method)
		with request, patch.dict(frappe.local.form_dict, {"cmd": method, **values}, clear=False):
			storefront_access.block_private_storefront_api()
			neo_storefront_access.guard_api_request()

	def come_back_from_the_bank(self, method: str, reference: str) -> dict:
		self.call(self.shopper, method, reference_id=reference)
		try:
			return frappe.get_attr(method)(reference)
		finally:
			frappe.set_user("Administrator")


class TestWhoeverIsPaying(PaymentCase):
	def assert_ordered(self, total: float):
		orders = self.submitted_sales_orders()
		self.assertEqual(len(orders), 1)
		order = frappe.get_doc("Sales Order", orders[0])
		self.assertEqual(flt(order.grand_total, 2), flt(total, 2))
		return order

	def test_a_payment_begun_before_is_ordered_at_every_moment_of_the_way_back(self):
		"""By the page the buyer comes back to, whose product is no longer there at the end."""
		moments = {"the switch": "reviews", "the pages hidden": "pages", "the pages gone": "payments"}
		for moment, stopped_at in moments.items():
			for method in self.ENDINGS:
				with self.subTest(moment=moment, method=method):
					quotation = self.quotation = self.create_cart_quotation()
					request = self.create_pending_payment_request(quotation)
					with patch.dict(migration.UNDO, {stopped_at: MagicMock(side_effect=ValueError)}):
						if stopped_at == "payments":  # held for this very payment
							self.assertTrue(migration.rollback()["waits_for_payments"])
						else:
							self.assertRaises(ValueError, migration.rollback)
					self.assertTrue(takeover.read_awaited())
					said = self.come_back_from_the_bank(method, request.name)
					self.assertEqual(said["status"], "Paid")
					self.assert_ordered(quotation.grand_total)
					migration.run()  # for the next one

	def test_the_provider_tells_a_payment_while_its_buyer_is_away(self):
		request = self.create_pending_payment_request(self.quotation)
		self.assertTrue(migration.rollback()["waits_for_payments"])
		self.assertFalse(self.get_pages(self.plain))
		self.call(VISITOR, "commera.commera_payment_gateways.api.handle_webhook")
		frappe.set_user("Administrator")
		request.reload()
		request.sync_status()
		self.assert_ordered(self.quotation.grand_total)

	@contextmanager
	def asked(self, path: str, method: str | None = None):
		"""What a request of the buyer runs: the method is in its form, as the website's own frappe.call sends it."""
		before, form = getattr(frappe.local, "request", None), frappe.local.form_dict
		frappe.set_user(self.shopper)
		set_request(method="POST" if method else "GET", path=path)
		frappe.local.form_dict = frappe._dict({"cmd": method} if method else {})
		try:
			neo_storefront_access.guard_api_request()
			yield
		finally:
			frappe.local.request, frappe.local.form_dict = before, form
			frappe.set_user("Administrator")

	def change_the_cart(self, path: str = "/", method: str | None = UPDATE_CART, orders: bool = False):
		# As the former shop saves its carts (shop_rights).
		with self.asked(path, method), system_user_session():
			cart = frappe.get_doc("Quotation", self.quotation.name)
			cart.flags.ignore_permissions = True
			if orders:
				cart.submit()  # role-check: ok that shop is Administrator there
				return
			cart.items[0].qty += 1
			cart.save()  # role-check: ok that shop is Administrator there

	def leave_a_payment_open(self):
		self.quotation = self.create_cart_quotation()
		request = self.create_pending_payment_request(self.quotation)
		session = hooks.StubStripeClient.sessions[request.order_ref]
		session.payment_status, session.status, session.payment_intent = "unpaid", "open", None
		return request

	def assert_closed(self, request, closed: bool = True):
		status = hooks.StubStripeClient.sessions[request.order_ref].status
		self.assertEqual(status, "expired" if closed else "open")
		said = frappe.db.get_value(REQUEST, request.name, "status")
		self.assertEqual(said, "Cancelled" if closed else "Pending")

	def test_the_former_shop_closes_the_payment_of_a_cart_it_changes(self):
		request = self.leave_a_payment_open()
		self.assertTrue(migration.rollback()["waits_for_payments"])

		self.change_the_cart()

		self.assert_closed(request)
		self.assertEqual(self.submitted_sales_orders(), [])

	def test_by_whatever_way_it_changes_it(self):
		self.leave_a_payment_open()
		migration.rollback()
		by_address = f"/api/method/{UPDATE_CART}"
		for path, method in ((by_address, None), ("/cart", None), ("/products/old-shop/oak-table", None)):
			with self.subTest(path=path):
				request = self.leave_a_payment_open()
				self.change_the_cart(path, method)
				self.assert_closed(request)

	def test_also_while_the_shop_is_taken_over_again(self):
		request = self.leave_a_payment_open()
		migration.rollback()
		way_back.make_way_for_a_takeover()
		self.assertEqual(takeover.get_progress(), takeover.RUNNING)
		self.change_the_cart()
		self.assert_closed(request)

	def test_what_this_shop_and_the_team_save_closes_nothing(self):
		request = self.leave_a_payment_open()
		migration.rollback()
		for path, method in (
			("/", self.ENDINGS[1]),
			("/", "frappe.desk.form.save.savedocs"),
			("/api/resource/Quotation/ZZ", None),
			("/account/orders/detail", None),
		):
			with self.subTest(path=path, method=method):
				self.change_the_cart(path, method)
				self.assert_closed(request, False)

	def test_a_payment_the_former_shop_has_received_is_ordered_there(self):
		"""Refused, its buyer would have paid that shop for nothing. One paid here too is told to the merchant."""
		migration.rollback()
		for path, method, told in (
			("/", "webshop.webshop.shopping_cart.cart.place_order", True),
			("/", "webshop.controllers.payment_handler.handle_payment_success", False),
			("/payrexx/success", None, False),
		):
			with self.subTest(path=path, method=method), patch.dict(frappe.flags, webshop_payment_is_in=told):
				self.quotation = self.create_cart_quotation()
				self.create_pending_payment_request(self.quotation)
				self.change_the_cart(path, method, orders=True)
				self.assertEqual(frappe.db.get_value("Quotation", self.quotation.name, "docstatus"), 1)

	def test_an_order_placed_there_without_a_payment_closes_the_one_open_here(self):
		request = self.leave_a_payment_open()
		migration.rollback()
		self.change_the_cart(method="webshop.webshop.shopping_cart.cart.place_order", orders=True)
		self.assert_closed(request)

	def test_and_changes_no_cart_already_paid(self):
		request = self.create_pending_payment_request(self.quotation)
		migration.rollback()
		frappe.db.savepoint("the_request_of_the_former_shop")
		self.assertRaises(frappe.ValidationError, self.change_the_cart)
		frappe.db.rollback(save_point="the_request_of_the_former_shop")

		self.come_back_from_the_bank(self.ENDINGS[0], request.name)
		self.assert_ordered(self.quotation.grand_total)

	def test_a_discount_code_given_back_to_the_erp_keeps_the_total_already_paid(self):
		discount = shop_discounts.create(
			{
				"title": f"ZZ Way Back {frappe.generate_hash(length=6)}",
				"discount_type": "Amount Off Order",
				"applies_to": "All Products",
				"value_type": "Fixed Amount",
				"value": 10,
				"currency": hooks.CURRENCY,
			}
		)
		code = add_code(discount, f"zz{frappe.generate_hash(length=8)}")
		self.quotation.custom_discount_codes = code
		self.quotation.save(ignore_permissions=True)
		self.assertEqual(flt(self.quotation.custom_code_order_discount), 10)
		request = self.create_pending_payment_request(self.quotation)
		journal = migration.get_journal()
		journal["codes"] = {"adopted": {discount: {"condition": None, "codes": [code]}}}
		migration.save_journal(journal)

		migration.rollback()

		self.assertFalse(frappe.db.get_value("Pricing Rule", discount, records.SHOP))
		said = self.come_back_from_the_bank(self.ENDINGS[0], request.name)
		self.assertEqual(said["status"], "Paid", said)
		self.assert_ordered(self.quotation.grand_total)
		self.assertEqual(frappe.db.get_value("Coupon Code", {"coupon_code": code}, "used"), 1)

	def test_the_ways_to_pay_leave_last_once_no_money_can_come(self):
		request = self.create_pending_payment_request(self.quotation)
		undone = []
		tell = {
			step: MagicMock(side_effect=lambda _j, step=step: undone.append(step)) for step in way_back.LAST
		}
		with patch.dict(migration.UNDO, tell):
			self.assertEqual(migration.rollback()["waits_for_payments"], 1)
			self.assertEqual(undone, [])
			self.assertTrue(takeover.is_returning())
			self.come_back_from_the_bank(self.ENDINGS[0], request.name)

			way_back.go_on()  # role-check: ok we run the way back, or a job

			self.assertEqual(undone, list(way_back.LAST))
		self.assertEqual(takeover.get_progress(), takeover.GIVEN_BACK)
		self.assertEqual(migration.get_journal(), {})

	def test_a_payment_nobody_finished_is_closed_at_the_provider_after_an_hour(self):
		request = self.create_pending_payment_request(self.quotation)  # role-check: ok this is the decor
		hooks.StubStripeClient.reset()  # nobody paid
		frappe.db.set_value(
			REQUEST, request.name, "creation", add_to_date(now_datetime(), minutes=-(way_back.WAIT + 5))
		)
		with patch(
			"commera.checkout.jobs.sweep_payment_request",
			side_effect=lambda name, act: frappe.db.set_value(REQUEST, name, "status", "Cancelled"),
		) as swept:
			report = migration.rollback()  # role-check: ok we run the way back, or a job
		swept.assert_called_once_with(request.name, "release_if_unpaid")
		self.assertNotIn("waits_for_payments", report)
		self.assertEqual(takeover.get_progress(), takeover.GIVEN_BACK)

	def pay_without_an_order(self, amount: float):
		request = self.create_pending_payment_request(self.quotation, amount)
		paid = {"status": "Paid", "creation": add_to_date(now_datetime(), minutes=-30)}
		frappe.db.set_value(REQUEST, request.name, paid)
		return request

	def test_an_order_lost_is_placed_before_the_end(self):  # role-check: ok the provider, then a job
		self.pay_without_an_order(self.quotation.grand_total)

		report = migration.rollback()

		self.assert_ordered(self.quotation.grand_total)
		self.assertNotIn("payments_without_an_order", report)
		self.assertEqual(takeover.get_progress(), takeover.GIVEN_BACK)

	def test_the_end_names_the_payments_that_have_no_order(self):  # role-check: ok the provider, then a job
		"""One the merchant booked by hand is settled, and is not named."""
		request = self.pay_without_an_order(self.quotation.grand_total - 1)

		with patch("commera.unplaced_payments.tell") as told:
			report = migration.rollback()

		self.assertEqual(report["payments_without_an_order"], [request.name])
		self.assertEqual(takeover.get_progress(), takeover.GIVEN_BACK)
		self.assertEqual(self.submitted_sales_orders(), [])
		about_it, the_end = (call.args for call in told.call_args_list)
		self.assertEqual(about_it[:2], ("Quotation", self.quotation.name))
		self.assertEqual(the_end[0], "Commera Settings")
		for word in the_end[2:4]:
			self.assertIn(request.name, word)
		with patch("commera.unplaced_payments.is_booked", return_value=True):
			self.assertEqual(unplaced_payments.name_all_left(), [])

	def test_how_long_a_payment_holds_the_end(self):
		request = self.create_pending_payment_request(self.quotation)  # role-check: ok this is the decor
		for status, reason, hours, held in (
			("Pending", "", 0, 1),
			("Pending", "", 6 * 24, 1),
			("Pending", "", 8 * 24, 0),
			("Expired", "unconfirmed", 6 * 24, 1),
			("Expired", "", 25, 0),
			("Not Paid", "", 23, 1),
			("Not Paid", "", 25, 0),
			("Paid", "", 0, 1),  # no order yet: the hourly run places it, or tells the shop
			("Paid", "", 8 * 24, 0),
			("Cancelled", "", 0, 0),
		):
			with self.subTest(status=status, reason=reason, hours=hours):
				values = {
					"status": status,
					"status_reason_code": reason,
					"creation": add_to_date(now_datetime(), hours=-hours),
				}
				frappe.db.set_value(REQUEST, request.name, values)
				self.assertEqual(way_back.count_open_payments(), held)


class TestWhoeverPaysByTransfer(PaymentCase):
	set_method = OfflineCase.set_method
	give_the_cart_an_address = OfflineCase.give_the_cart_an_address

	def setUp(self):
		super().setUp()
		ensure_bank_account()
		modes = get_qr_modes(get_default_company())
		self.set_method(
			"Transfer Before Shipping Payment Settings",
			only_customer_group="",
			payment_terms_template="",
			mode_of_payment=modes[0] if modes else None,
		)
		save_payment_integration("transfer_before_shipping", 1, {})
		ignore_erp_rule_options(self)
		self.give_the_cart_an_address()

	def choose_the_transfer(self):
		record_acceptance(self.quotation)
		frappe.set_user(self.shopper)
		open_checkout(frappe.get_doc("Quotation", self.quotation.name), TRANSFER)
		frappe.set_user("Administrator")

	def confirm(self) -> str:
		self.come_back_from_the_bank(self.ENDINGS[0], self.quotation.name)
		orders = self.submitted_sales_orders()
		self.assertEqual(len(orders), 1)
		return orders[0]

	def test_a_transfer_chosen_before_is_ordered_and_whoever_asked_nothing_orders_nothing(self):
		self.choose_the_transfer()
		self.assertTrue(migration.rollback()["waits_for_payments"], "the buyer has only to confirm")
		self.assertFalse(self.get_pages(self.plain))
		chosen = frappe.db.get_value("Quotation", self.quotation.name, CHOICE_FIELD)
		frappe.db.set_value("Quotation", self.quotation.name, CHOICE_FIELD, "")
		with self.assertRaises(frappe.PermissionError):
			self.call(self.shopper, self.ENDINGS[0], reference_id=self.quotation.name)
		frappe.db.set_value("Quotation", self.quotation.name, CHOICE_FIELD, chosen)

		self.confirm()

	def test_it_is_ordered_too_while_the_shop_is_taken_over_again(self):
		self.choose_the_transfer()
		self.confirm()  # a shop that never took an order keeps nothing open then (takeover.keeps_orders)
		for state in (takeover.RUNNING, takeover.STOPPED):
			with self.subTest(state=state):
				self.quotation = self.create_cart_quotation()
				self.give_the_cart_an_address()
				self.choose_the_transfer()
				self.assertTrue(migration.rollback()["waits_for_payments"])
				way_back.make_way_for_a_takeover()
				self.assertEqual(takeover.get_progress(), takeover.RUNNING)
				frappe.db.set_global(takeover.PROGRESS, state)
				self.assertFalse(self.get_pages(self.plain))

				self.confirm()

				frappe.db.set_global(takeover.PROGRESS, takeover.STOPPED)
				migration.run()  # for the next one

	def test_what_the_merchant_took_off_sale_is_not_ordered_meanwhile(self):
		self.choose_the_transfer()
		[page] = self.get_pages(self.plain)
		frappe.get_doc("Style Attribute Variant", page.name).update({"is_published": 0}).save()
		self.assertTrue(migration.rollback()["waits_for_payments"])

		frappe.db.savepoint("the_request_of_the_buyer")
		with self.assertRaisesRegex(frappe.ValidationError, "no longer for sale"):
			self.come_back_from_the_bank(self.ENDINGS[0], self.quotation.name)
		frappe.db.rollback(save_point="the_request_of_the_buyer")
		self.assertEqual(self.submitted_sales_orders(), [])

		frappe.db.set_value("Website Item", {"item_code": self.plain}, "published", 1)
		self.confirm()

	def test_what_the_former_shop_does_not_sell(self):
		first, second = self.variants
		by_hand = self.make_priced_plain_item()
		codes = [first, second, self.plain, by_hand]
		frappe.db.delete("Website Item", {"item_code": second})  # it follows its product
		for ticks, unsold in (
			({self.template: 1, first: 1}, set()),
			({self.template: 1, first: 0}, {first}),
			({self.template: 0, first: 1}, {second}),
			({self.template: 0, first: 0}, {first, second}),
		):
			with self.subTest(ticks=ticks):
				for code, tick in ticks.items():
					frappe.db.set_value("Website Item", {"item_code": code}, "published", tick)
				self.assertEqual(website_items.get_unsold_in_the_former_shop(codes), unsold)

	def test_what_waits_in_a_cart_is_ordered_though_its_page_has_left(self):
		"""The buyer chose to pay later and only has to confirm: nobody took the product off sale, the former shop sells it."""
		for moment, stopped_at in {"the pages hidden": "pages", "the pages gone": "payments"}.items():
			with self.subTest(moment=moment):
				self.quotation = self.create_cart_quotation()
				self.give_the_cart_an_address()
				cart = frappe.new_doc("Commera Cart")
				cart.update({"user": self.shopper, "cart_key": frappe.generate_hash(length=20)})
				cart.append("lines", {"item_code": self.plain, "qty": 1, "selected": 1})
				cart.db_insert()
				cart.lines[0].db_insert()
				self.choose_the_transfer()
				with patch.dict(migration.UNDO, {stopped_at: MagicMock(side_effect=ValueError)}):
					if stopped_at == "payments":
						self.assertTrue(migration.rollback()["waits_for_payments"])
						self.assertFalse(self.get_pages(self.plain))
					else:
						self.assertRaises(ValueError, migration.rollback)

				placed = {"event": "order_placed", "reference_name": self.confirm()}
				self.assertEqual(frappe.db.count("Commera Event", placed), 1)
				frappe.db.delete("Commera Cart", {"name": cart.name})
				migration.run()  # for the next one

	def read_as_the_buyer(self, order) -> None:
		for user, key in ((VISITOR, order.custom_order_access_key), (self.shopper, None)):
			with self.subTest(user=user):
				page = get_page_of_the_shop(user, "/account/orders/detail", order_id=order.name, key=key)
				self.assertEqual(page.status_code, 200)
				self.assertIn(order.name, page.get_data(as_text=True))
				self.call(user, f"{API}account.get_order", name=order.name, key=key)
				said = frappe.get_attr(f"{API}account.get_order")(order.name, key)
				self.assertEqual(said["name"], order.name)
				frappe.set_user("Administrator")

	def test_an_order_taken_here_is_read_by_its_buyer_and_the_team_during_and_after(self):
		self.choose_the_transfer()
		order = frappe.get_doc("Sales Order", self.confirm())
		set_order_access_key(order)
		order.reload()

		with patch.dict(migration.UNDO, reviews=MagicMock(side_effect=ValueError)):
			self.assertRaises(ValueError, migration.rollback)
		self.read_as_the_buyer(order)
		migration.rollback()
		self.assertEqual(takeover.get_progress(), takeover.GIVEN_BACK)
		self.read_as_the_buyer(order)

		for path in ("/track-order", "/account/orders", "/account/invoices/pay"):
			self.assertNotEqual(get_page_of_the_shop(self.shopper, path).status_code, 503, path)
		self.call(self.shopper, f"{API}papers.download_invoice", name="ZZ")
		self.call(self.shopper, f"{API}invoices.get_payment", name="ZZ", reference_id="ZZ")
		with self.assertRaises(frappe.PermissionError):
			self.call(self.shopper, f"{API}account.list_addresses")
		self.assertEqual(get_page_of_the_shop(VISITOR, "/account/wishlist").status_code, 503)
		frappe.set_user("Administrator")
		self.assertTrue(get_fulfilment_status(order.name))

	def test_an_invoice_offers_no_way_to_pay_this_shop_would_refuse(self):
		order = make_test_sales_order(order_type="Sales")
		order.db_set("owner", self.shopper)
		invoice = bill(order)
		offered = patch.object(invoice_payments, "get_methods", return_value=["ZZ Card"])
		for is_here in (True, False):
			with self.subTest(is_here=is_here), offered:
				if not is_here:
					migration.rollback()
					bump_epochs(*takeover.DOMAINS, immediate=True)
				frappe.set_user(self.shopper)
				said = invoice_payments.describe_invoice(invoice.name)
				frappe.set_user("Administrator")
				self.assertEqual(bool(said["payment_methods"]), is_here)

	def test_a_shop_that_never_sold_opens_no_page_of_orders(self):
		with patch.object(takeover, "keeps_orders", return_value=False):
			migration.rollback()  # role-check: ok we run the way back, or a job
			bump_epochs(*takeover.DOMAINS, immediate=True)
			self.assertEqual(get_page_of_the_shop(VISITOR, "/account/orders").status_code, 503)
