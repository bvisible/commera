# //// Neoffice — added file (no upstream equivalent)

# A used unit is one of a kind: its page tells its state, its defects and its guarantee, leads to the other units and
# to the new one; once sold it leaves every list, and its page stays to say so.

import copy
from unittest.mock import patch

import frappe
from erpnext.stock.utils import get_or_make_bin
from frappe.tests import UnitTestCase

from commera import merchant_feed_shop
from commera.catalog.recommendations import get_recommended_products
from commera.catalog.stock import get_available_stock
from commera.discovery import merchant_feed, sitemap
from commera.loyalty.recommendations import keep_offered
from commera.sdk import catalog
from commera.search.sqlite_product_search import SqliteProductSearch
from commera.shop_themes.sections import get_section_products
from commera.tests.shop_sheet_support import mark, read, say
from commera.tests.test_occasions import PRODUCT, OccasionCase
from commera.tests.test_webshop_storefront_pages import render_section
from commera.themes.commera_standard.pages.products.details import get_breadcrumb_links, get_page_collection
from commera.webshop_catalog.fields import install_fields
from commera.webshop_catalog.product_page import describe_product_page
from commera.webshop_catalog.sold_units import get_gone_pages, get_sold_items, leave_gone_out_of
from commera.webshop_catalog.used_units import add_defect_photos, get_points, write_guarantee

SETTINGS = {"show_used_units": 1, "stock_display": "in_stock"}


class TestGuarantee(UnitTestCase):
	def test_the_days_of_the_item_are_said_as_a_buyer_counts(self):
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		frappe.local.lang = "en"
		for days, text in (
			("365", "Guarantee 12 months"),
			("730", "Guarantee 24 months"),
			("1825", "Guarantee 60 months"),
			("180", "Guarantee 6 months"),
			("30", "Guarantee 1 month"),
			("14", "Guarantee 14 days"),
			("0", ""),
			("", ""),
			(None, ""),
		):
			self.assertEqual(write_guarantee(days), text, days)


class TestPoints(UnitTestCase):
	def test_what_was_checked_comes_first_and_the_former_text_is_read_line_by_line(self):
		rows = [
			frappe._dict(kind="Defect", text="Scratched foot", image="/files/foot.jpg"),
			frappe._dict(kind="Check Done", text="Tested", image=None),
			frappe._dict(kind="Defect", text="  ", image=None),
		]

		points = get_points(frappe._dict(condition_details="Worn box\n\nNo manual"), rows)

		self.assertEqual(
			[point["text"] for point in points], ["Tested", "Scratched foot", "Worn box", "No manual"]
		)
		self.assertEqual([point["checked"] for point in points], [True, False, False, False])

	def test_the_photo_of_a_defect_joins_the_gallery_once_under_the_words_of_the_defect(self):
		points = [
			{"text": "Tested", "image": None},
			{"text": "Scratched foot", "image": "/files/foot.jpg"},
			{"text": "Seen from the front", "image": "/files/front.jpg"},
			{"text": "The same foot", "image": "/files/foot.jpg"},
		]
		product = {"images": ["/files/front.jpg", "/files/back.jpg"], "image_alts": ["Front"]}

		page = add_defect_photos(product, {"UNIT": {"points": points}})

		self.assertEqual(page["images"], ["/files/front.jpg", "/files/back.jpg", "/files/foot.jpg"])
		self.assertEqual(page["image_alts"], ["Front", "", "Scratched foot"])
		self.assertEqual([point["photo"] for point in points], [None, 2, 0, 2])


