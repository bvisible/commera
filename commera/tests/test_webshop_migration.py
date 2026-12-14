# //// Neoffice — added file (no upstream equivalent)

# M1 to M5 of the webshop migration: settings, draft products, categories, page data, publication.
# Behind `commera_webshop_migration`, idempotent and reversible; the Items, prices and stock never move.

from unittest.mock import patch

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from commera import old_addresses, webshop_migration
from commera.tests import webshop_stand_ins
from commera.tests.test_webshop_preflight import PreflightTestCase
from commera.tests.webshop_catalog_support import keys_on
from commera.webshop_catalog import migration
from commera.webshop_catalog.fields import install_fields

CONTENT_KEYS = (
	"descriptions",
	"videos",
	"tabs",
	"offers",
	"backorder",
	"price_on_request",
	"ranking",
	"image_alt",
	"trust_items",
	"specifications",
)

EMPTY_EDITOR = '<div class="ql-editor read-mode"><p><br></p></div>'


class MigrationCase(PreflightTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.created_stand_ins = webshop_stand_ins.ensure()
		install_fields("migration", *CONTENT_KEYS)
		create_custom_fields(
			{
				# The webshop brings this field to Item; a bench without it gets a stand-in.
				"Item": [
					{
						"fieldname": "website_specifications",
						"fieldtype": "Table",
						"options": "Item Website Specification",
						"label": "Website Specifications",
						"insert_after": "description",
					}
				],
				"Item Group": [
					{"fieldname": "show_in_website", "fieldtype": "Check", "label": "Show In Website"},
					{"fieldname": "weightage", "fieldtype": "Int", "label": "Weightage"},
					{"fieldname": "route", "fieldtype": "Data", "label": "Route"},
				],
			}
		)
		frappe.db.commit()

	@classmethod
	def tearDownClass(cls):
		super().tearDownClass()
		webshop_stand_ins.drop(cls.created_stand_ins)

	def setUp(self):
		super().setUp()
		patcher = patch.object(frappe.db, "commit")
		patcher.start()
		self.addCleanup(patcher.stop)
		frappe.local.lang = "en"
		self.template, self.variants = self.make_template()
		self.plain = self.make_priced_plain_item()

	def publish(self, *item_codes, **fields):
		for item_code in item_codes:
			self.make_website_item(item_code, published=1, **fields)

	def run_migration(self, *steps, keys=()):
		with keys_on("migration", *keys):
			return migration.run(steps or None)

	def get_pages(self, product):
		return frappe.get_all(
			"Style Attribute Variant",
			filters={"item_style": product},
			fields=["name", "is_published", "route"],
		)

	def get_sizes(self, page):
		return frappe.get_all("Color Size Item", filters={"parent": page}, pluck="item_code")

	def count(self, doctype, **filters):
		return frappe.db.count(doctype, filters)


class TestTheKeyAndTheBridge(MigrationCase):
	def test_with_the_key_off_the_tool_refuses_and_writes_nothing(self):
		self.publish(self.template, *self.variants)
		before = self.count("Style Attribute Configurator")

		with self.assertRaises(frappe.ValidationError):
			migration.run()

		self.assertEqual(self.count("Style Attribute Configurator"), before)

	def test_with_the_key_off_the_bridge_does_nothing(self):
		self.assertEqual(webshop_migration.apply_webshop_extras([self.plain]), {})

	def test_a_site_without_the_webshop_has_nothing_to_migrate(self):
		with (
			keys_on("migration"),
			patch.object(migration.preflight, "is_webshop_installed", return_value=False),
		):
			with self.assertRaises(frappe.ValidationError):
				migration.run()


class TestSettings(MigrationCase):
	def setUp(self):
		super().setUp()
		for fieldname in ("sale_price_list", "default_price_list", "ecommerce_warehouse"):
			frappe.db.set_single_value("Commera Settings", fieldname, None)
		self.leaf = frappe.db.get_value("Warehouse", {"is_group": 0}, "name")
		webshop = frappe.get_doc("Webshop Settings")
		webshop.price_list = self.sale_price_list
		webshop.compare_at_price_list = self.default_price_list
		webshop.save()
		self.publish(self.plain, website_warehouse=self.leaf)

	def get_setting(self, fieldname):
		return frappe.db.get_single_value("Commera Settings", fieldname)

	def test_the_shop_that_was_open_stays_open_and_a_rollback_closes_it_again(self):
		# Commera starts private: visitors would get 503 on the home page, the products and the cart
		frappe.db.set_single_value("Commera Settings", "storefront_published", 0)

		self.run_migration("settings")
		self.assertTrue(self.get_setting("storefront_published"))

		with keys_on("migration"):
			migration.rollback(["settings"])
		self.assertFalse(self.get_setting("storefront_published"))

	def test_a_shop_with_nothing_on_show_is_not_opened(self):
		frappe.db.set_single_value("Commera Settings", "storefront_published", 0)
		frappe.db.set_value("Website Item", {"published": 1}, "published", 0)

		self.run_migration("settings")

		self.assertFalse(self.get_setting("storefront_published"))

	def test_a_shop_kept_from_visitors_is_not_opened(self):
		# a members-only or under-maintenance shop must not become public at the switch
		for closed in ("login_required_to_view_products", "maintenance_webshop"):
			with self.subTest(closed):
				frappe.db.set_single_value("Commera Settings", "storefront_published", 0)
				frappe.db.set_single_value("Webshop Settings", closed, 1)

				self.run_migration("settings")

				self.assertFalse(self.get_setting("storefront_published"))
				frappe.db.set_single_value("Webshop Settings", closed, 0)

	def test_empty_settings_are_filled_from_the_webshop(self):
		report = self.run_migration("settings")

		self.assertEqual(self.get_setting("sale_price_list"), self.sale_price_list)
		self.assertEqual(self.get_setting("default_price_list"), self.default_price_list)
		self.assertEqual(self.get_setting("ecommerce_warehouse"), self.leaf)
		self.assertEqual(
			sorted(report["settings"]["set"]),
			["default_price_list", "ecommerce_warehouse", "sale_price_list"],
		)

	def test_without_a_compare_at_list_the_default_list_is_the_sale_list(self):
		webshop = frappe.get_doc("Webshop Settings")
		webshop.compare_at_price_list = None
		webshop.save()

		self.run_migration("settings")

		self.assertEqual(self.get_setting("default_price_list"), self.sale_price_list)

	def test_the_promises_and_trust_items_are_copied_only_with_their_key(self):
		webshop = frappe.get_doc("Webshop Settings")
		webshop.delivery_delay = "2 to 4 days"
		webshop.return_days = 30
		webshop.promise_note = "Free shipping from 100"
		webshop.append("trust_items", {"label": "Secure payment", "icon": "Lock"})
		webshop.save()

		self.run_migration("settings")
		self.assertFalse(self.get_setting("custom_delivery_delay"))

		report = self.run_migration("settings", keys=("trust_items",))

		self.assertEqual(self.get_setting("custom_delivery_delay"), "2 to 4 days")
		self.assertEqual(self.get_setting("custom_return_days"), 30)
		self.assertEqual(self.get_setting("custom_promise_note"), "Free shipping from 100")
		self.assertEqual(
			frappe.get_all("Commera Trust Item", filters={"parent": "Commera Settings"}, pluck="label"),
			["Secure payment"],
		)
		self.assertIn("custom_delivery_delay", report["settings"]["set"])

		self.run_migration("settings", keys=("trust_items",))
		self.assertEqual(self.count("Commera Trust Item", parent="Commera Settings"), 1)

		with keys_on("migration"):
			migration.rollback(["settings"])
		self.assertFalse(self.get_setting("custom_delivery_delay"))
		self.assertEqual(self.count("Commera Trust Item", parent="Commera Settings"), 0)

	def test_the_search_by_supplier_reference_follows_the_webshop(self):
		frappe.db.set_single_value("Commera Settings", "search_supplier_references", 0)
		self.run_migration("settings")
		self.assertFalse(self.get_setting("search_supplier_references"))

		webshop = frappe.get_doc("Webshop Settings")
		webshop.search_supplier_references = 1
		webshop.save()
		self.run_migration("settings")

		self.assertTrue(self.get_setting("search_supplier_references"))

	def test_a_setting_already_made_is_never_changed(self):
		frappe.db.set_single_value("Commera Settings", "sale_price_list", self.default_price_list)

		report = self.run_migration("settings")

		self.assertEqual(self.get_setting("sale_price_list"), self.default_price_list)
		self.assertNotIn("sale_price_list", report["settings"]["set"])

	def test_rolling_back_restores_what_was_there(self):
		frappe.db.set_single_value("Commera Settings", "ecommerce_warehouse", self.leaf)
		self.run_migration("settings")

		with keys_on("migration"):
			migration.rollback(["settings"])

		self.assertEqual(self.get_setting("sale_price_list") or None, None)
		self.assertEqual(self.get_setting("ecommerce_warehouse"), self.leaf)


class TestProducts(MigrationCase):
	def test_a_template_becomes_one_draft_page_per_colour_with_its_published_sizes(self):
		self.publish(self.template, *self.variants)

		report = self.run_migration("products")

		pages = self.get_pages(self.template)
		self.assertEqual(report["products"]["imported"], 1)
		self.assertTrue(pages)
		self.assertFalse(any(page.is_published for page in pages))
		self.assertEqual(
			sorted({code for page in pages for code in self.get_sizes(page.name)}), sorted(self.variants)
		)

	def test_a_variant_that_is_not_published_is_not_sold(self):
		self.publish(self.template, self.variants[0])

		self.run_migration("products")

		sold = {code for page in self.get_pages(self.template) for code in self.get_sizes(page.name)}
		self.assertEqual(sold, {self.variants[0]})

	def test_a_simple_item_becomes_one_draft_page(self):
		self.publish(self.plain)

		self.run_migration("products")

		self.assertEqual(len(self.get_pages(self.plain)), 1)

	def test_a_blocked_product_is_left_out_and_said_so(self):
		frappe.db.set_value("Item", self.plain, "disabled", 1)
		self.publish(self.plain)

		report = self.run_migration("products")

		self.assertEqual(self.get_pages(self.plain), [])
		self.assertEqual(report["products"]["left_out"][self.plain], ["not_for_sale"])

	def test_running_again_makes_nothing_more(self):
		self.publish(self.template, *self.variants)
		self.publish(self.plain)
		self.run_migration("products")
		pages = self.count("Style Attribute Variant")

		report = self.run_migration("products")

		self.assertEqual(self.count("Style Attribute Variant"), pages)
		self.assertEqual(report["products"]["imported"], 0)

	def test_the_items_prices_and_stock_do_not_move(self):
		self.publish(self.template, *self.variants)
		self.publish(self.plain)
		before = [self.count(doctype) for doctype in ("Item", "Item Price", "Bin")]

		self.run_migration("products")

		self.assertEqual([self.count(doctype) for doctype in ("Item", "Item Price", "Bin")], before)

	def test_rolling_back_removes_what_the_run_made_and_nothing_else(self):
		self.publish(self.template, *self.variants)
		pages = self.count("Style Attribute Variant")
		configurators = self.count("Style Attribute Configurator")
		self.run_migration("products")

		with keys_on("migration"):
			report = migration.rollback(["products"])

		self.assertEqual(self.count("Style Attribute Variant"), pages)
		self.assertEqual(self.count("Style Attribute Configurator"), configurators)
		self.assertGreater(report["products"]["removed_pages"], 0)
		self.assertTrue(frappe.db.exists("Item", self.template))

	def test_a_product_with_no_price_on_request_key_stays_blocked(self):
		frappe.db.delete("Item Price", {"item_code": self.plain})
		self.publish(self.plain)

		report = self.run_migration("products")

		self.assertEqual(report["products"]["left_out"][self.plain], ["no_public_price"])

	def test_with_the_price_on_request_key_an_unpriced_product_comes_and_is_flagged(self):
		frappe.db.delete("Item Price", {"item_code": self.plain})
		self.publish(self.plain)

		report = self.run_migration("products", "pages", keys=("price_on_request",))

		self.assertEqual(len(self.get_pages(self.plain)), 1)
		self.assertEqual(frappe.db.get_value("Item", self.plain, "custom_price_on_request"), 1)
		self.assertNotIn(self.plain, report["products"]["left_out"])

	def test_a_gift_card_is_never_put_on_request(self):
		frappe.db.delete("Item Price", {"item_code": self.plain})
		self.publish(self.plain, is_gift_card=1)

		report = self.run_migration("products", keys=("price_on_request",))

		self.assertIn(self.plain, report["products"]["left_out"])
		self.assertEqual(self.get_pages(self.plain), [])


class TestPages(MigrationCase):
	def setUp(self):
		super().setUp()
		self.publish(
			self.plain,
			web_item_name="Oak Table",
			seo_title="Oak Table | Shop",
			seo_description="A solid oak table.",
			short_description="Solid oak",
			web_long_description="<p>Made to last</p>",
			on_backorder=1,
		)
		self.run_migration("products")
		self.page = self.get_pages(self.plain)[0].name

	def apply(self, *keys):
		return self.run_migration("pages", keys=keys)

	def get_page_value(self, fieldname):
		return frappe.db.get_value("Style Attribute Variant", self.page, fieldname)

	def test_the_name_and_the_meta_tags_are_copied(self):
		self.apply()

		self.assertEqual(self.get_page_value("display_name"), "Oak Table")
		self.assertEqual(self.get_page_value("meta_title"), "Oak Table | Shop")
		self.assertEqual(self.get_page_value("meta_description"), "A solid oak table.")

	def test_the_route_follows_the_name_only_when_that_key_is_on(self):
		self.apply()
		self.assertNotEqual(self.get_page_value("route"), "oak-table")

		self.apply("slug_from_name")

		self.assertEqual(self.get_page_value("route"), "oak-table")

	def test_the_pictures_are_added_once(self):
		slideshow = frappe.get_doc(
			{
				"doctype": "Website Slideshow",
				"slideshow_name": f"Migration {self.suffix}",
				"slideshow_items": [{"image": "/files/one.jpg"}, {"image": "/files/two.jpg"}],
			}
		).insert()
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "slideshow", slideshow.name)
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "website_image", "/files/main.jpg")

		self.apply()
		self.apply()

		images = frappe.get_all(
			"Website Slideshow Item",
			filters={"parent": self.page, "parenttype": "Style Attribute Variant"},
			pluck="image",
		)
		for image in ("/files/main.jpg", "/files/one.jpg", "/files/two.jpg"):
			self.assertEqual(images.count(image), 1)

	def test_descriptions_go_to_the_items_fields_when_their_key_is_on(self):
		self.apply()
		self.assertFalse(frappe.db.get_value("Item", self.plain, "custom_short_description"))

		self.apply("descriptions")

		self.assertEqual(frappe.db.get_value("Item", self.plain, "custom_short_description"), "Solid oak")
		self.assertEqual(
			frappe.db.get_value("Item", self.plain, "custom_long_description"), "<p>Made to last</p>"
		)

	def test_the_page_content_is_folded_into_the_long_description_when_there_is_none(self):
		frappe.db.set_value(
			"Website Item",
			{"item_code": self.plain},
			{"web_long_description": "", "website_content": "<p>Page body</p>"},
		)

		self.apply("descriptions")

		self.assertEqual(
			frappe.db.get_value("Item", self.plain, "custom_long_description"), "<p>Page body</p>"
		)

	def test_the_specifications_of_the_shop_page_are_copied_only_with_their_key(self):
		self.add_specifications("Website Item", ("Weight", "2 kg"), ("Material", "Oak"))

		self.apply()
		self.assertEqual(self.get_item_specifications(), [])

		self.apply("specifications")
		self.apply("specifications")

		self.assertEqual(self.get_item_specifications(), [("Weight", "2 kg"), ("Material", "Oak")])

		with keys_on("migration"):
			migration.rollback(["pages"])
		self.assertEqual(self.get_item_specifications(), [])

	def test_an_item_with_its_own_specifications_keeps_them(self):
		self.add_specifications("Item", ("Weight", "3 kg"))
		self.add_specifications("Website Item", ("Weight", "2 kg"))

		self.apply("specifications")

		self.assertEqual(self.get_item_specifications(), [("Weight", "3 kg")])

	def add_specifications(self, doctype, *rows):
		filters = self.plain if doctype == "Item" else {"item_code": self.plain}
		doc = frappe.get_doc(doctype, filters)
		for label, value in rows:
			doc.append("website_specifications", {"label": label, "description": value})
		doc.save()

	def get_item_specifications(self):
		rows = frappe.get_all(
			"Item Website Specification",
			filters={"parent": self.plain, "parenttype": "Item"},
			fields=["label", "description"],
			order_by="idx",
		)
		return [(row.label, row.description) for row in rows]

	def test_an_editor_left_empty_is_not_a_long_description(self):
		self.set_shop_texts(web_long_description=EMPTY_EDITOR, website_content="<p>Page body</p>")
		self.apply("descriptions")
		self.assertEqual(
			frappe.db.get_value("Item", self.plain, "custom_long_description"), "<p>Page body</p>"
		)

	def test_nothing_is_written_when_the_shop_holds_no_text(self):
		self.set_shop_texts(web_long_description=EMPTY_EDITOR, website_content="", description="")
		self.apply("descriptions")
		self.assertFalse(frappe.db.get_value("Item", self.plain, "custom_long_description"))

	def test_the_shop_pages_own_description_is_kept_when_it_differs_from_the_items(self):
		self.set_shop_texts(web_long_description="", description="<p>Shop wording</p>")
		self.apply("descriptions")
		self.assertEqual(
			frappe.db.get_value("Item", self.plain, "custom_long_description"), "<p>Shop wording</p>"
		)

	def test_the_items_description_is_not_written_twice(self):
		frappe.db.set_value("Item", self.plain, "description", "<p>Item wording</p>")
		self.set_shop_texts(web_long_description="", description="<p>Item wording</p>")
		self.apply("descriptions")
		self.assertFalse(frappe.db.get_value("Item", self.plain, "custom_long_description"))

	def set_shop_texts(self, **values):
		frappe.db.set_value("Website Item", {"item_code": self.plain}, values)

	def test_videos_tabs_and_offers_follow_their_own_keys(self):
		webshop_item = frappe.get_doc("Website Item", {"item_code": self.plain})
		webshop_item.append(
			"videos", {"source": "YouTube", "url": "https://videos.example.test/a", "title": "Demo"}
		)
		webshop_item.append("tabs", {"label": "Care", "content": "<p>Wash</p>"})
		webshop_item.append(
			"offers", {"offer_title": "Free shipping", "offer_subtitle": "", "offer_details": "Soon"}
		)
		webshop_item.save()

		self.apply("tabs")
		self.apply("tabs")

		blocks = frappe.get_all(
			"Commera Product Block", filters={"parent": self.plain}, fields=["block_type", "title", "content"]
		)
		self.assertEqual([(block.block_type, block.title) for block in blocks], [("Tab", "Care")])

		self.apply("videos", "offers")

		kinds = sorted(
			block.block_type
			for block in frappe.get_all(
				"Commera Product Block", filters={"parent": self.plain}, fields=["block_type"]
			)
		)
		self.assertEqual(kinds, ["Offer", "Tab", "Video"])

	def test_the_backorder_flag_is_copied_only_with_its_key(self):
		self.apply()
		self.assertFalse(frappe.db.get_value("Item", self.plain, "custom_on_backorder"))

		self.apply("backorder")

		self.assertEqual(frappe.db.get_value("Item", self.plain, "custom_on_backorder"), 1)

	def test_recommended_products_are_linked_to_their_pages(self):
		other = self.make_priced_plain_item()
		self.publish(other)
		self.run_migration("products")
		other_page = self.get_pages(other)[0].name
		webshop_item = frappe.get_doc("Website Item", {"item_code": self.plain})
		webshop_item.append(
			"recommended_items",
			{"website_item": frappe.db.get_value("Website Item", {"item_code": other}, "name")},
		)
		webshop_item.save()

		self.apply()
		self.apply()

		configurator = frappe.db.get_value("Style Attribute Variant", self.page, "configurator")
		linked = frappe.get_all("Recommended Variant", filters={"parent": configurator}, pluck="item_variant")
		self.assertEqual(linked, [other_page])

	def test_running_again_changes_nothing(self):
		self.apply("descriptions", "slug_from_name")
		modified = self.get_page_value("modified")

		report = self.apply("descriptions", "slug_from_name")

		self.assertEqual(self.get_page_value("modified"), modified)
		self.assertEqual(sum(report["pages"].values()), 0)

	def test_rolling_back_gives_the_old_values_back(self):
		route = self.get_page_value("route")
		self.apply("descriptions", "slug_from_name")
		self.assertEqual(self.get_page_value("display_name"), "Oak Table")

		with keys_on("migration"):
			migration.rollback(["pages"])

		item_name = frappe.db.get_value("Item", self.plain, "item_name")
		self.assertEqual(self.get_page_value("display_name"), item_name)
		self.assertFalse(self.get_page_value("meta_title"))
		self.assertEqual(self.get_page_value("route"), route)
		self.assertFalse(frappe.db.get_value("Item", self.plain, "custom_short_description"))

	def test_the_ranking_is_copied_only_with_its_key(self):
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "ranking", 7)

		self.apply()
		self.assertFalse(self.get_page_value("custom_ranking"))

		self.apply("ranking")
		self.assertEqual(self.get_page_value("custom_ranking"), 7)

	def test_the_picture_texts_are_copied_only_with_their_key(self):
		slideshow = frappe.get_doc(
			{
				"doctype": "Website Slideshow",
				"slideshow_name": f"Alt {self.suffix}",
				"slideshow_items": [{"image": "/files/side.jpg", "image_alt": "Side view"}],
			}
		).insert()
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "slideshow", slideshow.name)
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "website_image", "/files/main.jpg")
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "website_image_alt", "Front view")

		self.apply()
		self.assertEqual(self.get_alts(), {"/files/main.jpg": None, "/files/side.jpg": None})

		self.apply("image_alt")
		self.assertEqual(self.get_alts(), {"/files/main.jpg": "Front view", "/files/side.jpg": "Side view"})

		with keys_on("migration"):
			migration.rollback(["pages"])
		self.assertEqual(self.get_alts(), {})

	def get_alts(self):
		rows = frappe.get_all(
			"Website Slideshow Item",
			filters={"parent": self.page, "parenttype": "Style Attribute Variant"},
			fields=["image", "image_alt"],
		)
		return {row.image: row.image_alt or None for row in rows if row.image.startswith("/files/")}

	def test_the_bridge_applies_the_page_data_of_a_batch_the_importer_made(self):
		with keys_on("migration"):
			counts = webshop_migration.apply_webshop_extras([self.plain])

		self.assertEqual(self.get_page_value("display_name"), "Oak Table")
		self.assertIsInstance(counts, dict)


