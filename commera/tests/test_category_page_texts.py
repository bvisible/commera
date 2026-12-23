# //// Neoffice — added file (no upstream equivalent)
"""The picture, the text and the Google texts of a category: written by the merchant (Commera Admin), read by a visitor."""

import re

import frappe
from frappe.tests import IntegrationTestCase

from commera.api.admin.category_page import get_category_page, save_category_page
from commera.sdk import catalog
from commera.tests import test_category_pages
from commera.tests.test_admin_product_media import DOT
from commera.tests.test_order_access import make_staff_user
from commera.tests.test_order_access import make_website_user as make_shopper
from commera.webshop_catalog import category_texts

TEXT = "Tents for a week-end or a season.\n\nAsk us for the size."


class TextsCase(test_category_pages.CategoryCase):
	shop_page = test_category_pages.TestShopPage.shop_page

	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.set_user, "Administrator")
		self.merchant = make_staff_user("Commera Admin")

	def upload(self, private=0):
		file = frappe.get_doc(
			{
				"doctype": "File",
				"file_name": f"category-{frappe.generate_hash(length=8)}.png",
				"content": DOT + frappe.generate_hash(length=8).encode(),
				"is_private": private,
			}
		).insert(ignore_permissions=True)
		self.addCleanup(frappe.delete_doc, "File", file.name, ignore_permissions=True, force=True)
		return file.file_url

	def save(self, category, **values):
		with self.set_user(self.merchant):
			answer = save_category_page(category, **values)
		self.refresh()
		return answer


class TestMerchantWrites(TextsCase):
	def test_what_is_saved_is_read_back(self):
		image = self.upload()
		self.save(
			self.tents, image=image, text=TEXT, seo_title="Tents to hire", seo_description="Hire a tent."
		)
		with self.set_user(self.merchant):
			page = get_category_page(self.tents)

		self.assertEqual(
			(page["image"], page["text"], page["seo_title"], page["seo_description"]),
			(image, TEXT, "Tents to hire", "Hire a tent."),
		)
		self.assertFalse(page["is_formatted"])
		self.assertTrue(page["can_write"])
		self.assertEqual(page["address"], f"/products?category={self.handle_of(self.tents)}")

	def test_only_what_is_sent_is_written_and_an_empty_value_takes_it_away(self):
		image = self.upload()
		self.save(self.tents, image=image, text=TEXT)
		self.assertEqual(self.save(self.tents, seo_title="Tents")["image"], image)

		page = self.save(self.tents, image="", text="")
		self.assertEqual((page["image"], page["text"], page["seo_title"]), ("", "", "Tents"))

	def test_a_formatted_text_is_said_so_and_stays_formatted(self):
		page = self.save(self.tents, html="<h2>Tents</h2><p>For <strong>rain</strong>.</p>")

		self.assertTrue(page["is_formatted"])
		self.assertIn("<strong>rain</strong>", page["html"])

	def test_a_text_that_looks_like_a_tag_is_words(self):
		page = self.save(self.tents, text="Beds < 90 cm & more <b>")

		self.assertEqual(page["text"], "Beds < 90 cm & more <b>")

	def test_the_words_for_google_are_plain_whatever_was_typed(self):
		page = self.save(
			self.tents, seo_title="Tents <b>bold</b> & more", seo_description="Rain & sun <i>x</i>\nall year"
		)
		self.assertEqual(
			(page["seo_title"], page["seo_description"]), ("Tents bold & more", "Rain & sun x\nall year")
		)

		html = self.shop_page(category=self.handle_of(self.tents))
		self.assertIn("<title>Tents bold &amp; more | ", html)
		self.assertNotIn("&amp;amp;", html)

	def test_words_for_google_kept_escaped_by_the_old_shop_read_as_words(self):
		frappe.db.set_value("Item Group", self.tents, "seo_title", "Tents &amp; more")
		with self.set_user(self.merchant):
			self.assertEqual(get_category_page(self.tents)["seo_title"], "Tents & more")

	def test_a_private_or_unknown_picture_is_refused(self):
		for image in (self.upload(private=1), "/files/no-such-picture.png"):
			with self.assertRaises(frappe.ValidationError):
				self.save(self.tents, image=image)

	def test_the_root_has_no_page(self):
		with self.assertRaisesRegex(frappe.ValidationError, "no page"):
			self.save(self.get_root_group(), text=TEXT)

	def test_a_shopper_and_a_visitor_are_refused(self):
		for user in (make_shopper(), "Guest"):
			with self.set_user(user):
				for call in (get_category_page, save_category_page):
					with self.assertRaises(frappe.PermissionError):
						call(self.tents)


