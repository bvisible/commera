# //// Neoffice — added file (no upstream equivalent)

# M0 of the webshop migration: the read-only report of what a webshop holds and what blocks a product.
# A published Website Item is one with published = 1 and sold = 0.

import re
from unittest.mock import patch

import frappe

from commera.tests import webshop_stand_ins
from commera.tests.webshop_catalog_support import IsolatedOnboarding
from commera.webshop_catalog import preflight
from commera.webshop_catalog.preflight import get_preflight_report, is_webshop_installed, render_report

WRITE_STATEMENT = re.compile(r"^\s*(insert|update|delete|replace|alter|create|drop|truncate|rename)\b", re.I)


class PreflightTestCase(IsolatedOnboarding):
	def setUp(self):
		super().setUp()
		# A site with a real shop holds many published items: the test reads only the ones it made.
		self.own_website_items = []
		all_published = preflight.get_published_website_items
		patcher = patch.object(
			preflight,
			"get_published_website_items",
			lambda: [row for row in all_published() if row.name in self.own_website_items],
		)
		patcher.start()
		self.addCleanup(patcher.stop)

	def make_website_item(self, item_code, **fields):
		website_item = frappe.get_doc(
			{"doctype": "Website Item", "item_code": item_code, "web_item_name": item_code, **fields}
		).insert(ignore_permissions=True)
		self.own_website_items.append(website_item.name)
		return website_item

	def make_attribute(self, label):
		attribute = frappe.new_doc("Item Attribute")
		attribute.attribute_name = f"Preflight {label} {self.suffix}"
		for value in ("A", "B"):
			attribute.append("item_attribute_values", {"attribute_value": value, "abbr": value})
		attribute.insert()
		return attribute.name

	def make_template(self, attributes=None, **item_fields):
		"""A template Item with one variant Item per value of its first attribute, all with a public price."""
		attributes = attributes or [self.make_attribute("Size")]
		item = frappe.new_doc("Item")
		item.item_code = f"PRE-TPL-{frappe.generate_hash(length=8).upper()}"
		item.item_name = item.item_code
		item.item_group = self.item_group
		item.stock_uom = "Nos"
		item.has_variants = 1
		item.variant_based_on = "Item Attribute"
		for attribute in attributes:
			item.append("attributes", {"attribute": attribute})
		item.update(item_fields)
		item.insert()
		variants = [self.make_size_item_of(item.name, attributes[0], value) for value in ("A", "B")]
		return item.name, variants

	def make_size_item_of(self, template, attribute, value):
		from erpnext.controllers.item_variant import create_variant

		variant = create_variant(template, {attribute: value})
		variant.insert()
		self.make_price(variant.name, 10)
		return variant.name

	def make_price(self, item_code, rate):
		price = frappe.get_doc(
			{
				"doctype": "Item Price",
				"item_code": item_code,
				"price_list": self.sale_price_list,
				"price_list_rate": rate,
				"selling": 1,
			}
		)
		# ERPNext refuses a price on a template, but a shop imported from a spreadsheet can hold one.
		price.flags.ignore_validate = True
		price.insert()

	def make_priced_plain_item(self, **item_fields):
		item_code = self.make_plain_item()
		if item_fields:
			frappe.db.set_value("Item", item_code, item_fields)
		self.make_price(item_code, 25)
		return item_code

	def publish_template(self, template, variants):
		self.make_website_item(template, published=1)
		for variant in variants:
			self.make_website_item(variant, published=1)

	def get_blocked(self, report, code):
		return sorted(
			entry["product"] for entry in report["blockers"].get(code, {"products": []})["products"]
		)


