# //// Neoffice — added file (no upstream equivalent)

# What the webshop had and a Commera page had no place for: a merchant ranking, a text for each picture,
# and the shop's promises with its trust items. Each part has its own key; off, the page is upstream's.

from pathlib import Path

import frappe

from commera.sdk import catalog
from commera.tests.test_webshop_storefront_pages import render_section
from commera.tests.webshop_catalog_support import IsolatedOnboarding, keys_on
from commera.themes.commera_standard.pages.products import list as shop_page
from commera.utils import get_product_list
from commera.webshop_catalog.fields import install_fields
from commera.webshop_catalog.keys import KEYS

EXTRA_KEYS = ("ranking", "image_alt", "trust_items")


class ExtrasCase(IsolatedOnboarding):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		install_fields(*EXTRA_KEYS)
		frappe.db.commit()

	def setUp(self):
		super().setUp()
		frappe.local.lang = "en"
		frappe.db.set_value("Style Attribute Variant", self.variant.name, "is_published", 1)

	def get_product(self):
		return catalog.get_product(self.variant.route)


class TestRanking(ExtrasCase):
	def setUp(self):
		super().setUp()
		template = self.make_item_template()
		size_item = self.make_size_item("S", item_template=template)
		self.other = self.make_style_attribute_variant({"S": size_item}, item_template=template)
		frappe.db.set_value("Style Attribute Variant", self.other.name, "is_published", 1)
		self.names = sorted([self.variant.name, self.other.name])
		self.first, self.last = self.names

	def list_names(self, sort_by="default", *keys):
		with keys_on(*keys):
			return [card["name"] for card in get_product_list(product_list=self.names, sort_by=sort_by)]

	def test_with_the_key_off_the_order_is_by_name(self):
		frappe.db.set_value("Style Attribute Variant", self.last, "custom_ranking", 5)

		self.assertEqual(self.list_names(), self.names)

	def test_with_the_key_on_the_higher_ranking_comes_first(self):
		frappe.db.set_value("Style Attribute Variant", self.last, "custom_ranking", 5)
		frappe.db.set_value("Style Attribute Variant", self.first, "custom_ranking", 2)

		self.assertEqual(self.list_names("default", "ranking"), [self.last, self.first])

	def test_pages_with_no_ranking_keep_the_name_order_behind_the_ranked_ones(self):
		self.assertEqual(self.list_names("default", "ranking"), self.names)

	def test_a_sort_the_shopper_chose_is_left_alone(self):
		frappe.db.set_value("Style Attribute Variant", self.first, "display_name", "Zzz page")
		frappe.db.set_value("Style Attribute Variant", self.last, "display_name", "Aaa page")
		frappe.db.set_value("Style Attribute Variant", self.first, "custom_ranking", 9)

		self.assertEqual(self.list_names("default", "ranking"), [self.first, self.last])
		self.assertEqual(self.list_names("name", "ranking"), [self.last, self.first])


