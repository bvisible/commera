# //// Neoffice — added file (no upstream equivalent)

# What a merchant saves in Commera is compared with the Item before and after, field by field: only those of
# item_fields.WRITTEN may move. A new field of the product's page fails here until its gesture is played below.

import inspect
import sys
import types
from unittest.mock import patch

import frappe
from frappe.utils import cstr, strip_html

from commera.api.admin.catalog import (
	add_product_images,
	create_product,
	get_product,
	save_all_variant_values,
	save_product_options,
	set_product_published,
	set_restock_level,
	update_product,
)
from commera.api.admin.product_sheet import save_product_sheet
from commera.catalog import bulk_products
from commera.catalog.product_sheet import SIZE_KEYS, WRITERS
from commera.tests.shop_sheet_support import read, use_condition_fields, use_sheets
from commera.tests.stand_ins import stand_in
from commera.tests.test_admin_product_like_erp import ProductLikeErpTestCase
from commera.tests.test_admin_product_media import DOT
from commera.webshop_catalog import shop_sheet
from commera.webshop_catalog.condition import is_kept_on_the_item_too
from commera.webshop_catalog.item_fields import WRITTEN

# `published_in_website` is written by the webshop as long as it is installed, never by us.
PASSING = (
	"published_in_website",
	"modified",
	"modified_by",
	"creation",
	"owner",
	"name",
	"idx",
	"_comments",
	"_user_tags",
	"parent",
)
PARCEL = {"weight_per_unit", "weight_uom", "length", "width", "height", "dimensions_uom"}
# What each gesture may write on the Item; one that is not here writes nothing.
MOVES = {
	"update title": {"item_name"},
	"update category": {"item_group"},
	"update tax_template": {"taxes"},
	"update gst_hsn_code": {"gst_hsn_code"},
	"sheet brand": {"brand"},
	"sheet barcodes": {"barcodes"},
	"sheet lead_time_days": {"lead_time_days"},
	"restock": {"safety_stock"},
	"parcel": PARCEL,
	"archive": {"disabled"},
	"bulk category": {"item_group"},
	"bulk brand": {"brand"},
}
# ERPNext writes the product's values on its variants when one of these changes: « Item Variant Settings » says which.
COPIED_TO_VARIANTS = (
	"safety_stock",
	"weight_per_unit",
	"weight_uom",
	"lead_time_days",
	"brand",
	"item_group",
	"disabled",
)
ERP_COPIES = ("update category", "update tax_template", "update gst_hsn_code", "sheet brand", "archive")
ERP_COPIES += ("bulk category", "bulk brand")
PIXEL = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
HOSTILE = '<p onclick="go()">Oiled <strong>oak</strong>.</p><script>go()</script>'


def as_said(values: dict, former_name: str = "") -> dict:
	"""The Item as the ERP reads it, its rows included, without what every save moves. `former_name`: before a gesture."""
	said = {
		field: [as_said(row) for row in value] if isinstance(value, list) else value
		for field, value in values.items()
		if field not in PASSING
	}
	if "description" in said:
		# A save of the ERP sets the text out its own way (clean_description_html): its words are compared. One that only
		# repeats the name says nothing: ERPNext 15 writes it, and a renamed article keeps the former one without the till.
		words = strip_html(cstr(said["description"])).strip()
		said["description"] = "" if words in (said.get("item_name"), former_name) else words
	return said