class StandInTestCase(PreflightTestCase):
	"""Runs on the webshop's doctypes as stand-ins when the site has none, on the real ones when it has."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.created_stand_ins = webshop_stand_ins.ensure()

	@classmethod
	def tearDownClass(cls):
		super().tearDownClass()
		webshop_stand_ins.drop(cls.created_stand_ins)


class TestPreflightCounts(StandInTestCase):
	def test_published_items_are_grouped_under_their_template(self):
		template, variants = self.make_template()
		self.publish_template(template, variants)
		plain = self.make_priced_plain_item()
		self.make_website_item(plain, published=1)

		report = get_preflight_report()

		self.assertTrue(report["webshop_installed"])
		self.assertEqual(report["published_items"], 4)
		self.assertEqual(report["products"]["total"], 2)
		self.assertEqual(report["products"]["with_variants"], 1)
		self.assertEqual(report["products"]["simple"], 1)
		self.assertEqual(report["products"]["sizes"], 3)
		group = next(entry for entry in report["groups"] if entry["product"] == template)
		self.assertEqual(sorted(group["item_codes"]), sorted(variants))

	def test_an_unpublished_or_sold_item_is_not_counted(self):
		if not frappe.get_meta("Website Item").has_field("sold"):
			self.skipTest("This site's Website Item has no sold field")
		published = self.make_priced_plain_item()
		unpublished = self.make_priced_plain_item()
		sold = self.make_priced_plain_item()
		self.make_website_item(published, published=1)
		self.make_website_item(unpublished, published=0)
		sold_listing = self.make_website_item(sold, published=1)
		# The webshop works `sold` out itself on save: written after it, as a sale does.
		frappe.db.set_value("Website Item", sold_listing.name, "sold", 1)

		report = get_preflight_report()

		self.assertEqual(report["published_items"], 1)
		self.assertEqual([entry["product"] for entry in report["groups"]], [published])

	def test_a_variant_published_alone_still_counts_under_its_template(self):
		template, variants = self.make_template()
		self.make_website_item(variants[0], published=1)

		report = get_preflight_report()

		self.assertEqual(report["products"]["total"], 1)
		self.assertEqual(report["groups"][0]["product"], template)
		self.assertEqual(report["groups"][0]["item_codes"], [variants[0]])

	def test_a_template_counts_its_colour_pages(self):
		colour = self.make_attribute("Colour")
		template, variants = self.make_template(attributes=[colour])
		self.publish_template(template, variants)

		report = get_preflight_report()

		# Two variants with two values of the one attribute: two options, so two colour pages.
		self.assertEqual(report["products"]["pages"], 2)

	def test_a_site_with_no_published_item_reports_zero(self):
		report = get_preflight_report()

		self.assertEqual(report["published_items"], 0)
		self.assertEqual(report["groups"], [])
		self.assertEqual(report["blocked_products"], 0)


class TestPreflightBlockers(StandInTestCase):
	def test_a_size_without_a_public_price_blocks_its_product(self):
		template, variants = self.make_template()
		frappe.db.delete("Item Price", {"item_code": variants[1]})
		self.publish_template(template, variants)

		report = get_preflight_report()

		self.assertEqual(self.get_blocked(report, "no_public_price"), [template])
		blocked = report["blockers"]["no_public_price"]["products"][0]
		self.assertEqual(blocked["item_codes"], [variants[1]])

	def test_a_zero_price_is_no_price(self):
		item_code = self.make_priced_plain_item()
		frappe.db.set_value("Item Price", {"item_code": item_code}, "price_list_rate", 0)
		self.make_website_item(item_code, published=1)

		self.assertEqual(self.get_blocked(get_preflight_report(), "no_public_price"), [item_code])

	def test_a_price_for_one_customer_only_is_no_public_price(self):
		item_code = self.make_priced_plain_item()
		frappe.db.set_value("Item Price", {"item_code": item_code}, "customer", "ZZ Preflight Customer")
		self.make_website_item(item_code, published=1)

		self.assertEqual(self.get_blocked(get_preflight_report(), "no_public_price"), [item_code])

	def test_a_template_priced_on_its_own_row_has_a_price_for_every_size(self):
		template, variants = self.make_template()
		frappe.db.delete("Item Price", {"item_code": ["in", variants]})
		self.make_price(template, 40)
		self.publish_template(template, variants)

		self.assertEqual(self.get_blocked(get_preflight_report(), "no_public_price"), [])

	def test_variants_based_on_manufacturers_block(self):
		template, variants = self.make_template()
		frappe.db.set_value("Item", template, "variant_based_on", "Manufacturer")
		self.publish_template(template, variants)

		self.assertEqual(self.get_blocked(get_preflight_report(), "manufacturer_variants"), [template])

	def test_more_than_three_attributes_block(self):
		attributes = [self.make_attribute(label) for label in ("One", "Two", "Three", "Four")]
		template, variants = self.make_template(attributes=attributes)
		self.publish_template(template, variants)
		three = [self.make_attribute(label) for label in ("Five", "Six", "Seven")]
		other, other_variants = self.make_template(attributes=three)
		self.publish_template(other, other_variants)

		report = get_preflight_report()

		self.assertEqual(self.get_blocked(report, "too_many_attributes"), [template])
		self.assertEqual(report["blockers"]["too_many_attributes"]["products"][0]["detail"], 4)

	def test_a_disabled_item_or_one_not_for_sale_blocks(self):
		disabled = self.make_priced_plain_item(disabled=1)
		not_sold = self.make_priced_plain_item(is_sales_item=0)
		fine = self.make_priced_plain_item()
		for item_code in (disabled, not_sold, fine):
			self.make_website_item(item_code, published=1)

		self.assertEqual(
			self.get_blocked(get_preflight_report(), "not_for_sale"), sorted([disabled, not_sold])
		)

	def test_a_disabled_template_blocks_its_whole_product(self):
		template, variants = self.make_template()
		frappe.db.set_value("Item", template, "disabled", 1)
		self.publish_template(template, variants)

		self.assertEqual(self.get_blocked(get_preflight_report(), "not_for_sale"), [template])

	def test_only_a_condition_the_shop_cannot_show_blocks(self):
		conditions = {"Second-hand": None, "Refurbished": None, "New": None, "Damaged": None}
		for condition in conditions:
			conditions[condition] = self.make_priced_plain_item()
			website_item = self.make_website_item(conditions[condition], published=1)
			# Written straight: the type refuses a condition its list no longer offers, an old row can hold one.
			website_item.db_set("item_condition", condition)
			# A site whose Website Item takes the condition from the Item has it from there.
			if frappe.get_meta("Item").has_field("item_condition"):
				frappe.db.set_value("Item", conditions[condition], "item_condition", condition)
		unset = self.make_priced_plain_item()
		self.make_website_item(unset, published=1)

		self.assertEqual(self.get_blocked(get_preflight_report(), "not_new"), [conditions["Damaged"]])

	def test_a_gift_card_moves_like_any_product(self):
		card = self.make_priced_plain_item()
		self.make_website_item(card, published=1, is_gift_card=1)

		report = get_preflight_report()

		self.assertEqual((report["blockers"].get("gift_card"), report["ready_products"]), (None, 1))

	def test_a_product_with_several_blockers_is_blocked_once(self):
		item_code = self.make_priced_plain_item(disabled=1)
		self.make_website_item(item_code, published=1, is_gift_card=1)

		report = get_preflight_report()

		self.assertEqual(report["blocked_products"], 1)
		self.assertEqual(report["ready_products"], 0)
		self.assertEqual(self.get_blocked(report, "not_for_sale"), [item_code])

	def test_ready_products_are_the_ones_nothing_blocks(self):
		fine = self.make_priced_plain_item()
		blocked = self.make_priced_plain_item(disabled=1)
		self.make_website_item(fine, published=1)
		self.make_website_item(blocked, published=1)

		report = get_preflight_report()

		self.assertEqual(report["products"]["total"], 2)
		self.assertEqual(report["ready_products"], 1)
		self.assertEqual(report["blocked_products"], 1)


class TestPreflightWarningsAndContents(StandInTestCase):
	def test_a_product_bundle_is_a_warning_not_a_blocker(self):
		item_code = self.make_priced_plain_item(is_stock_item=0)
		frappe.get_doc(
			{
				"doctype": "Product Bundle",
				"new_item_code": item_code,
				"items": [{"item_code": self.size_item_codes[0], "qty": 1}],
			}
		).insert()
		self.make_website_item(item_code, published=1)

		report = get_preflight_report()

		self.assertEqual(
			[entry["product"] for entry in report["warnings"]["bundle"]["products"]], [item_code]
		)
		self.assertEqual(report["ready_products"], 1)

	def test_a_warehouse_other_than_the_shops_is_a_warning(self):
		other = frappe.db.get_value("Warehouse", {"is_group": 0, "name": ["!=", self.warehouse]}, "name")
		if not other:
			self.skipTest("this site has a single leaf warehouse")
		item_code = self.make_priced_plain_item()
		self.make_website_item(item_code, published=1, website_warehouse=other)

		report = get_preflight_report()

		self.assertEqual(
			[entry["product"] for entry in report["warnings"]["other_warehouse"]["products"]], [item_code]
		)

	def test_a_group_warehouse_is_a_warning(self):
		group = frappe.db.get_value("Warehouse", {"is_group": 1}, "name")
		if not group:
			self.skipTest("this site has no group warehouse")
		item_code = self.make_priced_plain_item()
		self.make_website_item(item_code, published=1, website_warehouse=group)

		report = get_preflight_report()

		self.assertEqual(
			[entry["product"] for entry in report["warnings"]["group_warehouse"]["products"]], [item_code]
		)

	def test_the_contents_without_a_place_are_counted(self):
		item_code = self.make_priced_plain_item()
		self.make_website_item(
			item_code,
			published=1,
			ranking=3,
			short_description="short",
			web_long_description="long",
			videos=[{"source": "YouTube", "url": "https://www.youtube.com/watch?v=abc"}],
			tabs=[{"label": "Care", "content": "Wash cold"}, {"label": "Fit", "content": "Slim"}],
			offers=[{"offer_title": "Free returns"}],
			website_specifications=[{"label": "Weight", "description": "2 kg"}],
		)
		plain = self.make_priced_plain_item()
		self.make_website_item(plain, published=1)

		contents = get_preflight_report()["contents"]

		self.assertEqual(contents["videos"], 1)
		self.assertEqual(contents["tabs"], 1)
		self.assertEqual(contents["offers"], 1)
		self.assertEqual(contents["specifications"], 1)
		self.assertEqual(contents["ranking"], 1)
		self.assertEqual(contents["short_description"], 1)
		self.assertEqual(contents["long_description"], 1)

	def test_a_default_image_focus_is_not_a_content(self):
		centred, moved = self.make_priced_plain_item(), self.make_priced_plain_item()
		self.make_website_item(centred, published=1, image_focus="Center")
		self.make_website_item(moved, published=1, image_focus="Top")

		self.assertEqual(get_preflight_report()["contents"]["image_focus"], 1)


class TestPreflightPayments(StandInTestCase):
	def test_a_way_to_pay_commera_does_not_have_is_named_to_replace(self):
		ways = (("ZZ Braintree account", "Braintree ZZ"), ("ZZ Card account", "Stripe ZZ"))
		for name, gateway in ways:
			values = {"doctype": "Payment Gateway Account", "name": name, "payment_gateway": gateway}
			frappe.get_doc(values).db_insert()
		webshop = frappe.get_doc("Webshop Settings")
		webshop.set("payment_methods", [])
		for name, _gateway in ways:
			webshop.append("payment_methods", {"payment_gateway_account": name})
		webshop.flags.ignore_links = True
		webshop.save()

		self.assertEqual(get_preflight_report()["payment_methods_not_carried"], ["Braintree ZZ"])

	def test_paypal_comes_over_without_its_keys_and_the_report_says_so(self):
		values = {
			"doctype": "Payment Gateway Account",
			"name": "ZZ PayPal account",
			"payment_gateway": "PayPal ZZ",
		}
		frappe.get_doc(values).db_insert()
		webshop = frappe.get_doc("Webshop Settings")
		webshop.set("payment_methods", [])
		webshop.append("payment_methods", {"payment_gateway_account": "ZZ PayPal account"})
		webshop.flags.ignore_links = True
		webshop.save()

		report = get_preflight_report()

		self.assertEqual(report["payment_methods_not_carried"], [])
		self.assertEqual(report["payment_keys_to_enter"], ["paypal"])
		self.assertIn("paypal", render_report(report))

	def test_stripe_without_keys_is_named_and_with_keys_is_not(self):
		for secret, expected in (("", ["stripe"]), ("sk_test_ZZ_preflight_value", [])):
			frappe.db.delete("Stripe Settings")
			values = {"doctype": "Stripe Settings", "gateway_name": "ZZ Preflight account"}
			frappe.get_doc(
				{**values, "publishable_key": "pk_test_ZZ_preflight_value", "secret_key": secret}
			).insert(ignore_permissions=True, ignore_mandatory=True)
			if not frappe.db.exists("Payment Gateway Account", "ZZ Stripe account"):
				account = {
					"doctype": "Payment Gateway Account",
					"name": "ZZ Stripe account",
					"payment_gateway": "Stripe ZZ",
				}
				frappe.get_doc(account).db_insert()
			if not frappe.db.exists("Payment Gateway", "Stripe ZZ"):
				frappe.get_doc(
					{
						"doctype": "Payment Gateway",
						"name": "Stripe ZZ",
						"gateway_settings": "Stripe Settings",
						"gateway_controller": "ZZ Preflight account",
					}
				).db_insert()
			webshop = frappe.get_doc("Webshop Settings")
			webshop.set("payment_methods", [])
			webshop.append("payment_methods", {"payment_gateway_account": "ZZ Stripe account"})
			webshop.flags.ignore_links = True
			webshop.save()

			with self.subTest(secret=bool(secret)):
				self.assertEqual(get_preflight_report()["payment_keys_to_enter"], expected)


class TestPreflightIsReadOnly(StandInTestCase):
	def test_the_report_runs_no_write_statement(self):
		template, variants = self.make_template()
		self.publish_template(template, variants)
		self.make_website_item(self.make_priced_plain_item(), published=1, is_gift_card=1)

		statements = []
		original = frappe.db.sql

		def watch(query, *args, **kwargs):
			statements.append(str(query))
			return original(query, *args, **kwargs)

		frappe.db.sql = watch
		try:
			get_preflight_report()
			render_report(get_preflight_report())
		finally:
			del frappe.db.sql

		self.assertTrue(statements, "the report read nothing")
		self.assertEqual([statement for statement in statements if WRITE_STATEMENT.match(statement)], [])

	def test_the_report_leaves_every_commera_table_as_it_was(self):
		template, variants = self.make_template()
		self.publish_template(template, variants)
		doctypes = ("Style Attribute Configurator", "Style Attribute Variant", "Commera Collection", "Item")
		before = {doctype: frappe.db.count(doctype) for doctype in doctypes}
		settings_before = frappe.db.get_singles_dict("Commera Settings")

		get_preflight_report()

		self.assertEqual({doctype: frappe.db.count(doctype) for doctype in doctypes}, before)
		self.assertEqual(frappe.db.get_singles_dict("Commera Settings"), settings_before)


class TestPreflightRender(StandInTestCase):
	def test_the_text_report_names_every_count_and_every_blocker_found(self):
		template, variants = self.make_template()
		self.publish_template(template, variants)
		disabled = self.make_priced_plain_item(disabled=1)
		self.make_website_item(disabled, published=1)

		text = render_report(get_preflight_report())

		self.assertIn("4 published items", text)
		self.assertIn("2 products", text)
		self.assertIn("not_for_sale", text)
		self.assertIn(disabled, text)
		self.assertNotIn("manufacturer_variants", text)


class TestPreflightWithoutTheWebshop(PreflightTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.has_webshop = frappe.db.exists("DocType", "Website Item")

	def test_a_site_that_never_had_the_webshop_says_so_and_counts_nothing(self):
		if self.has_webshop:
			self.skipTest("this site runs the webshop")

		report = get_preflight_report()

		self.assertFalse(report["webshop_installed"])
		self.assertFalse(is_webshop_installed())
		self.assertEqual(report["published_items"], 0)
		self.assertIn("no webshop", render_report(report).lower())
