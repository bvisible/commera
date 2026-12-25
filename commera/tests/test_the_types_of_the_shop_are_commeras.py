# //// Neoffice — added file (no upstream equivalent)
"""The Website Item, the settings of the shop and their tables came from the webshop on 2026-12-24. They load, save and
are found on a site that never had it; with it, its own classes extend these."""

import json
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera import neoffice_footprint
from commera.commera_catalogue.doctype.webshop_settings.webshop_settings import WebshopSettings
from commera.commera_catalogue.doctype.website_item.website_item import CONDITION_FIELDS, WebsiteItem
from commera.webshop_catalog import put_online, website_items

MODULE = "Commera Catalogue"
TYPES = (
	"Website Item",
	"Website Item Warehouse Source",
	"Website Item Tabbed Section",
	"Website Item Video",
	"Recommended Items",
	"Website Offer",
	"Webshop Settings",
	"Webshop Warehouse Source",
	"Gift Card Amount",
	"Webshop Payment Method",
	"Webshop Trust Item",
	"Store Closure",
	"Store Opening Hours",
	"B2B Customer Group",
	"Reseller Catalogue Group",
)


def make_item(**values) -> str:
	return (
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": f"ZZ-TYPES-{frappe.generate_hash(length=8)}",
				"item_name": "Oak lamp",
				"item_group": frappe.db.get_value("Item Group", {"is_group": 0}),
				"stock_uom": "Nos",
				"is_stock_item": 0,
				**values,
			}
		)
		.insert()
		.name
	)


def make_page(item_code: str, **values):
	return frappe.get_doc(
		{
			"doctype": "Website Item",
			"item_code": item_code,
			"web_item_name": "Oak lamp",
			"published": 0,
			**values,
		}
	)


class TestTheTypesOfTheShopAreCommeras(IntegrationTestCase):
	def test_each_of_them_is_filed_here_and_loads(self):
		self.assertIn(MODULE, frappe.get_module_list("commera"))
		for doctype in TYPES:
			with self.subTest(doctype=doctype):
				found = frappe.db.get_value("DocType", doctype, ["module", "custom"], as_dict=True)
				self.assertEqual((found.module, found.custom), (MODULE, 0))
				self.assertEqual(frappe.new_doc(doctype).doctype, doctype)
		self.assertTrue(website_items.has_website_items())

	def test_every_type_of_the_module_is_one_of_them(self):
		self.assertEqual(sorted(frappe.get_all("DocType", {"module": MODULE}, pluck="name")), sorted(TYPES))

	def test_what_they_link_to_is_no_type_of_the_webshop(self):
		"""Else a site without the webshop could not save them."""
		linked = set()
		for doctype in TYPES:
			path = frappe.get_app_path(
				"commera",
				"commera_catalogue",
				"doctype",
				frappe.scrub(doctype),
				f"{frappe.scrub(doctype)}.json",
			)
			with open(path) as file:
				fields = json.load(file)["fields"]
			linked |= {
				df["options"] for df in fields if df["fieldtype"] in ("Link", "Table", "Table MultiSelect")
			}
		modules = frappe.get_all("DocType", {"name": ("in", list(linked))}, ["name", "module"], as_list=True)
		self.assertEqual({name for name, _module in modules}, linked)
		self.assertNotIn("Webshop", {module for _name, module in modules})

	def test_the_class_served_is_ours_or_extends_it(self):
		self.assertIsInstance(frappe.new_doc("Website Item"), WebsiteItem)
		self.assertIsInstance(frappe.new_doc("Webshop Settings"), WebshopSettings)