class TestCategories(MigrationCase):
	def setUp(self):
		super().setUp()
		self.parent_group = self.make_group("Shop Parent", weightage=2)
		self.child_group = self.make_group("Shop Child", parent=self.parent_group, weightage=1)
		self.hidden_group = self.make_group("Hidden Group", show=0)
		frappe.db.set_value("Item", self.plain, "item_group", self.child_group)
		self.publish(self.plain)
		self.run_migration("products")

	def make_group(self, label, parent=None, show=1, weightage=0):
		group = frappe.new_doc("Item Group")
		group.item_group_name = f"{label} {self.suffix}"
		group.parent_item_group = parent or self.get_root_group()
		group.custom_displayname = group.item_group_name
		group.show_in_website = show
		group.weightage = weightage
		return group.insert().name

	def get_menu(self):
		return frappe.get_all(
			"Commera Menu",
			filters={"title": migration.MENU_TITLE},
			fields=["name", "menu_type", "parent_commera_menu"],
		)

	def test_an_old_category_address_leads_to_its_collection(self):
		frappe.db.delete("Commera Old Address")
		frappe.db.set_value("Item Group", self.child_group, "route", f"products/old-child-{self.suffix}")

		self.run_migration("categories", "redirects")

		slug = frappe.db.get_value("Commera Collection", {"title": self.child_group}, "route_slug")
		self.assertEqual(
			old_addresses.get_recorded(f"products/old-child-{self.suffix}"), f"/products?category={slug}"
		)

	def test_a_shop_group_gets_a_collection_and_a_menu_entry_under_its_parent(self):
		self.run_migration("categories")

		titles = frappe.get_all(
			"Commera Menu",
			filters={"title": ["like", f"%{self.suffix}"]},
			fields=["title", "parent_commera_menu"],
		)
		by_title = {row.title: row.parent_commera_menu for row in titles}
		self.assertIn(f"Shop Child {self.suffix}", by_title)
		self.assertEqual(
			by_title[f"Shop Child {self.suffix}"],
			frappe.db.get_value("Commera Menu", {"title": f"Shop Parent {self.suffix}"}),
		)
		self.assertNotIn(f"Hidden Group {self.suffix}", by_title)

	def test_the_menu_is_made_but_not_put_on_the_storefront(self):
		live = frappe.db.get_single_value("Shop Theme Settings", "header_menu")

		self.run_migration("categories")

		self.assertEqual(self.get_menu()[0].menu_type, "Header")
		self.assertEqual(frappe.db.get_single_value("Shop Theme Settings", "header_menu"), live)

	def test_the_item_groups_are_never_moved(self):
		parents = dict(frappe.get_all("Item Group", fields=["name", "parent_item_group"], as_list=True))

		self.run_migration("categories")

		self.assertEqual(
			dict(frappe.get_all("Item Group", fields=["name", "parent_item_group"], as_list=True)), parents
		)

	def test_an_extra_group_of_the_website_item_files_the_product_there(self):
		extra = self.make_group("Extra Group")
		webshop_item = frappe.get_doc("Website Item", {"item_code": self.plain})
		webshop_item.append("website_item_groups", {"item_group": extra})
		webshop_item.save()

		self.run_migration("categories")

		collection = frappe.db.get_value("Commera Collection", {"title": extra})
		configurator = frappe.db.get_value(
			"Style Attribute Variant", self.get_pages(self.plain)[0].name, "configurator"
		)
		self.assertTrue(
			frappe.db.exists("Collection Product", {"parent": collection, "product": configurator})
		)

	def test_running_again_makes_no_second_menu(self):
		self.run_migration("categories")
		entries = self.count("Commera Menu")

		self.run_migration("categories")

		self.assertEqual(self.count("Commera Menu"), entries)

	def test_rolling_back_removes_the_menu_and_the_collections_it_made(self):
		menus, collections = self.count("Commera Menu"), self.count("Commera Collection")
		self.run_migration("categories")

		with keys_on("migration"):
			migration.rollback(["categories"])

		self.assertEqual(self.count("Commera Menu"), menus)
		self.assertEqual(self.count("Commera Collection"), collections)


