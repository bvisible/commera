# //// Neoffice — added file (no upstream equivalent): what a seller sets on the product's page beyond upstream's fields
# //// is written where the shop reads it, and the Website Item the product follows never puts the former words back.

from unittest.mock import patch

import frappe

from commera.api.admin.catalog import get_product, set_product_published, update_product
from commera.api.admin.product_sheet import (
	get_brand_choices,
	get_product_specifications,
	save_product_sheet,
	search_sheet_products,
)
from commera.catalog.recommendations import get_recommended_products
from commera.sdk import catalog
from commera.sdk.cart import validate_items_for_sale
from commera.tests.test_admin_product_like_erp import ProductLikeErpTestCase
from commera.webshop_catalog.fields import install_fields
from commera.webshop_catalog.follow import sync_product

COLOURS = [{"attribute": "Color", "values": ["Black", "White"]}]


class ProductSheetCase(ProductLikeErpTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		install_fields()
		frappe.db.commit()

	def sheet(self, item_code):
		return get_product(item_code)["sheet"]

	def follow(self, item_code):
		"""What the background job does after any change of a Website Item."""
		frappe.set_user("Administrator")
		sync_product(item_code)
		self.as_merchant()

	def write_on_website_item(self, item_code, tables=None, **values):
		"""As someone who wrote on the Website Item in the ERP, before the product's page could say it."""
		frappe.set_user("Administrator")
		website_item = frappe.get_doc("Website Item", {"item_code": item_code})
		website_item.update(values)
		for field, rows in (tables or {}).items():
			website_item.set(field, rows)
		with patch("commera.webshop_catalog.follow.frappe.enqueue"):
			website_item.save()
		self.as_merchant()

	def online(self, **kwargs):
		item_code = self.add(**{"price": 20, **kwargs})
		set_product_published(item_code, 1)
		return item_code

	def page_of(self, item_code):
		return next(iter(self.pages_of(item_code).values()))

	def shown(self, item_code):
		return catalog.get_product(
			frappe.db.get_value("Style Attribute Variant", self.page_of(item_code), "route")
		)


class TestTheTextsOfTheProduct(ProductSheetCase):
	def test_what_is_saved_reads_back_and_shows_in_the_shop(self):
		item_code = self.online()

		save_product_sheet(
			item_code,
			{
				"short_description": "  Solid oak, made by hand ",
				"specifications": [{"label": "Wood", "value": "Oak"}, {"label": "Height", "value": "90 cm"}],
				"tabs": [{"title": "Care", "content": "<p>A dry cloth.</p>"}],
				"offers": [{"title": "Delivered built", "subtitle": "In December", "content": ""}],
			},
		)

		sheet = self.sheet(item_code)
		self.assertEqual(sheet["short_description"], "Solid oak, made by hand")
		self.assertEqual([row["label"] for row in sheet["specifications"]], ["Wood", "Height"])
		self.assertEqual([row["title"] for row in sheet["tabs"]], ["Care"])
		self.assertEqual(sheet["offers"][0]["subtitle"], "In December")
		content = self.shown(item_code)["content"]
		self.assertEqual(content["short_description"], "Solid oak, made by hand")
		self.assertEqual([row["value"] for row in content["specifications"]], ["Oak", "90 cm"])
		self.assertEqual(content["tabs"][0]["title"], "Care")
		self.assertEqual(content["offers"][0]["title"], "Delivered built")

	def test_a_typed_value_is_plain_text_and_an_untouched_one_keeps_its_layout(self):
		item_code = self.online()
		frappe.set_user("Administrator")
		item = frappe.get_doc("Item", item_code)
		item.append(
			"website_specifications", {"label": "Kit", "description": "<ul><li>Lid</li><li>Bag</li></ul>"}
		)
		item.save()
		self.as_merchant()
		self.assertEqual(self.sheet(item_code)["specifications"], [{"label": "Kit", "value": "Lid Bag"}])

		rows = [{"label": "Size", "value": "< 90 cm & more"}, {"label": "Kit", "value": "Lid Bag"}]
		save_product_sheet(item_code, {"specifications": rows})

		stored = frappe.get_doc("Item", item_code).website_specifications
		self.assertIn("&lt; 90 cm &amp; more", stored[0].description)
		self.assertIn("<li>Lid</li>", stored[1].description)
		self.assertEqual(self.sheet(item_code)["specifications"], rows)

	def test_an_empty_row_is_left_out_and_a_value_without_a_name_is_refused(self):
		item_code = self.add(price=5)

		save_product_sheet(
			item_code, {"specifications": [{"label": "", "value": " "}, {"label": "Wood", "value": "Oak"}]}
		)
		self.assertEqual(len(self.sheet(item_code)["specifications"]), 1)

		with self.assertRaises(frappe.ValidationError):
			save_product_sheet(item_code, {"specifications": [{"label": "", "value": "Oak"}]})
		with self.assertRaises(frappe.ValidationError):
			save_product_sheet(item_code, {"tabs": [{"title": "", "content": "<p>Text</p>"}]})

	def test_the_other_blocks_stay_when_one_kind_is_saved(self):
		item_code = self.online()
		frappe.set_user("Administrator")
		item = frappe.get_doc("Item", item_code)
		item.append(
			"custom_product_blocks", {"block_type": "Video", "url": "https://youtu.be/abc", "title": "Film"}
		)
		item.save()
		self.as_merchant()
		save_product_sheet(item_code, {"offers": [{"title": "Notice"}]})

		save_product_sheet(item_code, {"tabs": [{"title": "Care", "content": "Dry"}]})
		self.follow(item_code)

		blocks = frappe.get_doc("Item", item_code).custom_product_blocks
		self.assertEqual([row.block_type for row in blocks], ["Video", "Tab", "Offer"])
		self.assertEqual(blocks[0].url, "https://youtu.be/abc")

	def test_only_who_may_write_the_item_saves_it(self):
		item_code = self.add(price=5)
		frappe.set_user("Guest")

		with self.assertRaises(frappe.PermissionError):
			save_product_sheet(item_code, {"short_description": "Mine"})
		with self.assertRaises(frappe.PermissionError):
			search_sheet_products("")

	def test_an_unknown_field_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			save_product_sheet(self.add(price=5), {"valuation_rate": 1})


class TestTheWebsiteItemFollows(ProductSheetCase):
	def test_the_seller_s_words_replace_those_of_the_website_item(self):
		item_code = self.online()
		self.write_on_website_item(
			item_code,
			short_description="Old line",
			web_long_description="<p>Old text</p>",
			tables={
				"tabs": [{"label": "Old tab", "content": "Old"}],
				"offers": [{"offer_title": "Old offer"}],
				"website_specifications": [{"label": "Old", "description": "Old"}],
			},
		)
		self.follow(item_code)
		self.assertEqual(self.sheet(item_code)["short_description"], "Old line")
		self.assertIn("Old text", get_product(item_code)["description"])

		update_product(item_code, description="<p>New text</p>")
		save_product_sheet(
			item_code,
			{
				"short_description": "New line",
				"specifications": [{"label": "New", "value": "New"}],
				"tabs": [{"title": "New tab", "content": "New"}],
				"offers": [],
			},
		)
		self.follow(item_code)

		sheet = self.sheet(item_code)
		self.assertEqual(sheet["short_description"], "New line")
		self.assertEqual(sheet["specifications"], [{"label": "New", "value": "New"}])
		self.assertEqual([row["title"] for row in sheet["tabs"]], ["New tab"])
		self.assertEqual(sheet["offers"], [])
		self.assertIn("New text", get_product(item_code)["description"])
		self.assertIn("New text", self.shown(item_code)["description_html"])

	def test_a_new_title_replaces_the_one_of_the_website_item(self):
		item_code = self.online()
		self.write_on_website_item(item_code, web_item_name="Walnut Table")
		self.follow(item_code)
		self.assertEqual(self.shown(item_code)["title"], "Walnut Table")

		update_product(item_code, title="Oak Table")
		self.assertEqual(self.shown(item_code)["title"], "Oak Table")
		self.follow(item_code)
		self.assertEqual(self.shown(item_code)["title"], "Oak Table")

	def test_what_is_emptied_does_not_come_back_from_a_variant(self):
		item_code = self.online(options=COLOURS)
		variant = self.variants_of(item_code)[0]
		tables = {"tabs": [{"label": "Care", "content": "Dry"}]}
		self.write_on_website_item(variant, short_description="From a variant", tables=tables)
		self.follow(item_code)
		self.assertEqual(self.sheet(item_code)["short_description"], "From a variant")

		save_product_sheet(item_code, {"short_description": "", "tabs": []})
		self.follow(item_code)

		sheet = self.sheet(item_code)
		self.assertEqual((sheet["short_description"], sheet["tabs"]), ("", []))

	def test_the_description_goes_back_where_it_is_read_from(self):
		item_code = self.online(description="<p>The item's own</p>")

		update_product(item_code, description="<p>Corrected</p>")

		self.assertIn("Corrected", frappe.db.get_value("Item", item_code, "description"))
		self.assertFalse(frappe.db.get_value("Item", item_code, "custom_long_description"))

	def test_the_documents_of_the_erp_keep_their_description_under_a_long_text(self):
		item_code = self.online(description="<p>For the invoice</p>")
		self.write_on_website_item(item_code, web_long_description="<p>For the shop</p>")
		self.follow(item_code)

		update_product(item_code, description="<p>Better for the shop</p>")

		self.assertIn("For the invoice", frappe.db.get_value("Item", item_code, "description"))
		self.assertIn("Better for the shop", get_product(item_code)["description"])


class TestHowTheProductSells(ProductSheetCase):
	def test_on_request_hides_the_price_and_the_cart_and_gives_them_back(self):
		item_code = self.online()
		self.assertEqual(self.shown(item_code)["price"], 20)

		save_product_sheet(item_code, {"price_on_request": True})

		product = self.shown(item_code)
		self.assertTrue(product["price_on_request"])
		self.assertIsNone(product["price"])
		self.assertFalse(product["available"])
		with self.assertRaises(frappe.ValidationError):
			validate_items_for_sale([{"item_code": item_code, "qty": 1}])
		# The seller goes on reading the amount kept for the day it shows again.
		[variant] = get_product(item_code)["variants"]
		self.assertEqual(variant["sizes"][0]["default_rate"], 20)

		save_product_sheet(item_code, {"price_on_request": False})
		self.assertEqual(self.shown(item_code)["price"], 20)

	def test_a_choice_holds_for_every_size_and_for_one_added_later(self):
		item_code = self.online(options=COLOURS)

		save_product_sheet(item_code, {"backorder": True, "lead_time_days": 10, "condition": "Refurbished"})

		fields = ["custom_on_backorder", "lead_time_days", "item_condition"]
		for code in [item_code, *self.variants_of(item_code)]:
			self.assertEqual(frappe.db.get_value("Item", code, fields), (1, 10, "Refurbished"))
		sheet = self.sheet(item_code)
		self.assertEqual(
			(sheet["backorder"], sheet["lead_time_days"], sheet["condition"]), (True, 10, "Refurbished")
		)
		self.assertEqual(sheet["varies"], [])
		# The page says the delay typed: another one is never kept in its place.
		for refused in (-5, 366):
			with self.assertRaises(frappe.ValidationError):
				save_product_sheet(item_code, {"lead_time_days": refused})
		self.assertEqual(self.sheet(item_code)["lead_time_days"], 10)

	def test_sizes_that_differ_show_no_choice_as_made(self):
		item_code = self.online(options=COLOURS)
		first, _second = self.variants_of(item_code)
		frappe.db.set_value("Item", first, "custom_on_backorder", 1)

		sheet = self.sheet(item_code)

		self.assertIsNone(sheet["backorder"])
		self.assertEqual(sheet["varies"], ["backorder"])

	def test_stopping_the_sale_is_not_undone_by_the_website_item(self):
		item_code = self.online()
		self.write_on_website_item(item_code, on_backorder=1)
		self.follow(item_code)
		self.assertTrue(self.sheet(item_code)["backorder"])

		save_product_sheet(item_code, {"backorder": False})
		self.follow(item_code)

		self.assertFalse(self.sheet(item_code)["backorder"])

	def test_a_service_has_no_choice_for_an_empty_shelf(self):
		self.assertTrue(self.sheet(self.add(price=5, is_stock_item=1))["keeps_stock"])
		self.assertFalse(self.sheet(self.add(price=5, is_stock_item=0))["keeps_stock"])

	def test_a_condition_that_does_not_exist_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			save_product_sheet(self.add(price=5), {"condition": "Broken"})


class TestWhatTheProductRecommends(ProductSheetCase):
	def pages(self, item_code):
		page = frappe.get_doc("Style Attribute Variant", self.page_of(item_code))
		return [card["name"] for card in get_recommended_products(page)]

	def test_the_picks_come_first_in_their_order(self):
		shown, first, second = self.online(), self.online(), self.online()

		save_product_sheet(shown, {"recommended": [second, first]})

		self.assertEqual([row["product"] for row in self.sheet(shown)["recommended"]], [second, first])
		self.assertEqual(self.sheet(shown)["recommended"][0]["price"], 20)
		self.assertEqual(self.pages(shown)[:2], [self.page_of(second), self.page_of(first)])

	def test_the_picks_alone_when_nothing_completes_them(self):
		shown, picked, _neighbour = self.online(), self.online(), self.online()
		save_product_sheet(shown, {"recommended": [picked]})
		self.assertGreater(len(self.pages(shown)), 1)

		save_product_sheet(shown, {"only_picked": True})
		self.assertEqual(self.pages(shown), [self.page_of(picked)])

		save_product_sheet(shown, {"recommended": []})
		self.assertEqual(self.pages(shown), [])

	def test_a_pick_taken_off_does_not_come_back_from_the_website_item(self):
		shown, kept, dropped = self.online(), self.online(), self.online()
		rows = [{"website_item": self.website_item(code).name} for code in (kept, dropped)]
		self.write_on_website_item(shown, tables={"recommended_items": rows})
		self.follow(shown)
		self.assertEqual([row["product"] for row in self.sheet(shown)["recommended"]], [kept, dropped])

		save_product_sheet(shown, {"recommended": [kept]})
		self.follow(shown)

		self.assertEqual([row["product"] for row in self.sheet(shown)["recommended"]], [kept])

	def test_a_product_does_not_recommend_itself(self):
		item_code = self.online()

		with self.assertRaises(frappe.ValidationError):
			save_product_sheet(item_code, {"recommended": [item_code]})

	def test_ahead_in_the_lists_holds_for_every_page_and_after_the_follow(self):
		item_code = self.online(options=COLOURS)
		self.assertFalse(self.sheet(item_code)["featured"])

		save_product_sheet(item_code, {"featured": True})
		self.follow(item_code)

		ranks = [
			frappe.db.get_value("Style Attribute Variant", page, "custom_ranking")
			for page in self.pages_of(item_code).values()
		]
		self.assertEqual(ranks, [1, 1])
		save_product_sheet(item_code, {"featured": False})
		self.follow(item_code)
		self.assertFalse(self.sheet(item_code)["featured"])


class TestThePickers(ProductSheetCase):
	def test_a_product_is_found_by_its_name_and_never_offered_to_itself(self):
		name = f"Walnut {frappe.generate_hash(length=6)}"
		item_code = self.online(title=name)

		self.assertEqual([row["product"] for row in search_sheet_products(name)], [item_code])
		self.assertEqual(search_sheet_products(name, left_out=item_code), [])
		self.assertEqual(search_sheet_products(name, with_specifications=1), [])

	def test_the_specifications_of_another_product_can_be_copied(self):
		name = f"Walnut {frappe.generate_hash(length=6)}"
		item_code = self.online(title=name)
		save_product_sheet(item_code, {"specifications": [{"label": "Wood", "value": "Walnut"}]})

		self.assertEqual(
			[row["product"] for row in search_sheet_products(name, with_specifications=1)], [item_code]
		)
		self.assertEqual(get_product_specifications(item_code), [{"label": "Wood", "value": "Walnut"}])

	def test_the_brand_is_one_of_the_erp_s(self):
		frappe.set_user("Administrator")
		brand = (
			frappe.get_doc({"doctype": "Brand", "brand": f"Brand {frappe.generate_hash(length=6)}"})
			.insert()
			.name
		)
		self.as_merchant()
		item_code = self.online()

		self.assertIn({"label": brand, "value": brand}, get_brand_choices(brand))
		save_product_sheet(item_code, {"brand": brand})

		self.assertEqual(self.sheet(item_code)["brand"], brand)
		self.assertEqual(frappe.db.get_value("Website Item", {"item_code": item_code}, "brand"), brand)
		with self.assertRaises(frappe.DoesNotExistError):
			save_product_sheet(item_code, {"brand": "No such brand"})