class TestAWebsiteItemByItself(IntegrationTestCase):
	"""Our class alone, as on a site without the webshop."""

	def setUp(self):
		hooks = frappe.get_hooks

		def without_the_webshops_classes(hook=None, *args, **kwargs):
			return {} if hook == "override_doctype_class" else hooks(hook, *args, **kwargs)

		self.enterContext(patch.object(frappe, "get_hooks", side_effect=without_the_webshops_classes))
		for doctype in ("Website Item", "Webshop Settings"):
			frappe.controllers.get(frappe.local.site, {}).pop(doctype, None)
			self.addCleanup(
				lambda name=doctype: frappe.controllers.get(frappe.local.site, {}).pop(name, None)
			)
		self.item = make_item()

	def test_it_is_ours_that_is_played(self):
		self.assertIs(type(frappe.new_doc("Website Item")), WebsiteItem)

	def test_it_is_named_by_its_series_and_gets_an_address_once_published(self):
		page = make_page(self.item).insert()
		self.assertTrue(page.name.startswith("WEB-ITM-"), page.name)
		self.assertFalse(page.route)
		page.published = 1
		page.save()
		self.assertIn("oak-lamp", page.route)

	def test_a_page_goes_online_where_a_category_has_no_address(self):
		"""The webshop alone gives a category one. Once it is gone its column can stay, with the former address in it."""
		if frappe.db.has_column("Item Group", "route"):
			group = frappe.db.get_value("Item", self.item, "item_group")
			frappe.db.set_value("Item Group", group, "route", "former-shop", update_modified=False)
		meta = type(frappe.get_meta("Item Group"))
		has_field = meta.has_field

		def as_without_the_webshop(self, fieldname):
			return (self.name, fieldname) != ("Item Group", "route") and has_field(self, fieldname)

		with patch.object(meta, "has_field", as_without_the_webshop):
			page = make_page(self.item, published=1).insert()
		self.assertTrue(page.route.startswith("oak-lamp-"), page.route)

	def test_an_item_has_one_and_not_two(self):
		make_page(self.item).insert()
		with self.assertRaises(frappe.ValidationError):
			make_page(self.item).insert()

	def test_a_private_picture_is_refused_aloud(self):
		file = frappe.new_doc("File")
		content = frappe.generate_hash(length=40)
		file.update({"file_name": f"zz-{content[:8]}.txt", "content": content, "is_private": 1})
		file.insert()
		frappe.clear_messages()
		page = make_page(self.item, website_image=file.file_url).insert()
		self.assertIsNone(page.website_image)
		self.assertEqual(len(frappe.get_message_log()), 1)

	def test_the_address_of_the_former_shop_shows_no_empty_page(self):
		with self.assertRaises(frappe.PageDoesNotExistError):
			make_page(self.item).insert().get_context(frappe._dict())

	def test_the_category_gives_its_specifications(self):
		group = frappe.db.get_value("Item", self.item, "item_group")
		# The row alone: the table is on the category only where the webshop, or an earlier ERPNext, put it.
		row = {"parent": group, "parenttype": "Item Group", "parentfield": "website_specifications"}
		row |= {"doctype": "Item Website Specification", "label": "Wood", "description": "Oak"}
		frappe.get_doc(row).db_insert()
		page = make_page(self.item, item_group=group).insert()
		page.copy_specification_from_item_group()
		self.assertIn(("Wood", "Oak"), [(row.label, row.description) for row in page.website_specifications])

	def test_the_type_reads_no_field_an_item_may_not_have(self):
		read = {f.fieldname: f.fetch_from for f in frappe.get_meta("Website Item").fields if f.fetch_from}
		self.assertFalse([field for field in CONDITION_FIELDS if field in read])

	def test_the_condition_is_the_items_where_it_says_one(self):
		page = make_page(self.item, item_condition="New")
		with (
			patch.object(
				type(frappe.get_meta("Item")), "has_field", side_effect=CONDITION_FIELDS.__contains__
			),
			patch.object(
				frappe.db, "get_value", return_value=frappe._dict(item_condition="Refurbished")
			) as read,
		):
			page.take_the_condition_of_the_item()
		self.assertEqual(page.item_condition, "Refurbished")
		self.assertEqual(read.call_args.args, ("Item", self.item, list(CONDITION_FIELDS)))

	def test_where_the_item_says_none_the_website_item_keeps_its_own(self):
		page = make_page(self.item, item_condition="Refurbished")
		with patch.object(type(frappe.get_meta("Item")), "has_field", return_value=False):
			page.take_the_condition_of_the_item()
		self.assertEqual(page.item_condition, "Refurbished")

	def test_a_shop_switched_off_takes_no_order(self):
		settings = frappe.get_doc("Webshop Settings")
		self.assertIs(type(settings), WebshopSettings)
		settings.update(
			{"enabled": 0, "enable_checkout": 1, "enable_checkout_page": 1, "enable_guest_cart": 1}
		)
		settings.switch_off_what_depends_on_it()
		self.assertEqual(
			(settings.enable_checkout, settings.enable_checkout_page, settings.enable_guest_cart), (0, 0, 0)
		)

	def test_a_stock_source_is_listed_once(self):
		settings = frappe.get_doc("Webshop Settings")
		warehouse = frappe.db.get_value("Warehouse", {"is_group": 0})
		settings.enable_multi_warehouse = 1
		settings.set("warehouse_sources", [{"warehouse": warehouse}, {"warehouse": warehouse}])
		with self.assertRaisesRegex(frappe.ValidationError, "#2"):
			settings.validate_multi_warehouse()


class TestWhatASleepingCommeraHides(IntegrationTestCase):
	"""The theme hides from the desk all that a trade switched off declares."""

	def get_modules(self, *apps) -> list[str]:
		with patch.object(frappe, "get_installed_apps", return_value=["frappe", "erpnext", "commera", *apps]):
			[declared] = neoffice_footprint.footprint()
		return declared["owns"]["modules"]

	def test_the_products_the_webshop_sells_stay_on_the_desk(self):
		self.assertNotIn(MODULE, self.get_modules("webshop"))
		self.assertIn("Commera Ecommerce", self.get_modules("webshop"))

	def test_without_it_they_are_the_shops_alone(self):
		self.assertIn(MODULE, self.get_modules())


class TestTheFormKnowsWhetherTheItemIsOnline(IntegrationTestCase):
	def is_online(self, item: str) -> bool:
		doc = frappe.get_doc("Item", item)
		doc.run_method("onload")
		return doc.get("__onload")["is_online"]

	def test_only_a_published_website_item_says_so(self):
		item = make_item()
		self.assertFalse(self.is_online(item))
		page = make_page(item).insert()
		self.assertFalse(self.is_online(item))
		page.db_set("published", 1)
		self.assertTrue(self.is_online(item))

	def test_the_method_is_the_one_the_form_calls(self):
		self.assertIn(
			"commera.webshop_catalog.put_online.tell_the_form",
			frappe.get_hooks("doc_events")["Item"]["onload"],
		)
		self.assertTrue(callable(put_online.tell_the_form))
