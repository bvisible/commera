# //// Neoffice — added file (no upstream equivalent)
"""A shop whose webshop was never taken over: closed to visitors, said so to the merchant, open once it is taken over."""

from unittest.mock import patch

import frappe
from frappe.utils import CallbackManager, add_to_date, set_request
from frappe.utils.jinja import get_template
from frappe.website.page_renderers.template_page import TemplatePage

from commera import guest_gates, old_addresses, old_shop_pages, shop_chrome
from commera.api.admin import home
from commera.api.admin import takeover as takeover_api
from commera.storefront import access as storefront_access
from commera.storefront.cache import bump_epochs
from commera.tests.guest_gate_support import CUSTOMER, VISITOR, GateCase, get_page_of_the_shop
from commera.webshop_catalog import migration, takeover

SETTINGS = "Commera Settings"
OLD_ITEM = "ZZ-OLD-CABLE"


class TestTheWebshopsShopIsTakenOver(GateCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_single_value(SETTINGS, "storefront_published", 1)
		self.put_online(OLD_ITEM)
		frappe.db.set_global(takeover.PROGRESS, None)
		self.write_journal({})
		self.set_age(days=-1)

	def put_online(self, item_code):
		"""A Website Item as the webshop leaves it: written without its events, which would make its product here."""
		if not frappe.db.exists("Item", item_code):
			item = frappe.new_doc("Item")
			item.update({"item_code": item_code, "item_name": item_code, "name": item_code})
			item.db_insert()
		if frappe.db.exists("Website Item", {"item_code": item_code, "published": 1}):
			return
		item = frappe.new_doc("Website Item")
		item.update({"item_code": item_code, "web_item_name": item_code, "published": 1})
		item.name = f"ZZ-{item_code}"
		item.db_insert()

	def set_age(self, days):
		"""The Website Items of this site, made so many days before or after Commera was switched on."""
		frappe.db.set_value(
			"Website Item", {"published": 1}, "creation", add_to_date(takeover.get_first_day(), days=days)
		)
		self.forget()

	def write_journal(self, journal):
		migration.save_journal(journal)
		self.forget()

	def forget(self):
		frappe.clear_document_cache(SETTINGS, SETTINGS)
		frappe.db.value_cache.pop(SETTINGS, None)
		bump_epochs(*takeover.DOMAINS, immediate=True)

	def test_a_visitor_never_sees_the_empty_list(self):
		self.assertTrue(takeover.is_awaited())
		self.assertFalse(storefront_access.is_storefront_published())
		with patch.object(takeover, "is_serving", return_value=False):
			self.assertEqual(get_page_of_the_shop(VISITOR, "/products").status_code, 503)

	def test_the_shop_opens_once_taken_over(self):
		self.write_journal({"settings": {}, "products": {}, "publication": {}})
		self.assertFalse(takeover.is_awaited())
		self.assertEqual(get_page_of_the_shop(VISITOR, "/products").status_code, 200)

	def test_a_takeover_that_stopped_halfway_opens_nothing(self):
		takeover.mark_start({})
		self.write_journal({"settings": {}})
		self.assertTrue(takeover.is_awaited())
		self.assertTrue(takeover.mark_end())
		self.forget()
		self.assertFalse(takeover.is_awaited())

	def test_a_website_item_saved_meanwhile_does_not_close_the_shop_again(self):
		takeover.mark_start({})
		takeover.mark_end()
		self.write_journal({"products": {}})  # the copy its job had read before the settings were there
		self.assertFalse(takeover.is_awaited())

	def test_a_takeover_that_put_nothing_online_opens_nothing(self):
		takeover.mark_start({})
		frappe.db.set_value(takeover.PAGE, {"is_published": 1}, "is_published", 0)
		self.assertFalse(takeover.mark_end())
		self.forget()
		self.assertTrue(takeover.is_awaited())

	def test_a_step_played_again_does_not_close_an_open_shop(self):
		takeover.mark_start({"settings": {}})
		self.assertIsNone(takeover.get_progress())

	def test_a_shop_undone_waits_again(self):
		takeover.mark_start({})
		takeover.mark_end()
		takeover.mark_undone({"settings": {}})
		self.assertEqual(takeover.get_progress(), takeover.DONE)
		takeover.mark_undone({})
		self.forget()
		self.assertTrue(takeover.is_awaited())

	def test_a_shop_filled_product_by_product_stays_open(self):
		frappe.db.set_value("Website Item", {"published": 1}, "published", 0)  # the site's own too
		self.put_online(self.size_item_codes[0])
		self.set_age(days=-1)
		self.assertFalse(takeover.is_awaited(), "its page is online here")

	def test_a_shop_that_never_had_a_webshop_stays_open_with_its_own_items(self):
		self.set_age(days=1)
		self.assertFalse(takeover.is_awaited())
		self.assertIsNone(takeover.get_state())

	def test_without_a_company_no_item_can_be_followed(self):
		self.set_age(days=1)
		frappe.db.set_single_value(SETTINGS, "company", None)
		self.forget()
		self.assertTrue(takeover.is_awaited())

	def test_nothing_online_leaves_nothing_to_take_over(self):
		frappe.db.set_value("Website Item", {"published": 1}, "published", 0)
		self.forget()
		self.assertFalse(takeover.is_awaited())

	def test_the_webshop_keeps_the_header_and_its_blocks(self):
		self.assertIsNone(shop_chrome.get_bridge())
		self.write_journal({"settings": {}})
		self.assertEqual(shop_chrome.get_bridge(shop_page=True)["catalogue_url"], "/products")

	def ask(self, path, resolved=None):
		set_request(method="GET", path=path)
		page = old_shop_pages.OldShopPage(resolved or path.split("?")[0].strip("/"))
		return page.can_render(), page

	def test_the_webshop_serves_the_addresses_both_shops_answer(self):
		with patch.object(takeover, "is_serving", return_value=True):
			listed, page = self.ask("/products?search=cable")
			self.assertTrue(listed)
			self.assertEqual(page.render().headers["Location"], "/all-products?search=cable")
			for path in ("/products/none-such", "/cart/checkout", "/about"):
				self.assertFalse(self.ask(path)[0], path)
		self.write_journal({"settings": {}})
		self.assertFalse(self.ask("/products")[0])

	def test_a_site_without_a_home_of_its_own_opens_on_the_webshops_list(self):
		with patch.object(takeover, "is_serving", return_value=True):
			mine, page = self.ask("/", "index")
			self.assertTrue(mine)
			self.assertEqual(page.render().headers["Location"], "/all-products")
			self.assertFalse(self.ask("/", "pages/welcome")[0], "the site chose its home")

	def test_an_address_nobody_knows_wears_the_shops_dress_only_after_the_takeover(self):
		def drawn_by():
			# Frappe looks for the page, then for its template by a name that says no app and that it keeps compiled
			page = TemplatePage("404")
			return page.app, get_template(page.template_path).filename

		app, template = drawn_by()
		self.assertNotEqual(app, "commera")
		self.assertTrue(template.startswith(frappe.get_app_path(app)), template)
		self.assertEqual(TemplatePage("cart/cart").app, "commera", "its other pages are served as before")

		self.write_journal({"settings": {}, "products": {}, "publication": {}})

		app, template = drawn_by()
		self.assertEqual(app, "commera")
		self.assertTrue(template.startswith(frappe.get_app_path("commera")), template)

	def test_the_pages_drawn_before_the_switch_is_saved_are_forgotten_too(self):
		self.enterContext(patch.object(frappe.db, "after_commit", CallbackManager()))
		with patch("frappe.website.utils.clear_website_cache") as forgotten:
			takeover.change_shop()
			forgotten.assert_called_once()
			frappe.db.after_commit.run()
			self.assertEqual(forgotten.call_count, 2)

	def test_a_takeover_that_fails_once_the_shop_is_open_has_told_it(self):
		told = []
		with (
			patch.object(migration, "RUNNERS", {}),
			patch.object(migration, "STEPS", ()),
			patch.object(migration, "repair_item_groups"),
			patch.object(migration, "get_included_products", return_value=([], {})),
			patch.object(migration.shop_listing, "backfill", side_effect=ValueError),
			patch.object(takeover, "mark_end", return_value=True),
			patch.object(takeover, "change_shop", side_effect=lambda: told.append("changed")),
			patch.object(frappe.db, "commit", side_effect=lambda: told.append("saved")),
		):
			self.assertRaises(ValueError, migration.run_steps)

		self.assertEqual(told[-2:], ["changed", "saved"])

	def test_no_old_address_moves_before_the_takeover(self):
		old_addresses.remember("all-products", "/products")
		set_request(method="GET", path="/all-products")
		renderer = old_addresses.OldAddressRenderer("all-products")
		with patch.object(takeover, "is_serving", return_value=True):
			self.assertFalse(renderer.can_render(), "both lists would send the visitor back and forth")
			item = {"item_code": OLD_ITEM, "published": 1}
			frappe.db.set_value("Website Item", item, "route", "products/zz-moved")
			old_addresses.remember("zz-former", "/products/zz-moved")
			set_request(method="GET", path="/zz-former")
			self.assertTrue(old_addresses.OldAddressRenderer("zz-former").can_render())
			set_request(method="GET", path="/all-products")
		self.write_journal({"settings": {}})
		self.assertTrue(renderer.can_render())

	def test_the_webshops_cart_follows_its_own_rules_until_then(self):
		cart = "webshop.webshop.shopping_cart.cart.update_cart"
		with patch.object(takeover, "is_serving", return_value=True):
			self.assertIsNone(guest_gates.get_method_class(cart))
		self.write_journal({"settings": {}})
		self.assertEqual(guest_gates.get_method_class(cart), guest_gates.BUYING)

	def test_the_websites_own_home_and_its_sitemaps_stay(self):
		with patch.object(takeover, "is_serving", return_value=True):
			self.assertTrue(takeover.keeps("a-page-of-the-site"))
			self.assertTrue(takeover.keeps("sitemap_index.xml"))
			self.assertFalse(takeover.keeps("index"))
			self.assertFalse(takeover.keeps("products/list.html"))

	def test_home_says_it_and_offers_to_bring_the_shop_over(self):
		said = home.get_home()
		self.assertFalse(said["published"])
		self.assertEqual(said["takeover"]["status"], "waiting")
		self.assertEqual(said["takeover"]["products"], frappe.db.count("Website Item", {"published": 1}))
		with (
			patch("frappe.enqueue") as enqueue,
			patch.object(migration, "get_shops_sold_offline", return_value=[]),  # the site may have some
		):
			takeover_api.start_takeover()
		self.assertEqual(enqueue.call_args.kwargs["job_id"], takeover.JOB)

	def test_only_the_shops_owner_starts_it(self):
		self.as_user(CUSTOMER)
		self.assertRaises(frappe.PermissionError, takeover_api.start_takeover)

	def test_a_takeover_that_fails_is_said(self):
		self.addCleanup(frappe.cache.delete_value, takeover.FAILED)
		with (
			patch.object(migration, "run", side_effect=ValueError),
			patch.object(frappe.db, "rollback"),
			patch.object(frappe.db, "commit"),
		):
			self.assertRaises(ValueError, takeover.take_over)
		self.assertEqual(takeover.get_state()["status"], "failed")