class UsedUnitCase(OccasionCase):
	"""`self.unit` is a used unit of `self.model`, one piece of it in stock; both have a page."""

	def setUp(self):
		super().setUp()
		self.model = self.size_item_codes[0]
		self.unit = self.second_size
		self.set_price_of(self.model, 149)
		self.set_price_of(self.unit, 89)
		self.make_used(self.unit, "Very Good", warranty_period="365")
		self.put_in_stock(self.unit, 1)
		self.put_in_stock(self.model, 5)

	def set_price_of(self, item_code, rate):
		filters = {"item_code": item_code, "price_list": self.default_price_list}
		frappe.db.set_value("Item Price", filters, "price_list_rate", rate)

	def make_used(self, item_code, grade, warranty_period=None, **state):
		mark(item_code, "Second-hand", **{"condition_grade": grade, "condition_of_item": self.model, **state})
		if warranty_period:
			frappe.db.set_value("Item", item_code, "warranty_period", warranty_period)
		self.refresh()

	def make_another_unit(self, grade, price, **values):
		template = self.make_item_template()
		item_code = self.make_size_item("S", template)
		page = self.make_style_attribute_variant({"S": item_code}, template)
		self.set_price(item_code, price)
		frappe.db.set_value(PRODUCT, page.name, "is_published", 1)
		self.make_used(item_code, grade, **values)
		self.put_in_stock(item_code, 1)
		return item_code, page

	def put_in_stock(self, item_code, quantity, **values):
		get_or_make_bin(item_code, self.warehouse)
		filters = {"item_code": item_code, "warehouse": self.warehouse}
		frappe.db.set_value("Bin", filters, {"actual_qty": quantity, "reserved_qty": 0, **values})
		self.refresh()

	def sell(self, item_code=None):
		"""An order holds the piece: the Bin then counts it as reserved."""
		self.put_in_stock(item_code or self.unit, 1, reserved_qty=1)

	def add_point(self, text, kind="Defect", image=None):
		fields = ("kind", "text", "image")
		points = [
			{field: row.get(field) for field in fields} for row in read(self.unit, "condition_points") or []
		]
		point = {"kind": kind, "text": text, "image": image}
		say(self.unit, condition_points=[*points, point])

	def describe(self, page=None, **settings):
		product = catalog.get_product((page or self.second).route)
		return describe_product_page(product, {**SETTINGS, **settings})

	def describe_unit(self, **settings):
		return self.describe(**settings)["used"][self.unit]

	def render(self, page=None, **settings):
		return render_section(catalog.get_product((page or self.second).route), **{**SETTINGS, **settings})


class TestStateOfAUnit(UsedUnitCase):
	def test_its_grade_its_guarantee_and_that_it_is_the_only_one(self):
		page = self.describe()

		unit, size = page["used"][self.unit], page["sizes"][self.unit]
		self.assertEqual((unit["grade"], unit["guarantee"]), ("Very Good", "Guarantee 12 months"))
		self.assertEqual(list(page["grades"]), ["Like New", "Very Good", "Good", "Fair"])
		self.assertEqual((size["unique"], size["sold"], size["stock"]), (True, False, None))

	def test_a_grade_the_page_does_not_know_is_not_shown(self):
		self.make_used(self.unit, "Mint")

		self.assertEqual(self.describe_unit()["grade"], "")

	def test_several_pieces_of_it_say_their_stock(self):
		self.put_in_stock(self.unit, 4)

		size = self.describe()["sizes"][self.unit]

		self.assertFalse(size["unique"])
		self.assertEqual(size["stock"]["text"], "In stock")

	def test_the_photo_of_a_defect_joins_the_gallery_once(self):
		self.add_point("Tested", kind="Check Done")
		self.add_point("Two scratches", image="/files/scratch.jpg")
		self.add_point("The same side", image="/files/scratch.jpg")

		page = self.describe()

		photos, points = page["photos"], page["used"][self.unit]["points"]
		shown = [index for index, photo in enumerate(photos) if "scratch.jpg" in photo["full"]]
		self.assertEqual(len(shown), 1)
		self.assertEqual([point["photo"] for point in points], [None, shown[0], shown[0]])
		self.assertEqual(photos[shown[0]]["alt"], "Two scratches")

	def test_a_new_product_says_nothing_of_a_state(self):
		page = self.describe(self.variant)

		self.assertEqual((page["used"], page["grades"]), ({}, {}))


class TestTheWayToTheOthers(UsedUnitCase):
	def test_the_other_units_come_best_state_first_then_the_new_one(self):
		good, _page = self.make_another_unit("Good", 69)
		as_new, _page = self.make_another_unit("Like New", 109, condition_details="Original box")

		unit = self.describe_unit()

		self.assertEqual([other["code"] for other in unit["others"]], [as_new, good])
		self.assertEqual((unit["others"][0]["note"], unit["others"][0]["price"]), ("Original box", 109))
		self.assertEqual((unit["new"]["price"], unit["new"]["available"]), (149, True))

	def test_a_unit_nobody_can_buy_is_not_proposed(self):
		install_fields("backorder")
		frappe.db.set_single_value("Commera Settings", "custom_allow_items_not_in_stock", 1)
		sold, _page = self.make_another_unit("Good", 69)
		_hidden, page = self.make_another_unit("Fair", 49)
		self.sell(sold)
		frappe.db.set_value(PRODUCT, page.name, "is_published", 0)
		self.refresh()

		self.assertEqual(self.describe_unit()["others"], [])

	def test_the_new_product_leads_to_its_cheapest_unit(self):
		self.make_another_unit("Good", 69)

		offers = self.describe(self.variant)["used_offers"]

		self.assertEqual({code: offer["price"] for code, offer in offers.items()}, {self.model: 69})
		self.assertEqual(self.describe(self.variant, show_used_units=0)["used_offers"], {})

	def test_a_unit_of_a_whole_model_is_offered_on_each_of_its_sizes(self):
		self.make_used(self.unit, "Good", condition_of_item=self.item_template)
		self.put_in_stock(self.size_item_codes[1], 5)

		offers = self.describe(self.variant)["used_offers"]

		self.assertEqual(sorted(offers), sorted(self.size_item_codes))
		self.assertEqual(self.describe_unit()["new"]["price"], 10)  # the cheapest size of the model

	def test_a_new_product_this_shop_does_not_sell_is_not_announced(self):
		frappe.db.set_value(PRODUCT, self.variant.name, "is_published", 0)
		self.refresh()

		self.assertIsNone(self.describe_unit()["new"])
		with patch("commera.guest_gates.hides_prices", return_value=True):
			self.assertIsNone(self.describe_unit()["new"])


