# //// Neoffice — added file (no upstream equivalent)
"""What the search engines are told of the shop's pages (indexnow.py), and the other apps' sitemaps in the shop's index.
The merchant's own acts are played by the shop's admin."""

from unittest.mock import Mock, patch

import frappe
import requests
from frappe.utils import set_request

from commera import indexnow, indexnow_sending, site_sitemap
from commera.api.admin import search_engines
from commera.catalog.publish import save_publish_state
from commera.tests.guest_gate_support import CUSTOMER
from commera.tests.test_admin_shops import ShopScreenCase
from commera.webshop_catalog import migration
from commera.www import sitemap

BASE = "https://zz-shop.example"
OLD_SHOP = "Webshop Settings"


class IndexNowCase(ShopScreenCase):
	def setUp(self):
		super().setUp()
		self.forget()
		self.addCleanup(self.forget)
		self.post = Mock(return_value=Mock(status_code=202, text=""))
		for target, value in (
			("requests.post", self.post),
			("commera.indexnow_sending.get_public_base", lambda: BASE),
			("commera.indexnow_sending.get_open_shops", lambda: [None]),
		):
			replaced = patch(target, value)
			replaced.start()
			self.addCleanup(replaced.stop)

	def save(self, **values):
		page = frappe.get_doc("Style Attribute Variant", self.variant.name)
		page.update(values)
		page.save(ignore_permissions=True)

	def forget(self):
		for key in (indexnow.PAGES, indexnow.GONE, indexnow.MOVED, indexnow_sending.LAST_STATE):
			frappe.cache.delete_value(key)

	def turn_on(self):
		search_engines.save_search_engines(on=1)
		self.forget()

	def sent(self) -> list:
		"""The addresses of the requests made since the last look."""
		indexnow_sending.send_changes()
		addresses = [url for call in self.post.call_args_list for url in call.kwargs["json"]["urlList"]]
		self.post.reset_mock()
		return addresses

	def address(self, route: str | None = None) -> str:
		return f"{BASE}/products/{route or self.variant.route}"


class TestWhatIsTold(IndexNowCase):  # role-check: ok the scheduler sends, and nothing here makes a quotation
	def test_nothing_leaves_a_shop_that_never_turned_it_on(self):
		self.assertFalse(search_engines.get_search_engines()["on"])

		self.save()

		self.assertEqual(self.sent(), [])
		self.assertFalse(frappe.cache.smembers(indexnow.PAGES))

	def test_a_page_saved_several_times_is_told_once_with_the_shops_key(self):
		self.turn_on()
		self.save()
		self.save()

		indexnow_sending.send_changes()

		body = self.post.call_args.kwargs["json"]
		self.assertEqual(body["urlList"].count(self.address()), 1)
		self.assertEqual((body["host"], body["key"]), ("zz-shop.example", indexnow.get_active_key()))
		self.assertEqual(body["keyLocation"], f"{BASE}/{body['key']}.txt")
		self.post.reset_mock()
		self.assertEqual(self.sent(), [])

	def test_a_draft_is_never_told(self):
		frappe.db.set_value("Style Attribute Variant", self.variant.name, "is_published", 0)
		self.turn_on()

		self.save()

		self.assertEqual(self.sent(), [])

	def test_a_page_taken_off_sale_is_told_one_by_one_or_in_bulk(self):
		self.turn_on()
		self.save(is_published=0)
		self.assertEqual(self.sent(), [self.address()])

		save_publish_state(1, [self.variant.name])
		self.assertEqual(self.sent(), [self.address()])
		save_publish_state(0, [self.variant.name])
		self.assertEqual(self.sent(), [self.address()])

	def test_a_page_that_moves_is_told_at_both_addresses(self):
		self.turn_on()
		old = self.variant.route
		self.save(route="zz-another-address")

		self.assertEqual(set(self.sent()), {self.address(old), self.address("zz-another-address")})

	def test_an_item_that_sells_out_or_comes_back_is_told_and_no_other_movement(self):
		self.turn_on()
		code = self.variant.sizes[0].item_code
		stock = {"in_stock": 1}
		with patch(
			"commera.indexnow_sending.get_available_stocks", lambda codes, _: {c: stock for c in codes}
		):

			def move():
				indexnow.on_stock_ledger_entry(frappe._dict(item_code=code))
				return self.sent()

			self.assertEqual(move(), [self.address()])
			self.assertEqual(move(), [])
			stock["in_stock"] = 0
			self.assertEqual(move(), [self.address()])
			stock["in_stock"] = 1
			indexnow.on_sales_order(frappe._dict(items=[frappe._dict(item_code=code)]))
			self.assertEqual(self.sent(), [self.address()])

	def test_an_engine_that_does_not_answer_is_logged_and_nothing_breaks(self):
		self.turn_on()
		for answer in (
			{"side_effect": requests.ConnectionError("down")},
			{"side_effect": None, "return_value": Mock(status_code=422, text="wrong key")},
		):
			self.post.configure_mock(**answer)
			indexnow.note_pages([self.variant.name])
			with patch("frappe.log_error") as logged:
				indexnow_sending.send_changes()
			self.assertEqual(logged.call_count, 1)