class TestPublication(MigrationCase):
	def setUp(self):
		super().setUp()
		self.unpriced = self.make_priced_plain_item()
		frappe.db.delete("Item Price", {"item_code": self.unpriced})
		self.publish(self.plain, self.unpriced)

	def test_ready_pages_go_live_and_the_others_stay_drafts_with_their_reason(self):
		self.run_migration("products", keys=("price_on_request",))
		frappe.db.set_value("Item", self.unpriced, "custom_price_on_request", 0)

		report = self.run_migration("publication")

		self.assertTrue(all(page.is_published for page in self.get_pages(self.plain)))
		self.assertFalse(any(page.is_published for page in self.get_pages(self.unpriced)))
		self.assertEqual(report["publication"]["published"], 1)
		self.assertEqual(
			[row["item_template"] for row in report["publication"]["not_published"]], [self.unpriced]
		)

	def test_a_page_the_merchant_published_before_is_not_ours_to_unpublish(self):
		self.run_migration("products")
		self.run_migration("publication")

		with keys_on("migration"):
			report = migration.rollback(["publication"])

		self.assertFalse(any(page.is_published for page in self.get_pages(self.plain)))
		self.assertEqual(report["publication"]["unpublished"], 1)


class TestEverythingTogether(MigrationCase):
	def test_the_whole_run_then_the_whole_rollback_leave_the_site_as_it_was(self):
		self.publish(self.template, *self.variants)
		self.publish(self.plain, web_item_name="Oak Table")
		counts = {
			doctype: self.count(doctype)
			for doctype in (
				"Item",
				"Item Price",
				"Bin",
				"Style Attribute Variant",
				"Commera Collection",
				"Commera Menu",
			)
		}

		with keys_on("migration", "slug_from_name"):
			report = migration.run()
		self.assertEqual(report["publication"]["published"], 2)
		self.assertEqual(self.count("Item"), counts["Item"])
		self.assertEqual(self.count("Item Price"), counts["Item Price"])

		with keys_on("migration"):
			migration.rollback()

		self.assertEqual({doctype: self.count(doctype) for doctype in counts}, counts)

	def test_a_rollback_after_a_full_run_undoes_what_the_importer_hook_wrote(self):
		self.publish(
			self.plain,
			web_item_name="Oak Table",
			short_description="Solid oak",
			web_long_description="<p>Made to last</p>",
			neoffice_video_url="https://example.com/oak.mp4",
		)

		with keys_on("migration", "descriptions", "videos"):
			report = migration.run()

		self.assertEqual(
			frappe.db.get_value("Item", self.plain, "custom_long_description"), "<p>Made to last</p>"
		)
		self.assertEqual(self.count("Commera Product Block", parent=self.plain), 1)
		self.assertEqual(report["products"]["page_data"]["descriptions"], 2)

		with keys_on("migration"):
			migration.rollback()

		self.assertFalse(frappe.db.get_value("Item", self.plain, "custom_long_description"))
		self.assertFalse(frappe.db.get_value("Item", self.plain, "custom_short_description"))
		self.assertEqual(self.count("Commera Product Block", parent=self.plain), 0)