class ItemOfTheErpCase(ProductLikeErpTestCase):
	needs_webshop = False

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		use_sheets(cls)
		use_condition_fields(cls)

	def setUp(self):
		super().setUp()
		self.options = [{"attribute": "Color", "values": ["Black", "White"]}]
		frappe.set_user("Administrator")
		settings = frappe.get_doc("Item Variant Settings")
		copied = {row.field_name for row in settings.fields}
		for field in COPIED_TO_VARIANTS:
			if field not in copied:
				settings.append("fields", {"field_name": field})
		settings.do_not_update_variants = 0
		settings.save()
		self.copied = {row.field_name for row in settings.fields}
		self.as_merchant()

	def add_with_sizes_of_their_own(self) -> str:
		"""A product whose variants have a weight, a level and a text the product itself does not."""
		product = self.add(options=self.options, price=20)
		save_all_variant_values(product, weight=2, length=30, width=20)
		set_restock_level(product, 3)
		for code in self.variants_of(product):
			frappe.db.set_value("Item", code, "description", f"<p>Invoice of {code}</p>")
		return product

	def read_items(self, product, before=None):
		names = {code: said["item_name"] for code, said in (before or {}).items()}
		codes = [product, *self.variants_of(product)]
		return {code: as_said(frappe.get_doc("Item", code).as_dict(), names.get(code, "")) for code in codes}

	def get_moved(self, product, gesture) -> dict[str, tuple]:
		"""Each field moved, with what it said before and after."""
		before = self.read_items(product)
		gesture()
		after = self.read_items(product, before)
		return {
			field: (before[code].get(field), said.get(field))
			for code, said in after.items()
			for field in {*said, *before[code]}
			if said.get(field) != before[code].get(field)
		}


class TestWhatTheMerchantSaves(ItemOfTheErpCase):
	def get_updates(self) -> dict:
		return {
			"title": f"Renamed {frappe.generate_hash(length=6)}",
			"category": self.other_group(),
			"description": "<p>Written for the shop.</p>",
			"disabled": 1,
			"collections": [],
			"tax_template": "",
			"gst_hsn_code": "",
		}

	def get_sheet_values(self, product) -> dict:
		variant = self.variants_of(product)[0]
		return {
			"short_description": "One line.",
			"specifications": [{"label": "Wood", "value": "Oak"}],
			"tabs": [{"title": "Care", "content": "<p>A dry cloth.</p>"}],
			"offers": [{"title": "Engraved", "subtitle": "", "content": ""}],
			"videos": [{"url": "https://www.youtube.com/watch?v=aqz-KE-bpKQ", "title": "In use"}],
			"recommended": [create_product(title=self.get_title(), category=self.item_group)["name"]],
			"only_picked": 1,
			"featured": 1,
			"brand": self.get_brand(),
			"google_pages": [],
			"barcodes": [{"item_code": variant, "barcode": "4006381333931"}],
			"price_on_request": 1,
			"backorder": 1,
			"kept_out_of_google": 1,
			"google_category": "1604",
			"lead_time_days": 12,
			"condition": "Refurbished",
		}

	def get_title(self):
		return f"Stays {frappe.generate_hash(length=8)}"

	def other_group(self):
		frappe.set_user("Administrator")
		parent = frappe.db.get_value("Item Group", self.item_group, "parent_item_group")
		name = f"Stays {frappe.generate_hash(length=6)}"
		frappe.get_doc(
			{"doctype": "Item Group", "item_group_name": name, "parent_item_group": parent}
		).insert()
		self.as_merchant()
		return name

	def get_brand(self):
		frappe.set_user("Administrator")
		brand = frappe.get_doc(
			{"doctype": "Brand", "brand": f"Stays {frappe.generate_hash(length=6)}"}
		).insert()
		self.as_merchant()
		return brand.name

	def get_photo(self) -> str:
		# Its own bytes: Frappe gives two equal files one address.
		content = DOT + frappe.generate_hash(length=8).encode()
		file = frappe.new_doc("File")
		file.update({"file_name": f"stays-{frappe.generate_hash(length=6)}.png", "content": content})
		file.is_private = 0
		file.insert(ignore_permissions=True)
		self.addCleanup(frappe.delete_doc, "File", file.name, ignore_permissions=True, force=True)
		return file.file_url

	def test_every_field_of_the_page_is_played(self):  # role-check: ok the merchant plays it (setUp)
		product = self.add(options=self.options, price=20)
		asked = set(inspect.signature(update_product).parameters) - {"item_template"}
		self.assertEqual(asked, set(self.get_updates()))
		self.assertEqual({*WRITERS, *SIZE_KEYS}, set(self.get_sheet_values(product)))

	def test_each_gesture_writes_its_own_fields_only(self):  # role-check: ok the merchant plays it (setUp)
		product = self.add_with_sizes_of_their_own()
		photo = self.get_photo()
		gestures = {
			**{
				f"update {field}": lambda field=field, value=value: update_product(product, **{field: value})
				for field, value in self.get_updates().items()
				if field not in ("category", "disabled")
			},
			**{
				f"sheet {field}": lambda field=field, value=value: save_product_sheet(product, {field: value})
				for field, value in self.get_sheet_values(product).items()
				if field != "brand"
			},
			"price": lambda: save_all_variant_values(product, default_rate=30),
			"photo": lambda: add_product_images(next(iter(self.pages_of(product).values())), [photo]),
			"publish": lambda: set_product_published(product, 1),
			"take offline": lambda: set_product_published(product, 0),
			"restock": lambda: set_restock_level(product, 5),
			"parcel": lambda: save_all_variant_values(product, weight=3, length=40, width=25),
			# Last: the ERP then gives the variants the product's own values.
			"update category": lambda: update_product(product, category=self.other_group()),
			"sheet brand": lambda: save_product_sheet(product, {"brand": self.get_brand()}),
			"bulk category": lambda: bulk_products.set_category(product, {"category": self.other_group()}),
			"bulk brand": lambda: bulk_products.set_brand(product, {"brand": self.get_brand()}),
			"archive": lambda: update_product(product, disabled=1),
		}
		self.assertFalse(set(MOVES) - set(gestures))
		for name, gesture in gestures.items():
			with self.subTest(name):
				allowed = MOVES.get(name, set()) | (self.copied if name in ERP_COPIES else set())
				if name == "sheet condition" and is_kept_on_the_item_too():
					allowed = {"item_condition"}
				moved = self.get_moved(product, gesture)
				wrong = {field: said for field, said in moved.items() if field not in allowed}
				self.assertFalse(wrong, f"{name} wrote on the ERP's Item")

	def test_a_value_added_to_an_option_leaves_the_others_as_they_were(
		self,
	):  # role-check: ok the merchant plays it
		product = self.add_with_sizes_of_their_own()
		before = self.read_items(product)

		save_product_options(product, options=[{"attribute": "Color", "values": ["Black", "White", "Red"]}])

		after = self.read_items(product)
		self.assertGreater(len(after), len(before))
		for code in before:
			with self.subTest(code):
				self.assertEqual(after[code], before[code])

	def test_what_the_gestures_may_write_is_what_the_list_explains(self):
		self.assertEqual(set().union(*MOVES.values()), set(WRITTEN))


