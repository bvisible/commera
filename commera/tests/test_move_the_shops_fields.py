# //// Neoffice — added file (no upstream equivalent)
"""A site that had the shop's fields on its Items: what they say goes to the Website Item, and they leave the Item."""

import json
import os
from unittest.mock import patch

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields, delete_custom_fields

from commera.catalog.collection_products import add_category_collection
from commera.patches import move_the_shops_fields_to_the_website_item as moving
from commera.patches import show_the_price_of_items_priced_since
from commera.tests.shop_sheet_support import read, say, use_sheets
from commera.tests.webshop_catalog_support import IsolatedOnboarding
from commera.webshop_catalog import shop_sheet
from commera.webshop_catalog.fields import MODULE, install_fields


def made_by(module, *fields):
	return [
		{"fieldname": name, "fieldtype": fieldtype, "options": options, "label": name, "module": module}
		for name, fieldtype, options in fields
	]


OLD_FIELDS = [
	*made_by(
		MODULE,
		("custom_short_description", "Small Text", None),
		("custom_long_description", "Text Editor", None),
		("custom_price_on_request", "Check", None),
		("custom_on_backorder", "Check", None),
		("custom_exclude_from_google_shopping", "Check", None),
		("custom_google_product_category", "Data", None),
		("custom_condition_points", "Table", "Commera Condition Point"),
	),
	*made_by(
		None,
		("custom_is_sample_product", "Check", None),
		("custom_collections", "Table", "Product Collection"),
	),
]