class TestRedirects(MigrationCase):
	def setUp(self):
		super().setUp()
		frappe.db.delete("Commera Old Address")
		self.publish(self.plain, route="products/old-shop/plain-thing-x7k2q")

	def migrate(self):
		return self.run_migration("settings", "products", "categories", "pages", "publication", "redirects")

	def test_the_old_product_address_leads_to_its_new_page(self):
		report = self.migrate()

		page = frappe.db.get_value("Style Attribute Variant", {"item_style": self.plain}, "route")
		self.assertEqual(
			old_addresses.get_recorded("products/old-shop/plain-thing-x7k2q"), f"/products/{page}"
		)
		self.assertEqual(report["redirects"]["products"], 1)

	def test_a_rerun_adds_nothing_and_a_rollback_removes_them(self):
		self.migrate()
		count = self.count("Commera Old Address")
		self.run_migration("redirects")
		self.assertEqual(self.count("Commera Old Address"), count)

		with keys_on("migration"):
			migration.rollback(["redirects"])

		self.assertIsNone(old_addresses.get_recorded("products/old-shop/plain-thing-x7k2q"))

	def test_the_listing_the_feed_and_the_brand_pages_lead_to_commera(self):
		if not frappe.db.exists("Brand", "Zz Café & Co"):
			frappe.get_doc({"doctype": "Brand", "brand": "Zz Café & Co"}).insert(ignore_permissions=True)
		frappe.db.set_value("Item", self.plain, "brand", "Zz Café & Co")

		self.migrate()

		self.assertEqual(old_addresses.get_recorded("all-products"), "/products")
		self.assertEqual(old_addresses.get_recorded("feeds/google.xml"), "/feeds/google-merchant.xml")
		self.assertEqual(
			old_addresses.get_recorded("brands/zz-cafe-co"), "/products?brands=Zz+Caf%C3%A9+%26+Co"
		)

	def test_an_address_a_new_page_now_uses_is_not_redirected(self):
		self.migrate()
		page = frappe.db.get_value("Style Attribute Variant", {"item_style": self.plain}, "route")
		other = self.make_priced_plain_item()
		self.publish(other, route=f"products/{page}")
		# read last, so the other product's redirect comes after the one that frees the address
		frappe.db.set_value(
			"Website Item", {"item_code": other}, "modified", "2000-01-01", update_modified=False
		)

		self.run_migration("products", "pages", "publication", "redirects")
		self.assertTrue(frappe.db.exists("Style Attribute Variant", {"item_style": other, "is_published": 1}))

		self.assertIsNone(old_addresses.get_recorded(f"products/{page}"))

	def test_the_customer_pages_of_the_webshop_lead_to_the_account(self):
		self.migrate()

		for old, new in (
			("all-item-groups", "/products"),
			("shop-by-category", "/products"),
			("wishlist", "/account/wishlist"),
			("checkout", "/cart/checkout"),
			("addresses", "/account/address"),
			("my-addresses", "/account/address"),
			("my_addresses", "/account/address"),
		):
			self.assertEqual(old_addresses.get_recorded(old), new, old)

		self.run_migration("redirects", keys=("categories_page",))

		self.assertEqual(old_addresses.get_recorded("shop-by-category"), "/categories")
