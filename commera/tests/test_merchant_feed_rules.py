# //// Neoffice — added file (no upstream equivalent): what the merchant's Google settings decide in Commera's feed.
from unittest.mock import patch

import frappe
from frappe.utils import set_request
from frappe.website.serve import get_response

from commera import merchant_feed_rules as rules
from commera.api.admin.google_feed import get_feed_report
from commera.discovery.llms_txt import LlmsTxt
from commera.discovery.merchant_feed import FEED_PATH, GOOGLE_NAMESPACE, merchant_id
from commera.merchant_feed_shop import ShopFeed as MerchantFeed
from commera.tests import test_merchant_feed
from commera.tests.shop_sheet_support import use_sheets
from commera.tests.test_market_card_prices import CardPriceTestCase
from commera.webshop_catalog import shop_sheet
from commera.webshop_catalog.fields import install_fields

G = f"{{{GOOGLE_NAMESPACE}}}"
ROOT_GROUP = "All Item Groups"
TOKEN = "zz-r2-feed-token"


def settings(on=True, token="", second_hand=True):
	return {"on": on, "token": token, "second_hand": second_hand}


class FeedRulesCase(CardPriceTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		# Every migrated site has the feed's fields; these tests do not wait for a migrate to make them.
		install_fields("google_feed")
		use_sheets(cls)

	def setUp(self):
		super().setUp()
		self.use_settings(settings())

	def use_settings(self, values):
		"""Store the merchant's choices as the form does; None is a shop that never made them."""
		names = (rules.ON, rules.TOKEN, rules.SECOND_HAND)
		before = {name: frappe.db.get_single_value(rules.SETTINGS, name) for name in names}
		self.addCleanup(self.put_settings_back, before, rules.get_token())
		frappe.db.delete("Singles", {"doctype": rules.SETTINGS, "field": ("in", names)})
		if values:
			frappe.db.set_single_value(rules.SETTINGS, rules.ON, int(values["on"]))
			frappe.db.set_single_value(rules.SETTINGS, rules.SECOND_HAND, int(values["second_hand"]))
		rules.store_token(values["token"] if values else "")

	@staticmethod
	def put_settings_back(before, token):
		for name in (rules.ON, rules.SECOND_HAND):
			frappe.db.delete("Singles", {"doctype": rules.SETTINGS, "field": name})
			if before[name] is not None:
				frappe.db.set_single_value(rules.SETTINGS, name, before[name])
		rules.store_token(token)

	def feed(self, feed=None):
		return test_merchant_feed.TestMerchantFeed.feed(self, feed)

	def items_of(self, name):
		return test_merchant_feed.TestMerchantFeed.items_of(self, name)

	def make_group(self, label, parent=ROOT_GROUP, **values):
		group = frappe.get_doc(
			{
				"doctype": "Item Group",
				"item_group_name": f"ZZ R2 {label} {frappe.generate_hash(length=6)}",
				"parent_item_group": parent,
				"is_group": 1,
				**values,
			}
		)
		return group.insert(ignore_permissions=True).name

	def put_in_group(self, variant, group):
		frappe.db.set_value("Style Attribute Variant", variant, "item_group", group)

	def exclude_item(self, item_code):
		shop_sheet.write_item(item_code, {"exclude_from_google_shopping": 1})

	def report(self):
		feed = MerchantFeed()
		feed.build()
		return feed.report

	def left_out(self, report, reason):
		return report["left_out"].get(reason, 0)


class TestWhatTheMerchantKeptOut(FeedRulesCase):
	def test_an_item_ticked_out_is_left_out(self):
		name, codes = self.make_product("TICKED", {"M": (80, None), "L": (90, None)})
		self.exclude_item(codes["L"])

		self.assertEqual(set(self.items_of(name)), {codes["M"]})

	def test_a_product_whose_style_item_is_ticked_out_goes_with_all_its_sizes(self):
		name, codes = self.make_product("STYLE", {"M": (80, None), "L": (90, None)})
		style = frappe.db.get_value("Style Attribute Variant", name, "item_style")
		self.exclude_item(style)

		self.assertEqual(self.items_of(name), {})

	def test_a_group_ticked_out_leaves_out_its_products_and_those_of_every_group_below(self):
		parent = self.make_group("Out", **{rules.EXCLUDED: 1})
		child = self.make_group("Out Child", parent)
		elsewhere = self.make_group("Kept")
		inside, _ = self.make_product("INSIDE", {"M": (80, None)})
		below, _ = self.make_product("BELOW", {"M": (80, None)})
		apart, apart_codes = self.make_product("APART", {"M": (80, None)})
		for name, group in ((inside, parent), (below, child), (apart, elsewhere)):
			self.put_in_group(name, group)

		self.assertEqual(self.items_of(inside), {})
		self.assertEqual(self.items_of(below), {})
		self.assertEqual(set(self.items_of(apart)), {apart_codes["M"]})

	def test_second_hand_units_are_left_out_when_the_merchant_sends_none(self):
		name, codes = self.make_product("USED", {"M": (80, None)})
		with patch("commera.merchant_feed_shop.get_conditions", return_value={codes["M"]: "Second-hand"}):
			self.use_settings(settings(second_hand=False))
			self.assertEqual(self.items_of(name), {})

			self.use_settings(settings(second_hand=True))
			sent = self.items_of(name)

		self.assertEqual(sent[codes["M"]].findtext(f"{G}condition"), "used")

	def test_saving_another_setting_does_not_stop_the_second_hand_units(self):
		self.use_settings(None)
		install_fields("google_feed")

		frappe.get_doc(rules.SETTINGS).save(ignore_permissions=True)

		self.assertTrue(rules.sends_second_hand())

	def test_a_merchant_who_sends_none_is_not_brought_back_by_a_migrate(self):
		self.use_settings(settings(second_hand=False))

		install_fields("google_feed")

		self.assertFalse(rules.sends_second_hand())


class TestWhatGoogleIsToldAbout(FeedRulesCase):
	def test_the_category_is_the_groups_or_its_nearest_ancestors(self):
		parent = self.make_group("Cat", **{rules.CATEGORY: "Apparel & Accessories > Clothing"})
		child = self.make_group("Cat Child", parent)
		bare = self.make_group("Cat Bare")
		named, named_codes = self.make_product("NAMED", {"M": (80, None)})
		inherited, inherited_codes = self.make_product("INHERITED", {"M": (80, None)})
		nameless, nameless_codes = self.make_product("NAMELESS", {"M": (80, None)})
		for name, group in ((named, parent), (inherited, child), (nameless, bare)):
			self.put_in_group(name, group)

		for name, codes, expected in (
			(named, named_codes, "Apparel & Accessories > Clothing"),
			(inherited, inherited_codes, "Apparel & Accessories > Clothing"),
			(nameless, nameless_codes, None),
		):
			with self.subTest(expected=expected):
				item = self.items_of(name)[codes["M"]]
				self.assertEqual(item.findtext(f"{G}google_product_category"), expected)

	def test_the_category_written_on_the_product_goes_before_its_groups(self):
		group = self.make_group("Cat Own", **{rules.CATEGORY: "Apparel & Accessories"})
		name, codes = self.make_product("OWN", {"M": (80, None)})
		self.put_in_group(name, group)
		product = frappe.db.get_value("Style Attribute Variant", name, "item_style")
		shop_sheet.write_item(product, {"google_product_category": "Home & Garden > Linens"})

		item = self.items_of(name)[codes["M"]]

		self.assertEqual(item.findtext(f"{G}google_product_category"), "Home & Garden > Linens")

	def test_the_category_written_on_a_variant_goes_first_and_reaches_a_cached_feed(self):
		name, codes = self.make_product("OWNSIZE", {"M": (80, None)})
		product = frappe.db.get_value("Style Attribute Variant", name, "item_style")
		shop_sheet.write_item(product, {"google_product_category": "Home & Garden > Linens"})
		before = rules.get_cache_part()
		shop_sheet.write_item(codes["M"], {"google_product_category": "4171"})

		item = self.items_of(name)[codes["M"]]

		self.assertEqual(item.findtext(f"{G}google_product_category"), "4171")
		self.assertNotEqual(rules.get_cache_part(), before)

	def test_the_weight_is_sent_in_a_unit_google_reads(self):
		name, codes = self.make_product("WEIGHT", {"M": (80, None), "L": (90, None)})
		frappe.db.set_value("Item", codes["M"], {"weight_per_unit": 0.5, "weight_uom": "Kg"})
		frappe.db.set_value("Item", codes["L"], {"weight_per_unit": 3, "weight_uom": "Nos"})

		items = self.items_of(name)

		self.assertEqual(items[codes["M"]].findtext(f"{G}shipping_weight"), "0.5 kg")
		self.assertIsNone(items[codes["L"]].find(f"{G}shipping_weight"), "a unit Google does not read")

	def test_a_weight_in_grams_pounds_or_ounces_keeps_its_unit(self):
		self.assertEqual(rules.format_weight(250, "Gram"), "250 g")
		self.assertEqual(rules.format_weight(1.25, "Lb"), "1.25 lb")
		self.assertEqual(rules.format_weight(8, "Oz"), "8 oz")
		self.assertIsNone(rules.format_weight(0, "Kg"))
		self.assertIsNone(rules.format_weight(None, None))


class TestTheReport(FeedRulesCase):
	def test_it_says_what_was_sent_and_what_was_left_out_and_why(self):
		before = self.report()
		_sent, _ = self.make_product("REP-SENT", {"M": (80, None), "L": (90, None)})
		_free, _ = self.make_product("REP-FREE", {"M": (0, None)})
		bare, _ = self.make_product("REP-BARE", {"M": (80, None)})
		frappe.db.delete("Website Slideshow Item", {"parent": bare})
		_ticked, ticked_codes = self.make_product("REP-OUT", {"M": (80, None)})
		self.exclude_item(ticked_codes["M"])

		after = self.report()

		self.assertEqual(after["sent"] - before["sent"], 2)
		for reason in ("no_price", "no_image", "excluded"):
			with self.subTest(reason):
				self.assertEqual(self.left_out(after, reason) - self.left_out(before, reason), 1)

	def test_it_travels_with_the_cached_build(self):
		self.make_product("REP-CACHED", {"M": (80, None)})
		test_merchant_feed.TestMerchantFeed.use_feed_cache(self)
		built = MerchantFeed()
		built.get_xml()

		cached = MerchantFeed()
		with patch.object(MerchantFeed, "build", side_effect=AssertionError("served from the cache")):
			cached.get_xml()

		self.assertGreater(built.report["sent"], 0)
		self.assertEqual(cached.report, built.report)

	def test_the_build_of_a_ticked_group_does_not_come_from_the_build_before(self):
		group = self.make_group("Key")
		before = MerchantFeed().get_cache_key()
		frappe.db.set_value("Item Group", group, rules.EXCLUDED, 1)

		self.assertNotEqual(MerchantFeed().get_cache_key(), before)

	def test_an_administrator_reads_it_with_the_address_to_give_google(self):
		self.use_settings(settings(token=TOKEN))

		report = get_feed_report()

		self.assertTrue(report["address"].endswith(f"{FEED_PATH}?token={TOKEN}"))
		self.assertTrue(report["on"])
		self.assertIn("sent", report)

	def test_a_visitor_does_not(self):
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user("Guest")

		self.assertRaises(frappe.PermissionError, get_feed_report)


class TestWhoMayReadTheFeed(FeedRulesCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.db.set_single_value("Commera Settings", "storefront_published", 1)
		self.make_product("HTTP", {"M": (80, None)})

	def status(self, query=""):
		frappe.set_user("Guest")
		set_request(method="GET", path=FEED_PATH, query_string=query)
		frappe.local.form_dict = frappe._dict(token=query.split("=", 1)[1]) if query else frappe._dict()
		return get_response().status_code

	def test_a_new_shop_has_its_feed_off_until_the_merchant_turns_it_on(self):
		self.use_settings(None)

		self.assertEqual(self.status(), 404)
		self.assertFalse(rules.is_open())
		self.assertTrue(rules.sends_second_hand())

	def test_a_feed_switched_off_does_not_exist(self):
		self.use_settings(settings(on=False))

		self.assertEqual(self.status(), 404)
		self.assertEqual(self.status(f"token={TOKEN}"), 404)

	def test_a_feed_on_with_no_token_answers_anyone(self):
		self.use_settings(settings())

		self.assertEqual(self.status(), 200)

	def test_a_feed_with_a_token_answers_only_whoever_gives_it(self):
		self.use_settings(settings(token=TOKEN))

		self.assertEqual(self.status(), 404)
		self.assertEqual(self.status("token=wrong"), 404)
		self.assertEqual(self.status(f"token={TOKEN}"), 200)

	def test_llms_txt_names_the_feed_only_when_anyone_may_read_it(self):
		self.assertIn(FEED_PATH, LlmsTxt().get_index())

		for closed in (settings(on=False), settings(token=TOKEN)):
			with self.subTest(closed):
				self.use_settings(closed)
				self.assertNotIn(FEED_PATH, LlmsTxt().get_index())


class TestTheFeedIdsStayWhatTheyWere(FeedRulesCase):
	"""The ids of the items are Google's key to an item's history: no rule changes them."""

	def test_a_weight_and_a_category_change_no_id(self):
		name, codes = self.make_product("IDS", {"M": (80, None)})
		before = set(self.items_of(name))

		frappe.db.set_value("Item", codes["M"], {"weight_per_unit": 2, "weight_uom": "Kg"})

		self.assertEqual(set(self.items_of(name)), before)
		self.assertEqual(before, {merchant_id(codes["M"])})


class TestTheSettingsLiveInCommera(FeedRulesCase):
	"""The feed's settings are Commera's own: the webshop's tab goes with the webshop, the choices stay."""

	def test_a_shop_that_never_made_them_has_the_feed_off_and_sends_second_hand_units(self):
		self.use_settings(None)

		self.assertEqual(
			rules.get_settings(), {"on": False, "token": "", "second_hand": True, "weight": True}
		)

	def test_the_choices_are_read_from_commera_settings(self):
		self.use_settings(settings(token=TOKEN, second_hand=False))

		self.assertEqual(
			rules.get_settings(), {"on": True, "token": TOKEN, "second_hand": False, "weight": True}
		)
		self.assertTrue(rules.get_address().endswith(f"{FEED_PATH}?token={TOKEN}"))

	def test_the_token_is_a_password_the_field_holds_only_stars(self):
		self.use_settings(settings(token=TOKEN))

		self.assertNotIn(TOKEN, frappe.db.get_single_value(rules.SETTINGS, rules.TOKEN))
		self.assertEqual(frappe.get_doc(rules.SETTINGS).get_password(rules.TOKEN), TOKEN)
		self.assertNotIn(TOKEN, frappe.as_json(frappe.get_doc(rules.SETTINGS).as_dict()))

	def test_a_token_taken_away_leaves_the_feed_without_one(self):
		self.use_settings(settings(token=TOKEN))
		rules.store_token("")

		self.assertEqual(rules.get_settings()["token"], "")
		self.assertTrue(rules.is_open())