class TestASoldUnitLeavesTheLists(UsedUnitCase):
	def test_it_is_sold_once_an_order_holds_the_last_piece(self):
		self.assertEqual(get_sold_items([self.unit]), set())
		self.sell()

		self.assertEqual(get_sold_items([self.unit, self.model]), {self.unit})
		self.assertEqual(get_gone_pages(), [self.second.name])

	def test_a_new_product_out_of_stock_is_not_sold_for_good(self):
		self.sell(self.model)

		self.assertEqual(get_sold_items([self.model]), set())

	def test_a_unit_never_received_is_not_sold(self):
		self.put_in_stock(self.unit, 0)

		self.assertEqual(get_sold_items([self.unit]), set())

	def test_a_unit_delivered_is_sold(self):
		self.put_in_stock(self.unit, 0)
		entry = frappe.new_doc("Stock Ledger Entry")
		entry.update(
			{"item_code": self.unit, "warehouse": self.warehouse, "actual_qty": -1, "is_cancelled": 0}
		)
		entry.db_insert()

		self.assertEqual(get_sold_items([self.unit]), {self.unit})

	def test_a_unit_that_waits_in_another_warehouse_is_not_sold(self):
		self.sell()
		other = frappe.db.get_value("Warehouse", {"is_group": 0, "name": ("!=", self.warehouse)}, "name")
		get_or_make_bin(self.unit, other)
		frappe.db.set_value("Bin", {"item_code": self.unit, "warehouse": other}, "actual_qty", 1)

		self.assertEqual(get_sold_items([self.unit]), set())

	def test_no_list_shows_it_any_more(self):
		unit, model = self.second.name, self.variant.name
		self.assertIn(unit, self.get_listed(condition="used"))
		self.sell()

		self.assertNotIn(unit, self.get_listed(condition="used"))
		self.assertNotIn(unit, self.get_listed(query=self.second.display_name))
		self.assertIn(model, self.get_listed(query=self.variant.display_name))
		self.assertNotIn(unit, {card["name"] for card in get_recommended_products(self.variant, limit=50)})
		self.assertEqual(keep_offered([unit], [], 8), [])
		picked = frappe._dict(source="hand_picked", products=[unit])
		self.assertEqual(get_section_products(picked, 8), [])

	def test_the_full_text_search_does_not_find_it_any_more(self):
		scoped = copy.deepcopy(SqliteProductSearch.INDEXABLE_DOCTYPES)
		scoped[PRODUCT]["filters"] = {"name": ("in", [self.second.name, self.variant.name])}
		scoped["Commera Collection"]["filters"] = {"name": ("in", ["-"])}
		own = {"INDEX_NAME": "test_sold_units.db", "INDEXABLE_DOCTYPES": scoped}
		with patch.multiple(SqliteProductSearch, **own):
			SqliteProductSearch().drop_index()
			self.addCleanup(self.drop_own_index, own)
			SqliteProductSearch().build_index()
			search = {"search": self.second.display_name}
			self.assertIn(self.second.name, SqliteProductSearch().search_products(search))
			self.sell()

			self.assertNotIn(self.second.name, SqliteProductSearch().search_products(search))

	def drop_own_index(self, own):
		with patch.multiple(SqliteProductSearch, **own):
			SqliteProductSearch().drop_index()

	def test_neither_the_sitemap_nor_the_feed_announces_it(self):
		self.sell()

		config = sitemap.SEGMENT_CONFIG["products"]
		listed = frappe.get_all(PRODUCT, filters=sitemap.get_segment_filters(config), pluck="name", limit=0)
		batches = map(merchant_feed_shop.still_sold, merchant_feed.iterate_product_batches())
		fed = {product.name for batch in batches for product in batch}

		self.assertNotIn(self.second.name, listed)
		self.assertNotIn(self.second.name, fed)
		self.assertIn(self.variant.name, listed)
		self.assertIn(self.variant.name, fed)

	def test_what_a_shop_does_not_sell_stays_left_out(self):
		self.sell()

		filters = leave_gone_out_of({"is_published": 1, "name": ["not in", ["elsewhere"]]})

		self.assertEqual(filters["name"], ["not in", sorted(["elsewhere", self.second.name])])

	def test_its_page_stays_and_leads_to_the_new_one(self):
		self.sell()

		size, unit = self.describe()["sizes"][self.unit], self.describe_unit()

		self.assertEqual((size["stock"]["text"], size["sold"]), ("Sold", True))
		self.assertEqual(unit["new"]["price"], 149)

	def test_nobody_is_promised_an_email_for_its_return(self):
		self.sell()
		self.put_in_stock(self.model, 0)

		with patch("commera.webshop_catalog.restock.is_offered", return_value=True):
			new, used = self.describe(self.variant, show_notify=1), self.describe(show_notify=1)

		self.assertTrue(new["sizes"][self.model]["notify"])
		self.assertFalse(used["sizes"][self.unit].get("notify"))

	def test_it_cannot_be_ordered_again_where_the_shop_sells_beyond_its_stock(self):
		install_fields("backorder")
		self.sell()
		frappe.db.set_single_value("Commera Settings", "custom_allow_items_not_in_stock", 1)

		self.assertFalse(get_available_stock(self.unit, self.warehouse)["in_stock"])
		self.assertTrue(get_available_stock(self.size_item_codes[1], self.warehouse)["in_stock"])