class TestRankingOnTheShopPage(ExtrasCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_value("Style Attribute Variant", self.variant.name, "custom_ranking", 1000)
		self.addCleanup(setattr, frappe.local, "form_dict", frappe.local.form_dict)
		frappe.local.form_dict = frappe._dict()

	def test_the_shop_page_lists_the_ranked_pages_first(self):
		with keys_on("ranking"):
			context = shop_page.get_context(frappe._dict())

		self.assertEqual(context.selected.sort_by, "default")
		self.assertEqual(context.listing["products"][0]["id"], self.variant.name)

	def test_with_the_key_off_the_shop_page_keeps_the_newest_first(self):
		context = shop_page.get_context(frappe._dict())

		self.assertEqual(context.selected.sort_by, "new_arrival")
		self.assertNotIn("default", dict(context.sort_options))


class TestImageAlt(ExtrasCase):
	def setUp(self):
		super().setUp()
		self.images = [self.make_file(), self.make_file()]
		self.variant.reload()
		self.variant.add_images(self.images)
		frappe.db.set_value(
			"Website Slideshow Item",
			{"parent": self.variant.name, "image": self.images[0]},
			"image_alt",
			"A red chair seen from the front",
		)
		frappe.clear_document_cache("Style Attribute Variant", self.variant.name)

	def test_the_texts_follow_the_pictures_when_the_key_is_on(self):
		with keys_on("image_alt"):
			product = self.get_product()

		self.assertEqual(product["image_alts"], ["A red chair seen from the front", ""])

	def test_with_the_key_off_there_are_none(self):
		self.assertNotIn("image_alts", self.get_product())

	def test_the_page_uses_the_text_of_a_picture_and_the_title_for_the_others(self):
		with keys_on("image_alt"):
			product = self.get_product()
			html = render_section(product)

		self.assertIn('alt="A red chair seen from the front"', html)
		self.assertIn(f'alt="{product["title"]}"', html)

	def test_a_page_whose_pictures_have_no_text_adds_nothing(self):
		frappe.db.set_value("Website Slideshow Item", {"parent": self.variant.name}, "image_alt", None)
		frappe.clear_document_cache("Style Attribute Variant", self.variant.name)

		with keys_on("image_alt"):
			self.assertNotIn("image_alts", self.get_product())


class TestTrust(ExtrasCase):
	def setUp(self):
		super().setUp()
		settings = frappe.get_doc("Commera Settings")
		settings.custom_delivery_delay = "2 to 4 working days"
		settings.custom_return_days = 30
		settings.custom_promise_note = "Free shipping from 100"
		settings.append("custom_trust_items", {"label": "Secure payment", "icon": "Lock"})
		settings.append("custom_trust_items", {"label": "Made in the shop", "icon": "Store"})
		settings.save()
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def test_the_promises_and_the_items_are_on_the_product_when_the_key_is_on(self):
		with keys_on("trust_items"):
			trust = self.get_product()["trust"]

		self.assertEqual(trust["delivery_delay"], "2 to 4 working days")
		self.assertEqual(trust["return_days"], 30)
		self.assertEqual(trust["note"], "Free shipping from 100")
		self.assertEqual(
			trust["items"],
			[{"label": "Secure payment", "icon": "check"}, {"label": "Made in the shop", "icon": "store"}],
		)

	def test_promises_with_no_trust_item_keep_the_product_page(self):
		settings = frappe.get_doc("Commera Settings")
		settings.set("custom_trust_items", [])
		settings.save()
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

		with keys_on("trust_items"):
			html = render_section(self.get_product())

		self.assertIn("2 to 4 working days", html)
		self.assertIn("Free shipping from 100", html)

	def test_with_the_key_off_there_is_none(self):
		self.assertNotIn("trust", self.get_product())

	def test_a_shop_that_set_nothing_adds_nothing(self):
		settings = frappe.get_doc("Commera Settings")
		settings.custom_delivery_delay = None
		settings.custom_return_days = 0
		settings.custom_promise_note = None
		settings.set("custom_trust_items", [])
		settings.save()
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

		with keys_on("trust_items"):
			self.assertNotIn("trust", self.get_product())

	def test_the_page_shows_them_under_the_buttons(self):
		with keys_on("trust_items"):
			html = render_section(self.get_product())

		for text in (
			"2 to 4 working days",
			"Returns within 30 days",
			"Free shipping from 100",
			"Secure payment",
		):
			self.assertIn(text, html)

	def test_the_shops_texts_are_shown_as_text(self):
		settings = frappe.get_doc("Commera Settings")
		settings.custom_delivery_delay = 'D "1"'
		settings.custom_promise_note = 'N "2"'
		settings.set("custom_trust_items", [{"label": 'L "3"', "icon": "Lock"}])
		settings.save()
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

		with keys_on("trust_items"):
			html = render_section(self.get_product())

		for text in ("D &#34;1&#34;", "N &#34;2&#34;", "L &#34;3&#34;"):
			self.assertIn(text, html)

	def test_a_negative_return_period_is_refused(self):
		settings = frappe.get_doc("Commera Settings")
		settings.custom_return_days = -5

		with self.assertRaises(frappe.ValidationError):
			settings.save()

	def test_with_the_key_off_the_page_shows_none_of_it(self):
		html = render_section(self.get_product())

		self.assertNotIn("Secure payment", html)
		self.assertNotIn("working days", html)


class TestKeys(ExtrasCase):
	def test_every_declared_key_switches_something(self):
		package = Path(frappe.get_app_path("commera"))
		sources = [
			path.read_text(encoding="utf-8")
			for path in package.rglob("*.py")
			if path.name != "keys.py" and "tests" not in path.parts
		]
		readers = "".join(
			source for source in sources if "webshop_catalog" in source or "keys.is_on" in source
		)

		self.assertEqual([name for name in KEYS if f'"{name}"' not in readers], [])