class TestVisitorReads(TextsCase):
	def test_the_page_shows_the_picture_and_the_text(self):
		image = self.upload()
		self.save(self.tents, image=image, text=TEXT)
		html = self.shop_page(category=self.handle_of(self.tents))

		self.assertIn("<p>Tents for a week-end or a season.</p>", html)
		self.assertRegex(
			html, rf'<img src="[^"]*{re.escape(image.rsplit("/", 1)[1])}[^"]*"[^>]*fetchpriority="high"'
		)

	def test_a_parent_category_shows_them_too(self):
		self.save(self.parent, image=self.upload(), text=TEXT)
		collection = catalog.get_collection(self.handle_of(self.parent))

		self.assertTrue(collection["banner"])
		self.assertEqual(collection["description"], TEXT)

	def test_a_category_with_neither_stays_as_it_was(self):
		collection = catalog.get_collection(self.handle_of(self.tents))

		self.assertNotIn("banner", collection)
		self.assertNotIn("description_html", collection)
		self.assertNotIn('fetchpriority="high"', self.shop_page(category=self.handle_of(self.tents)))

	def test_google_reads_the_merchants_words_with_the_name_of_the_shop(self):
		self.save(self.tents, seo_title="Tents to hire", seo_description="Hire a tent near you.")
		html = self.shop_page(category=self.handle_of(self.tents))

		self.assertRegex(html, r"<title>\s*Tents to hire \| [^<]+</title>")
		self.assertIn('content="Hire a tent near you."', html)

	def test_without_a_description_google_reads_the_text(self):
		self.save(self.tents, text=TEXT)

		self.assertIn(
			'content="Tents for a week-end or a season. Ask us for the size."',
			self.shop_page(category=self.handle_of(self.tents)),
		)

	def test_the_picture_of_a_category_below_is_on_its_parents_page(self):
		image = self.upload()
		without = self.shop_page(category=self.handle_of(self.parent))
		self.save(self.tents, image=image)
		html = self.shop_page(category=self.handle_of(self.parent))

		self.assertNotIn(image.rsplit("/", 1)[1], without)
		self.assertIn(image.rsplit("/", 1)[1], html)

	def test_a_script_written_straight_to_the_database_never_runs(self):
		frappe.db.set_value("Item Group", self.tents, "description", "<p>Hi</p><script>alert('zz')</script>")
		self.refresh()

		html = self.shop_page(category=self.handle_of(self.tents))
		self.assertIn("<p>Hi</p>", html)
		self.assertNotIn("alert('zz')", html)

	def test_a_private_picture_of_the_old_shop_is_not_drawn(self):
		frappe.db.set_value("Item Group", self.tents, "image", "/private/files/tent.png")
		self.refresh()

		self.assertNotIn("banner", catalog.get_collection(self.handle_of(self.tents)))


class TestText(IntegrationTestCase):
	def test_the_old_shops_editor_wrapper_is_no_formatting(self):
		html = '<div class="ql-editor read-mode"><p>One.</p><p>Two<br>three.</p></div>'

		self.assertFalse(category_texts.is_formatted(html))
		self.assertEqual(category_texts.to_text(html), "One.\n\nTwo\nthree.")
