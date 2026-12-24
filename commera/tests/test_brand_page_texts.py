# //// Neoffice — added file (no upstream equivalent)
"""The logo, the text and the Google texts of a brand: written by the shop's admin alone, read by a visitor on the brand's page."""

from unittest.mock import patch

import frappe

from commera.api.admin import brand_page
from commera.api.admin.brand_page import get_brand_page, save_brand_page
from commera.tests import test_category_page_texts as texts
from commera.tests.test_order_access import make_staff_user
from commera.webshop_catalog import listing

BRAND = "ZZ Brand & Co"


class TestABrandHasItsPage(texts.TextsCase):
	def setUp(self):
		super().setUp()
		frappe.get_doc({"doctype": "Brand", "brand": BRAND}).insert(
			ignore_permissions=True, ignore_if_duplicate=True
		)

	def save_brand(self, **values):
		with self.set_user(self.merchant):
			return save_brand_page(BRAND, **values)

	def test_the_merchant_writes_and_the_visitor_reads(self):
		logo = self.upload()
		saved = self.save_brand(
			image=logo, text=texts.TEXT, seo_title="Brand tents", seo_description="Every tent."
		)
		with self.set_user(self.merchant):
			self.assertEqual(get_brand_page(BRAND), saved)
		self.assertEqual(
			(saved["title"], saved["image"], saved["text"], saved["seo_title"], saved["seo_description"]),
			(BRAND, logo, texts.TEXT, "Brand tents", "Every tent."),
		)
		with self.set_user("Guest"):
			page = listing.get_brand_page(BRAND)
		self.assertTrue(page["logo"])
		self.assertEqual(page["description"], " ".join(texts.TEXT.split()))
		self.assertEqual((page["seo_title"], page["seo_description"]), ("Brand tents", "Every tent."))

	def test_only_what_is_sent_is_written_and_an_empty_value_takes_it_away(self):
		logo = self.upload()
		self.save_brand(image=logo, text=texts.TEXT)
		self.assertEqual(self.save_brand(seo_title="Tents")["image"], logo)
		page = self.save_brand(image="", text="")
		self.assertEqual((page["image"], page["text"], page["seo_title"]), ("", "", "Tents"))

	def test_nobody_else_reads_or_writes_it(self):
		for user in (
			"Guest",
			texts.make_shopper(),
			make_staff_user("Commera User"),
			make_staff_user("Sales User"),
		):
			with self.subTest(user=user), self.set_user(user):
				self.assertRaises(frappe.PermissionError, get_brand_page, BRAND)
				self.assertRaises(frappe.PermissionError, save_brand_page, BRAND, text="Mine")
		self.assertFalse(frappe.db.get_value("Brand", BRAND, "description"))

	def test_it_has_an_address_once_one_of_its_products_is_online(self):
		for names, address in (([], ""), ([BRAND], "/products?brands=ZZ%20Brand%20%26%20Co")):
			with self.subTest(names=names), patch.object(brand_page, "get_filter_brands", return_value=names):
				with self.set_user(self.merchant):
					self.assertEqual(get_brand_page(BRAND)["address"], address)