class TestWhoIsTold(ShopScreenCase):
	def test_a_shop_for_businesses_or_signed_in_customers_tells_nothing(self):
		with patch("commera.indexnow_sending.is_storefront_published", return_value=True):
			for closed in (
				"shop.is_business_only",
				"shop.is_in_maintenance",
				"guest_gates.requires_sign_in",
			):
				with self.subTest(closed), patch(f"commera.{closed}", return_value=True):
					self.assertEqual(indexnow_sending.get_open_shops(), [])

	def test_a_bench_without_a_public_name_tells_nothing(self):
		with patch("commera.indexnow_sending.shop.get_profile", return_value=None):
			for url, base in (
				("http://prod.local", ""),
				("http://localhost:8000", ""),
				(BASE + "/", BASE),
			):
				with patch("commera.indexnow_sending.get_url", return_value=url):
					self.assertEqual(indexnow_sending.get_public_base(), base)


class TestTheSetting(ShopScreenCase):
	def test_the_key_is_made_once_and_served_only_while_it_is_on(self):
		search_engines.save_search_engines(on=1)
		key = indexnow.get_active_key()
		self.assertRegex(key, r"^[0-9a-f]{32}$")
		page = indexnow.KeyRenderer(f"{key}.txt")
		self.assertTrue(page.can_render())
		self.assertEqual(page.render().get_data(as_text=True), key)
		self.assertFalse(indexnow.KeyRenderer("robots.txt").can_render())

		self.assertFalse(search_engines.save_search_engines(on=0)["on"])
		self.assertFalse(indexnow.KeyRenderer(f"{key}.txt").can_render())
		self.assertFalse(indexnow.KeyRenderer("None.txt").can_render())
		search_engines.save_search_engines(on=1)
		self.assertEqual(indexnow.get_active_key(), key)

	def test_the_sitemap_is_given_and_the_key_is_not(self):
		data = search_engines.get_search_engines()

		self.assertTrue(data["sitemaps"])
		for row in data["sitemaps"]:
			self.assertRegex(row["address"], r"^https?://.+/sitemap\.xml$")
		self.assertNotIn("key", data)

	def test_a_customer_neither_reads_nor_changes_it(self):
		frappe.set_user(CUSTOMER)

		self.assertRaises(frappe.PermissionError, search_engines.get_search_engines)
		self.assertRaises(frappe.PermissionError, search_engines.save_search_engines, on=1)


class TestTheOtherAppsSitemaps(ShopScreenCase):  # role-check: ok a crawler reads the index, no quotation is made
	def entries(self, **methods) -> list:
		real_hooks, real_attr = frappe.get_hooks, frappe.get_attr

		def hooks(hook=None, *args, **kwargs):
			if hook == "sitemap_index_entries":
				return ["commera.site_sitemap.index_entries", *methods]
			return real_hooks(hook, *args, **kwargs)

		with (
			patch("frappe.get_hooks", hooks),
			patch("frappe.get_attr", lambda name: methods.get(name) or real_attr(name)),
			patch("frappe.log_error"),
		):
			set_request(method="GET", path="/sitemap.xml")
			context = frappe._dict()
			sitemap.get_context(context)
			return [row["loc"].rsplit("/", 1)[-1] for row in context.sitemaps]

	def test_the_job_openings_are_in_the_shops_index_even_when_another_app_fails(self):
		names = self.entries(jobs=lambda: ["sitemap_jobs.xml"], broken=Mock(side_effect=ValueError))

		self.assertEqual(names.count("sitemap_jobs.xml"), 1)
		self.assertEqual(len(names), len(set(names)))

	def test_an_app_with_nothing_to_say_adds_nothing(self):
		self.assertEqual(self.entries(jobs=lambda: []), self.entries())


class TestTheSwitchOver(ShopScreenCase):
	def test_a_merchant_who_had_it_on_in_the_old_shop_keeps_it_with_its_key(self):
		if not frappe.db.exists("DocType", OLD_SHOP) or not frappe.get_meta(OLD_SHOP).has_field(
			"enable_indexnow"
		):
			self.skipTest("the old shop had no IndexNow here")
		frappe.db.set_single_value(indexnow.SETTINGS, {indexnow.ON: 0, indexnow.KEY: ""})
		frappe.clear_document_cache(indexnow.SETTINGS)
		frappe.db.set_single_value(OLD_SHOP, {"enable_indexnow": 0, "indexnow_key": "abc123"})
		self.assertEqual(migration.copy_indexnow_settings({}), {})

		frappe.db.set_single_value(OLD_SHOP, "enable_indexnow", 1)
		journal = {}
		migration.copy_indexnow_settings(journal)

		self.assertEqual(indexnow.get_active_key(), "abc123")
		self.assertEqual(journal["indexnow"], {indexnow.ON: 0, indexnow.KEY: ""})