class TestTheFieldsLeaveTheItem(IsolatedOnboarding):
	"""The new fields are there already, so the patch changes no schema and every test is undone, fields included."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		use_sheets(cls)
		install_fields("samples")
		meta = frappe.get_meta("Item")
		missing = [field for field in OLD_FIELDS if not meta.has_field(field["fieldname"])]
		cls.addClassCleanup(cls.take_away, missing)
		create_custom_fields({"Item": missing})
		frappe.db.commit()

	@staticmethod
	def take_away(made):
		frappe.db.rollback()
		delete_custom_fields({"Item": made})
		frappe.db.commit()

	def setUp(self):
		self.addCleanup(frappe.clear_cache, doctype="Item")
		super().setUp()
		self.first, self.second = self.size_item_codes
		self.copies = []
		keep = moving.keep_a_copy
		self.enterContext(
			patch.object(
				moving, "keep_a_copy", lambda *held: self.copies.append(keep(*held)) or self.copies[-1]
			)
		)
		self.enterContext(patch.object(moving, "install_fields"))
		self.addCleanup(lambda: [os.remove(path) for path in self.copies])

	def set_item(self, item_code, **values):
		frappe.db.set_value("Item", item_code, {f"custom_{name}": value for name, value in values.items()})

	def add_row(self, doctype, item_code, field, **values):
		row = frappe.new_doc(doctype, parent=item_code, parenttype="Item", parentfield=field, idx=1, **values)
		row.db_insert()

	def test_what_the_item_said_is_said_by_its_website_item(self):
		self.set_item(
			self.item_template,
			short_description="Solid oak",
			long_description="<p>Made to last</p>",
			google_product_category="436",
			is_sample_product=1,
		)
		self.set_item(self.first, price_on_request=1, exclude_from_google_shopping=1)
		self.add_row(
			"Commera Condition Point", self.second, "custom_condition_points", kind="Defect", text="Scratched"
		)

		moving.execute()

		texts = read(
			self.item_template, "short_description", "web_long_description", "google_product_category"
		)
		self.assertEqual(texts, ("Solid oak", "<p>Made to last</p>", "436"))
		sizes = [self.first, self.second]
		self.assertEqual(shop_sheet.get_ticked(sizes, "price_on_request"), {self.first})
		self.assertEqual(shop_sheet.get_ticked(sizes, "exclude_from_google_shopping"), {self.first})
		self.assertEqual([row.text for row in read(self.second, "condition_points")], ["Scratched"])
		product = {"item_template": self.item_template}
		self.assertEqual(
			frappe.db.get_value("Style Attribute Configurator", product, "custom_is_sample_product"), 1
		)

	def test_the_text_the_page_shows_wins_and_the_items_own_description_is_never_copied(self):
		frappe.db.set_value("Item", self.item_template, "description", "<p>For the invoice</p>")
		shop_sheet.write_product(self.item_template, {"web_long_description": "<p>Older</p>"})
		self.set_item(self.item_template, long_description="<p>Shown today</p>")
		other = self.make_plain_item()
		self.set_item(other, short_description="Short alone")

		moving.execute()

		self.assertEqual(read(self.item_template, "web_long_description"), "<p>Shown today</p>")
		self.assertFalse(read(other, "web_long_description"))
		self.assertEqual(
			frappe.db.get_value("Item", self.item_template, "description"), "<p>For the invoice</p>"
		)

	def test_a_size_that_was_not_on_request_does_not_become_so_by_its_product(self):
		self.set_item(self.item_template, price_on_request=1)
		self.set_item(self.first, price_on_request=1)

		moving.execute()

		sizes = [self.first, self.second]
		self.assertEqual(shop_sheet.get_ticked(sizes, "price_on_request"), {self.first})

	def test_the_items_priced_before_the_rule_go_on_showing_their_price(self):
		self.set_price(self.first, 25)
		self.set_item(self.first, price_on_request=1)
		self.set_item(self.second, price_on_request=1)

		show_the_price_of_items_priced_since.execute()
		moving.execute()

		self.assertEqual(shop_sheet.get_ticked([self.first, self.second], "price_on_request"), {self.second})

	def test_a_size_with_a_choice_of_its_own_does_not_give_its_products_to_the_others(self):
		self.set_item(self.item_template, price_on_request=1)
		self.set_item(self.first, on_backorder=1)
		frappe.db.delete("Website Item", {"item_code": ("in", self.size_item_codes)})

		moving.execute()

		sizes = [self.first, self.second]
		self.assertEqual(shop_sheet.get_ticked(sizes, "price_on_request"), set())
		self.assertEqual(shop_sheet.get_ticked(sizes, "on_backorder"), {self.first})

	def test_the_videos_the_tabs_the_offers_and_the_facts_follow(self):
		clip, tab = "https://www.youtube.com/watch?v=aqz-KE-bpKQ", "<p>A dry cloth.</p>"
		blocks = [
			{"block_type": "Video", "title": "The film", "url": clip},
			{"block_type": "Video", "title": "Ours", "file": "/files/film.mp4", "poster": "/files/film.jpg"},
			{"block_type": "Tab", "title": "Care", "content": tab},
			{"block_type": "Offer", "title": "Two for one", "subtitle": "January", "content": "<p>Both.</p>"},
		]
		facts = [{"label": "Wood", "description": "Oak"}, {"label": "Weight", "description": "2 kg"}]
		rows = {
			"custom_product_blocks": {self.item_template: list(map(frappe._dict, blocks))},
			"website_specifications": {self.item_template: list(map(frappe._dict, facts))},
		}

		moving.move_tables(rows)

		videos, tabs, offers, held = read(
			self.item_template, "videos", "tabs", "offers", "website_specifications"
		)
		self.assertEqual(
			[(row.source, row.title, row.url or row.file, row.poster) for row in videos],
			[
				("YouTube", "The film", clip, None),
				("Hosted file", "Ours", "/files/film.mp4", "/files/film.jpg"),
			],
		)
		self.assertEqual([(row.label, row.content) for row in tabs], [("Care", tab)])
		self.assertEqual(
			[(row.offer_title, row.offer_subtitle) for row in offers], [("Two for one", "January")]
		)
		self.assertEqual(
			[(row.label, row.description) for row in held], [("Wood", "Oak"), ("Weight", "2 kg")]
		)
		with patch.object(shop_sheet, "write_product") as write:
			moving.move_tables(rows)
		write.assert_not_called()

	def test_a_film_without_an_address_says_nothing_and_the_sheet_keeps_its_own(self):
		clip = "https://www.youtube.com/watch?v=aqz-KE-bpKQ"
		films = [
			{"source": "YouTube", "title": "The film", "url": clip},
			{"source": "Hosted file", "title": "Ours", "file": "/files/film.mp4"},
		]
		say(self.item_template, videos=films)
		blocks = [
			{"block_type": "Video", "title": "The film", "url": clip},
			{"block_type": "Video", "title": "Ours", "poster": "/files/film.jpg"},
		]

		moving.move_tables({"custom_product_blocks": {self.item_template: list(map(frappe._dict, blocks))}})

		held = read(self.item_template, "videos")
		self.assertEqual([row.url or row.file for row in held], [clip, "/files/film.mp4"])

	def test_the_collections_of_the_item_hold_its_product(self):
		group = self.make_item_group_of("By hand")
		self.add_row("Product Collection", self.item_template, "custom_collections", item_group=group)

		moving.execute()

		product = frappe.db.get_value("Style Attribute Configurator", {"item_template": self.item_template})
		held = {"parent": add_category_collection(group), "product": product}
		self.assertTrue(frappe.db.exists("Collection Product", held))
		self.assertFalse(frappe.db.exists("Product Collection", {"parenttype": "Item"}))

	def make_item_group_of(self, label):
		group = frappe.new_doc("Item Group")
		group.item_group_name = f"{label} {self.suffix}"
		group.parent_item_group = self.get_root_group()
		return group.insert().name

	def test_the_fields_are_gone_a_copy_is_kept_and_a_second_run_does_nothing(self):
		self.set_item(self.item_template, short_description="Solid oak")

		moving.execute()

		names = [field["fieldname"] for field in OLD_FIELDS]
		left = {"dt": "Item", "fieldname": ("in", names)}
		self.assertFalse(frappe.db.exists("Custom Field", left))
		with open(self.copies[0]) as file:
			kept = json.load(file)
		self.assertEqual(kept["items"][self.item_template]["custom_short_description"], "Solid oak")

		moving.execute()
		self.assertEqual(len(self.copies), 1)
