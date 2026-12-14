# //// Neoffice — added file (no upstream equivalent): a second-hand unit is never announced as new.
from xml.etree import ElementTree

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields

from commera import seo
from commera.merchant_feed import GOOGLE_NAMESPACE, MerchantFeed, merchant_id
from commera.sdk import catalog
from commera.tests.test_market_card_prices import CardPriceTestCase
from commera.tests.test_webshop_storefront_pages import render_section

G = f"{{{GOOGLE_NAMESPACE}}}"
NEW = "https://schema.org/NewCondition"
USED = "https://schema.org/UsedCondition"
REFURBISHED = "https://schema.org/RefurbishedCondition"
# The field as the webshop made it: a migrated site keeps it.
WEBSHOP_FIELD = {
	"fieldname": "item_condition",
	"fieldtype": "Select",
	"label": "Condition",
	"options": "New\nRefurbished\nSecond-hand",
	"default": "New",
	"insert_after": "description",
}


class TestCondition(CardPriceTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		if not frappe.get_meta("Item").has_field("item_condition"):
			create_custom_fields({"Item": [WEBSHOP_FIELD]})
		frappe.db.commit()

	def unit(self, label, condition):
		name, item_codes = self.make_product(label, {"M": (80, 100), "L": (80, 100)})
		frappe.db.set_value("Item", item_codes["M"], "item_condition", condition)
		return name, item_codes

	def feed_conditions(self, item_codes):
		feed = ElementTree.fromstring(MerchantFeed().build())
		wanted = {merchant_id(code): size for size, code in item_codes.items()}
		return {
			wanted[item.findtext(f"{G}id")]: item.findtext(f"{G}condition")
			for item in feed.iter("item")
			if item.findtext(f"{G}id") in wanted
		}

	def json_ld(self, item_codes, sizes):
		variants = [
			{"sku": item_codes[size], "size": size, "title": size, "price": 80, "available": True}
			for size in sizes
		]
		return seo.build_product_json_ld(
			{"display_name": "Unit", "route": "unit"},
			{"item_code": item_codes[sizes[0]]},
			images=[],
			price=80,
			availability="InStock",
			currency="AED",
			variants=variants,
		)

	def test_the_google_feed_names_the_condition_of_each_unit(self):
		_name, used = self.unit("USED", "Second-hand")
		_name, refurbished = self.unit("REFURB", "Refurbished")

		self.assertEqual(self.feed_conditions(used), {"M": "used", "L": "new"})
		self.assertEqual(self.feed_conditions(refurbished), {"M": "refurbished", "L": "new"})

	def test_the_offer_of_a_used_unit_says_it_is_used(self):
		_name, item_codes = self.unit("LD", "Second-hand")

		self.assertEqual(self.json_ld(item_codes, ["M"])["offers"]["itemCondition"], USED)

	def test_each_size_of_a_product_names_its_own_condition(self):
		_name, item_codes = self.unit("LDSIZES", "Refurbished")

		group = self.json_ld(item_codes, ["M", "L"])

		self.assertEqual(
			[variant["offers"]["itemCondition"] for variant in group["hasVariant"]], [REFURBISHED, NEW]
		)

	def product(self, name):
		frappe.local.lang = "en"
		frappe.db.set_value("Style Attribute Variant", name, "is_published", 1)
		return catalog.get_product(frappe.db.get_value("Style Attribute Variant", name, "route"))

	def test_a_used_size_says_so_in_the_product_answer_and_a_new_one_says_nothing(self):
		name, _item_codes = self.unit("SHOWN", "Second-hand")

		conditions = {variant["size"]: variant.get("condition") for variant in self.product(name)["variants"]}

		self.assertEqual(conditions, {"M": "Second-hand", "L": None})

	def test_the_product_page_names_the_condition_and_a_new_product_has_no_such_line(self):
		used, _item_codes = self.unit("PAGE", "Refurbished")
		new, _item_codes = self.unit("PAGENEW", "New")

		self.assertIn('x-text="variant?.condition"', render_section(self.product(used)))
		self.assertNotIn("variant?.condition", render_section(self.product(new)))