class TestUsedUnitHtml(UsedUnitCase):
	def test_the_page_of_a_unit(self):
		self.add_point("Two scratches", image="/files/scratch.jpg")
		self.make_another_unit("Good", 69)

		html = self.render(show_quantity=1, show_reference=1)

		for text in (
			"one of a kind",
			"Condition of this unit",
			"Guarantee 12 months",
			"Two scratches",
			"photo 1",
		):
			self.assertIn(text, html)
		self.assertIn("Other units", html)
		self.assertIn("The same one, new", html)
		self.assertRegex(html, r'aria-current="true"[^>]*>Very Good<')
		self.assertNotIn("In stock:", html)

	def test_a_sold_unit_has_no_cart_button_before_the_script_runs(self):
		self.sell()

		html = self.render()

		self.assertIn(">Sold</span>", html)
		self.assertIn("See the same one, new, at", html)
		self.assertRegex(html, r'x-ref="add_button" x-show="!closed" style="display: none"')

	def test_nothing_is_promised_for_a_unit_that_is_gone(self):
		trust = {"delivery_delay": "2 to 4 working days", "return_days": 30}

		def render():
			return render_section({**catalog.get_product(self.second.route), "trust": trust}, **SETTINGS)

		self.assertIn("Delivery in 2 to 4 working days", render())
		self.sell()
		html = render()

		self.assertIn(">Sold</span>", html)
		self.assertNotIn("Delivery in", html)
		self.assertNotIn("Returns within", html)

	def test_the_new_product_says_from_which_price_it_exists_second_hand(self):
		html = self.render(self.variant)

		self.assertIn("Also second-hand from", html)
		self.assertIn("89.00", html)

	def test_a_price_a_shop_hides_is_not_read_on_the_other_units(self):
		self.make_another_unit("Good", 69)

		with patch("commera.guest_gates.hides_prices", return_value=True):
			html = self.render()

		self.assertIn("Other units", html)
		for price in ("69.00", "89.00", "149.00"):
			self.assertNotIn(price, html)

	def test_what_the_merchant_writes_is_never_read_as_html(self):
		self.add_point("<i>Scratch</i>")
		self.make_another_unit("Good", 69, condition_details="<i>Worn</i>")

		html = self.render()

		self.assertIn("&lt;i&gt;Scratch&lt;/i&gt;", html)
		self.assertNotIn("<i>", html)

	def test_the_way_back_is_the_second_hand_page(self):
		used, new = catalog.get_product(self.second.route), catalog.get_product(self.variant.route)

		links = get_breadcrumb_links(used, get_page_collection(used))

		self.assertEqual(links[1]["label"], "Second-hand products")
		self.assertTrue(links[1]["url"].endswith("/occasions"))
		self.assertEqual(get_page_collection(new), new["collection"])
