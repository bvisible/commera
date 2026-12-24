# //// Neoffice — added file (no upstream equivalent)
"""« Add product »: what the summary says of the items just taken from the ERP."""

from unittest.mock import patch

import frappe

from commera import erpnext_import
from commera.api.admin.imports import publish_imported_products
from commera.api.admin.taken_items import get_added_products
from commera.commera_ecommerce.doctype.commera_settings.commera_settings import create_configurator_log
from commera.erpnext_import import LOG_DOCTYPE
from commera.tests.test_product_onboarding import ProductOnboardingTestCase


class TestTakenItems(ProductOnboardingTestCase):
	def price(self, item_code, rate=48):
		frappe.get_doc(
			{
				"doctype": "Item Price",
				"item_code": item_code,
				"price_list": self.default_price_list,
				"price_list_rate": rate,
				"selling": 1,
			}
		).insert()

	def take(self, *item_codes):
		log = create_configurator_log()
		with patch.object(frappe.db, "commit"):
			erpnext_import.import_items(list(item_codes), log.name, import_id=f"taken-{self.suffix}")
		return log.name

	def test_each_product_says_whether_it_is_ready_and_what_it_lacks(self):
		priced, unpriced = self.make_plain_item(), self.make_plain_item()
		self.price(priced)

		products = {row["item_template"]: row for row in get_added_products(self.take(priced, unpriced))}

		self.assertEqual(set(products), {priced, unpriced})
		self.assertEqual(
			(products[priced]["price"], products[priced]["is_ready"], products[priced]["needs_price"]),
			(48, True, False),
		)
		self.assertEqual(
			(products[unpriced]["price"], products[unpriced]["is_ready"], products[unpriced]["needs_price"]),
			(None, False, True),
		)
		self.assertFalse(products[priced]["is_online"] or products[unpriced]["is_online"])

	def test_only_what_was_ready_goes_online(self):
		"""A product with one priced colour and one without is not ready: the window leaves it alone, whole."""
		priced = self.make_plain_item()
		self.price(priced)
		log = self.take(priced)
		for size_item in self.size_item_codes:
			self.price(size_item)
		unpriced_colour = self.make_style_attribute_variant({"L": self.make_size_item("L")})
		creation_log = frappe.get_doc(LOG_DOCTYPE, log)
		creation_log.append(
			"configurators",
			{"style_attribute_configurator": self.variant.configurator, "variants_created": 2},
		)
		creation_log.save(ignore_permissions=True)

		products = {row["item_template"]: row for row in get_added_products(log)}
		self.assertEqual(
			{name: (row["is_ready"], row["needs_price"]) for name, row in products.items()},
			{priced: (True, False), self.item_template: (False, True)},
		)

		publish_imported_products([name for name, row in products.items() if row["is_ready"]])

		online = {row["item_template"]: row["is_online"] for row in get_added_products(log)}
		self.assertEqual(online, {priced: True, self.item_template: False})
		for colour in (self.variant.name, unpriced_colour.name):
			self.assertFalse(frappe.db.get_value("Style Attribute Variant", colour, "is_published"))

	def test_a_shop_customer_reads_nothing(self):
		log = self.take(self.make_plain_item())
		frappe.set_user("Guest")
		self.addCleanup(frappe.set_user, "Administrator")

		with self.assertRaises(frappe.PermissionError):
			get_added_products(log)

	def test_an_unknown_import_is_refused(self):
		with self.assertRaises(frappe.DoesNotExistError):
			get_added_products("no-such-import")