class TestTheTextOfTheProduct(ItemOfTheErpCase):
	def test_a_text_written_in_the_shop_leaves_the_one_of_the_invoice(self):
		product = self.add(price=20)
		invoice = frappe.db.get_value("Item", product, "description")

		update_product(product, description="<p>For the shop</p>")

		self.assertEqual(frappe.db.get_value("Item", product, "description"), invoice)
		self.assertIn("For the shop", read(product, "web_long_description"))
		self.assertIn("For the shop", get_product(product)["description"])

	def test_without_a_text_of_its_own_the_shop_shows_the_items_and_says_so(self):
		product = self.add(price=20)
		frappe.db.set_value("Item", product, "description", "<p>For the invoice</p>")

		page = get_product(product)
		self.assertIn("For the invoice", page["description"])
		self.assertTrue(page["sheet"]["shows_item_text"])
		self.assertFalse(read(product, "web_long_description"))

		update_product(product, description="<p>For the shop</p>")
		self.assertFalse(get_product(product)["sheet"]["shows_item_text"])

	def test_the_words_of_the_item_are_not_copied_and_an_emptied_text_shows_them_again(self):
		product = self.add(price=20)
		frappe.db.set_value("Item", product, "description", "<p>For the invoice</p>")

		for text in ("<p>For the invoice</p>", "<p></p>", ""):
			with self.subTest(text):
				update_product(product, description="<p>For the shop</p>")
				update_product(product, description=text)
				self.assertFalse(read(product, "web_long_description"))
				self.assertIn("For the invoice", get_product(product)["description"])

	def test_a_product_made_in_the_shop_keeps_the_erps_own_description(self):
		title = f"Stays {frappe.generate_hash(length=8)}"
		product = self.add(title=title, price=20, description="<p>For the shop</p>")
		with_options = self.add(options=self.options, price=20, description="<p>For the shop</p>")

		for code in (product, with_options):
			with self.subTest(code):
				self.assertNotIn("For the shop", cstr(frappe.db.get_value("Item", code, "description")))
				self.assertIn("For the shop", get_product(code)["description"])

	def test_what_is_written_straight_is_cleaned_as_a_save_does(self):
		product = self.add(price=20)

		update_product(product, description=HOSTILE)
		save_product_sheet(
			product,
			{
				"short_description": HOSTILE,
				"tabs": [{"title": "Care", "content": HOSTILE}],
				"offers": [{"title": "Engraved", "subtitle": "", "content": HOSTILE}],
			},
		)

		text, line, tabs, offers = read(
			product, "web_long_description", "short_description", "tabs", "offers"
		)
		for said in (text, line, tabs[0].content, offers[0].offer_details):
			with self.subTest(said):
				self.assertIn("oak", said)
				self.assertNotIn("onclick", said)
				self.assertNotIn("<script", said)

	def test_the_words_of_the_item_typed_again_stay_the_items(self):
		product = self.add(price=20)
		for of_item, typed in (
			("Oiled oak & brass", "<p>Oiled oak &amp; brass</p>"),
			("<div><p>Oiled oak</p></div>", "<p>Oiled  oak </p>"),
			(
				'<div class="ql-editor read-mode"><p>Oiled</p><p>oak</p></div>',
				"<p>Oiled</p><p>oak</p><p></p>",
			),
		):
			with self.subTest(of_item):
				frappe.db.set_value("Item", product, "description", of_item)
				update_product(product, description=typed)
				self.assertFalse(read(product, "web_long_description"))

		# The same words set out otherwise are a text of the shop.
		frappe.db.set_value("Item", product, "description", "Oiled oak")
		update_product(product, description="<ul><li>Oiled</li><li>oak</li></ul>")
		self.assertIn("<li>", read(product, "web_long_description"))

	def test_a_picture_pasted_in_a_text_becomes_a_file(self):
		product = self.add(price=20)

		update_product(product, description=f'<p>Oak</p><img src="{PIXEL}">')
		save_product_sheet(product, {"tabs": [{"title": "Care", "content": f'<img src="{PIXEL}">'}]})

		text, tabs = read(product, "web_long_description", "tabs")
		for said in (text, tabs[0].content):
			with self.subTest(said):
				self.assertIn('src="/files/', said)

	def test_the_history_of_the_page_keeps_the_text_replaced(self):  # role-check: ok the merchant plays it
		product = self.add(price=20)
		update_product(product, description="<p>The first text</p>")
		update_product(product, description="<p>The second text</p>")

		sheet = shop_sheet.get_sheet(product)
		said = frappe.get_all(
			"Version", filters={"ref_doctype": "Website Item", "docname": sheet}, pluck="data"
		)
		self.assertTrue(any("The first text" in line and "The second text" in line for line in said))

	def test_the_theme_hears_of_a_text_written_straight(self):
		product = self.add(price=20)
		heard = []
		changes = types.ModuleType("neoffice_theme.translation.changes")
		changes.mark = lambda doctype, name: heard.append((doctype, name))
		changes.mark_changed = lambda doc, method=None: None  # the hook of a site that has the theme
		package = types.ModuleType("neoffice_theme.translation")
		package.changes = changes
		root = sys.modules.get("neoffice_theme") or types.ModuleType("neoffice_theme")
		modules = {"neoffice_theme": root, package.__name__: package, changes.__name__: changes}

		with stand_in(modules):
			update_product(product, description="<p>For the shop</p>")

		self.assertIn(("Website Item", shop_sheet.get_sheet(product)), heard)

	def test_a_text_sent_for_a_variant_goes_to_its_product(self):
		product = self.add(options=self.options, price=20)

		update_product(self.variants_of(product)[0], description="<p>For the shop</p>")

		self.assertIn("For the shop", get_product(product)["description"])

	def test_a_site_without_website_items_says_nothing_of_whose_text_it_is(self):
		product = self.add(price=20)

		with patch.object(shop_sheet, "has_field", return_value=False):
			self.assertIsNone(get_product(product)["sheet"]["shows_item_text"])
