# //// Neoffice — added file (no upstream equivalent): Settings → Google Merchant, played by the person who runs the shop.
from unittest.mock import patch

import frappe
import requests
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.utils import add_to_date, now_datetime, set_request
from frappe.website.serve import get_response

from commera import google_taxonomy
from commera import merchant_feed_rules as rules
from commera.api.admin import google_feed
from commera.discovery.merchant_feed import FEED_PATH, GOOGLE_NAMESPACE
from commera.merchant_feed_shop import ShopFeed as MerchantFeed
from commera.platform.roles import COMMERA_ADMIN
from commera.tests.test_merchant_feed_rules import FeedRulesCase, settings

G = f"{{{GOOGLE_NAMESPACE}}}"
MERCHANT = "google-merchant-admin@example.com"
SHOPPER = "google-merchant-shopper@example.com"
GOOGLEBOT = "Mozilla/5.0 (compatible; Googlebot/2.1; +http://www.google.com/bot.html)"
LIST = """# Google_Product_Taxonomy_Version: 2021-09-21
436 - Furniture
443 - Furniture > Chairs
2002 - Furniture > Chairs > Rocking Chairs
536 - Home & Garden
"""


class GoogleMerchantCase(FeedRulesCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(self.put_last_read_back, rules.get_last_read())
		frappe.db.delete("Singles", {"doctype": rules.SETTINGS, "field": rules.LAST_READ})
		categories = patch.object(
			google_taxonomy, "get_categories", return_value=google_taxonomy.parse_list(LIST)
		)
		categories.start()
		self.addCleanup(categories.stop)
		create_user(MERCHANT, COMMERA_ADMIN)
		create_user(SHOPPER, "Customer")

	@staticmethod
	def put_last_read_back(value):
		frappe.db.delete("Singles", {"doctype": rules.SETTINGS, "field": rules.LAST_READ})
		if value:
			frappe.db.set_single_value(rules.SETTINGS, rules.LAST_READ, value)

	def as_merchant(self):
		frappe.set_user(MERCHANT)


class TestTheSwitches(GoogleMerchantCase):
	def test_the_merchant_turns_the_feed_on_and_its_address_gets_a_key(self):
		self.use_settings(None)
		self.as_merchant()

		page = google_feed.save_google_merchant(on=1)

		token = rules.get_token()
		self.assertTrue(page["on"] and page["has_key"])
		self.assertGreaterEqual(len(token), 32)
		self.assertTrue(page["addresses"][0]["address"].endswith(f"{FEED_PATH}?token={token}"))

	def test_a_feed_google_already_reads_without_a_key_keeps_its_address(self):
		self.use_settings(settings(on=False))
		frappe.db.set_single_value(rules.SETTINGS, rules.LAST_READ, now_datetime())
		self.as_merchant()

		self.assertFalse(google_feed.save_google_merchant(on=1)["has_key"])

	def test_one_switch_leaves_the_others_as_they_were(self):
		self.use_settings(settings(on=True, token="zz-kept"))
		self.as_merchant()

		page = google_feed.save_google_merchant(second_hand=0)

		self.assertEqual((page["on"], page["second_hand"], page["weight"]), (True, False, True))
		self.assertEqual(rules.get_token(), "zz-kept")

	def test_without_the_weight_the_feed_says_none(self):
		name, codes = self.make_product("NOWEIGHT", {"M": (80, None)})
		frappe.db.set_value("Item", codes["M"], {"weight_per_unit": 2, "weight_uom": "Kg"})
		self.assertEqual(self.items_of(name)[codes["M"]].findtext(f"{G}shipping_weight"), "2 kg")
		before = MerchantFeed().get_cache_key()
		self.as_merchant()
		google_feed.save_google_merchant(weight=0)
		frappe.set_user("Administrator")

		self.assertIsNone(self.items_of(name)[codes["M"]].find(f"{G}shipping_weight"))
		self.assertNotEqual(MerchantFeed().get_cache_key(), before, "the build before is not served again")

	def test_a_new_key_closes_the_address_before(self):
		self.use_settings(settings(token="zz-before"))
		self.as_merchant()

		google_feed.change_feed_key()

		self.assertFalse(rules.is_served("zz-before"))
		self.assertTrue(rules.is_served(rules.get_token()))

	def test_a_shopper_and_a_visitor_reach_none_of_it(self):
		group = self.make_group("Closed")
		calls = (
			(google_feed.get_google_merchant, {}),
			(google_feed.save_google_merchant, {"on": 0}),
			(google_feed.change_feed_key, {}),
			(google_feed.get_feed_counts, {}),
			(google_feed.get_feed_products, {"reason": "no_image"}),
			(google_feed.get_google_categories, {}),
			(google_feed.search_google_categories, {"search_text": "chairs"}),
			(google_feed.save_google_category, {"group": group, "sent": 0}),
		)
		for user in (SHOPPER, "Guest"):
			frappe.set_user(user)
			for method, params in calls:
				with self.subTest(user=user, method=method.__name__):
					self.assertRaises(frappe.PermissionError, method, **params)


class TestWhatGoogleGot(GoogleMerchantCase):
	def test_products_are_counted_once_whatever_their_sizes(self):
		before = google_feed.get_feed_counts()
		self.make_product("COUNT-SENT", {"M": (80, None), "L": (90, None)})
		bare, _ = self.make_product("COUNT-BARE", {"M": (80, None), "L": (90, None)})
		frappe.db.delete("Website Slideshow Item", {"parent": bare})
		self.as_merchant()

		after = google_feed.get_feed_counts()

		self.assertEqual(after["sent"] - before["sent"], 1)
		self.assertEqual(after["left_out"] - before["left_out"], 1)
		self.assertEqual(sum(row["count"] for row in after["reasons"]), after["left_out"])

	def test_the_products_behind_a_figure_are_named(self):
		bare, _ = self.make_product("NAMED-BARE", {"M": (80, None)})
		frappe.db.delete("Website Slideshow Item", {"parent": bare})
		style = frappe.db.get_value("Style Attribute Variant", bare, "item_style")
		with patch.object(google_feed, "SHOWN_PRODUCTS", 10_000):
			self.as_merchant()
			answer = google_feed.get_feed_products("no_image")

		self.assertIn((bare, style), {(row["name"], row["product"]) for row in answer["products"]})
		self.assertEqual(answer["count"], len(answer["products"]))

	def test_a_product_with_neither_a_barcode_nor_a_brand_is_sent_and_said_to_complete(self):
		plain, _ = self.make_product("PLAIN", {"M": (80, None)})
		coded, codes = self.make_product("CODED", {"M": (80, None)})
		item = frappe.get_doc("Item", codes["M"])
		item.append("barcodes", {"barcode": "4006381333931", "barcode_type": "EAN"})
		item.save(ignore_permissions=True)

		def get_to_complete():
			feed = MerchantFeed()
			feed.build()
			return feed.report["pages"]["to_complete"]

		to_complete = get_to_complete()
		self.assertIn(plain, to_complete)
		self.assertNotIn(coded, to_complete)

		brand = frappe.get_doc({"doctype": "Brand", "brand": f"ZZ {frappe.generate_hash(length=6)}"})
		style = frappe.db.get_value("Style Attribute Variant", plain, "item_style")
		frappe.db.set_value("Item", style, "brand", brand.insert(ignore_permissions=True).name)
		self.assertNotIn(plain, get_to_complete())

	def test_a_gift_card_never_goes_to_google(self):
		name, codes = self.make_product("GIFT", {"M": (80, None)})
		with patch("commera.merchant_feed_shop.get_card_items", return_value={codes["M"]}):
			feed = MerchantFeed()
			feed.build()

			self.assertEqual(self.items_of(name), {})
			self.assertIn(name, feed.report["pages"]["left_out"]["gift_card"])


class TestWhenGoogleCame(GoogleMerchantCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_single_value("Commera Settings", "storefront_published", 1)

	def read_feed(self, user_agent):
		frappe.set_user("Guest")
		set_request(method="GET", path=FEED_PATH, headers={"User-Agent": user_agent})
		frappe.local.form_dict = frappe._dict()
		self.assertEqual(get_response().status_code, 200)
		frappe.set_user("Administrator")

	def test_a_visit_of_google_is_written_down_and_a_browsers_is_not(self):
		self.read_feed("Mozilla/5.0 (Macintosh)")
		self.assertIsNone(rules.get_last_read())

		self.read_feed(GOOGLEBOT)
		self.as_merchant()

		self.assertTrue(google_feed.get_google_merchant()["last_read"])
		self.assertTrue(frappe.local.flags.commit, "a page read by GET is rolled back without it")

	def test_visits_close_together_are_written_once(self):
		just_before = str(add_to_date(now_datetime(), minutes=-1))
		frappe.db.set_single_value(rules.SETTINGS, rules.LAST_READ, just_before)
		written = rules.get_last_read()

		self.read_feed(GOOGLEBOT)

		self.assertEqual(rules.get_last_read(), written)


class TestTheCategories(GoogleMerchantCase):
	def setUp(self):
		super().setUp()
		self.parent = self.make_group("Seats")
		self.child = self.make_group("Seats Child", self.parent)
		self.product, self.codes = self.make_product("SEAT", {"M": (80, None)})
		self.put_in_group(self.product, self.child)

	def row(self, group, rows=None):
		return next(row for row in rows or google_feed.get_google_categories() if row["group"] == group)

	def test_the_category_chosen_is_what_the_feed_says(self):
		self.as_merchant()

		rows = google_feed.save_google_category(self.child, category="443")

		self.assertEqual(self.row(self.child, rows)["category_label"], "Furniture \u203a Chairs")
		frappe.set_user("Administrator")
		item = self.items_of(self.product)[self.codes["M"]]
		self.assertEqual(item.findtext(f"{G}google_product_category"), "443")

	def test_a_group_without_its_own_shows_the_one_above(self):
		frappe.db.set_value("Item Group", self.parent, rules.CATEGORY, "436")
		self.as_merchant()

		row = self.row(self.child)

		self.assertEqual((row["category"], row["inherited_label"]), ("", "Furniture"))

	def test_a_group_switched_off_leaves_its_products_out(self):
		self.as_merchant()

		rows = google_feed.save_google_category(self.child, sent=0)

		self.assertFalse(self.row(self.child, rows)["sent"])
		frappe.set_user("Administrator")
		self.assertEqual(self.items_of(self.product), {})

	def test_a_group_left_out_from_above_says_so(self):
		frappe.db.set_value("Item Group", self.parent, rules.EXCLUDED, 1)
		self.as_merchant()

		row = self.row(self.child)

		self.assertEqual((row["sent"], row["left_out_above"]), (False, True))

	def test_a_category_google_does_not_have_is_refused(self):
		self.as_merchant()

		self.assertRaises(
			frappe.ValidationError, google_feed.save_google_category, self.child, category="999999"
		)
		self.assertRaises(
			frappe.DoesNotExistError, google_feed.save_google_category, "ZZ No Such Group", sent=0
		)

	def test_the_search_wants_every_word_and_gives_the_nearest_first(self):
		self.as_merchant()

		found = [row["value"] for row in google_feed.search_google_categories("chairs furni")]

		self.assertEqual(found, ["443", "2002"])
		self.assertEqual([row["value"] for row in google_feed.search_google_categories("536")], ["536"])


class TestGooglesList(FeedRulesCase):
	def test_google_out_of_reach_leaves_the_list_empty_and_is_not_asked_again_at_once(self):
		key = "commera:google_taxonomy:en-US"
		self.addCleanup(frappe.cache.delete_value, key)
		frappe.cache.delete_value(key)
		with patch("commera.google_taxonomy.requests.get", side_effect=requests.ConnectionError) as get:
			self.assertEqual(google_taxonomy.get_categories("en"), {})
			self.assertEqual(google_taxonomy.get_categories("en"), {})

		get.assert_called_once()

	def test_what_an_old_shop_typed_in_full_stays_as_it_was_typed(self):
		self.assertEqual(google_taxonomy.get_label("Furniture > Chairs", {}), "Furniture \u203a Chairs")
