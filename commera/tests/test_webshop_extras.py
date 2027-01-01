# //// Neoffice — added file (no upstream equivalent)

# What the webshop had and a Commera page had no place for: a merchant ranking, a text for each picture,
# and the shop's promises with its trust items. A part the merchant left empty adds nothing to the page.

from unittest.mock import patch

import frappe

from commera import guest_gates
from commera.catalog import grid as utils
from commera.catalog.grid import get_product_list
from commera.localization import currency_signs
from commera.sdk import catalog
from commera.search import record_builder
from commera.storefront import product_listing
from commera.tests.test_webshop_storefront_pages import render_section
from commera.tests.webshop_catalog_support import IsolatedOnboarding
from commera.themes.commera_standard.pages.products import list as shop_page
from commera.webshop_catalog.fields import install_fields

EXTRA_PARTS = ("ranking", "image_alt", "trust_items")


class ExtrasCase(IsolatedOnboarding):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		install_fields(*EXTRA_PARTS)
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

	def list_names(self, sort_by="default"):
		return [card["name"] for card in get_product_list(product_list=self.names, sort_by=sort_by)]

	def test_the_higher_ranking_comes_first(self):
		frappe.db.set_value("Style Attribute Variant", self.last, "custom_ranking", 5)
		frappe.db.set_value("Style Attribute Variant", self.first, "custom_ranking", 2)

		self.assertEqual(self.list_names("default"), [self.last, self.first])

	def test_newest_is_the_date_a_page_was_made_not_of_its_last_save(self):
		frappe.db.set_value(
			"Style Attribute Variant", self.first, "creation", "2020-01-01 00:00:00", update_modified=False
		)
		frappe.db.set_value("Style Attribute Variant", self.first, "display_name", "Saved again")

		self.assertEqual(self.list_names("new_arrival"), [self.last, self.first])

	def test_the_search_index_dates_a_product_by_when_its_page_was_made(self):
		frappe.db.set_value(
			"Style Attribute Variant", self.first, "creation", "2020-01-01 00:00:00", update_modified=False
		)

		record = record_builder.build_product_search_records([self.first])[0]
		self.assertTrue(record["detail"]["modified"].startswith("2020-01-01"), record["detail"]["modified"])

	def test_pages_with_no_ranking_keep_the_name_order_behind_the_ranked_ones(self):
		self.assertEqual(self.list_names("default"), self.names)

	def test_a_sort_the_shopper_chose_is_left_alone(self):
		frappe.db.set_value("Style Attribute Variant", self.first, "display_name", "Zzz page")
		frappe.db.set_value("Style Attribute Variant", self.last, "display_name", "Aaa page")
		frappe.db.set_value("Style Attribute Variant", self.first, "custom_ranking", 9)

		self.assertEqual(self.list_names("default"), [self.first, self.last])
		self.assertEqual(self.list_names("name"), [self.last, self.first])


class TestRankingOnTheShopPage(ExtrasCase):
	def setUp(self):
		super().setUp()
		frappe.db.set_value("Style Attribute Variant", self.variant.name, "custom_ranking", 1000)
		self.addCleanup(setattr, frappe.local, "form_dict", frappe.local.form_dict)
		frappe.local.form_dict = frappe._dict()

	def test_the_shop_page_lists_the_ranked_pages_first(self):
		context = shop_page.get_context(frappe._dict())

		self.assertEqual(context.selected.sort_by, "default")
		self.assertEqual(context.listing["products"][0]["id"], self.variant.name)

	def test_the_shop_page_opens_on_the_order_chosen_in_the_commera_settings(self):
		original = guest_gates.get_rule

		def get_rule(fieldname):
			return "New arrivals" if fieldname == "custom_default_sort" else original(fieldname)

		frappe.set_user("Guest")
		self.addCleanup(frappe.set_user, "Administrator")
		with patch.object(guest_gates, "get_rule", get_rule):
			context = shop_page.get_context(frappe._dict())

		self.assertEqual(context.selected.sort_by, "new_arrival")
		self.assertEqual(context.sort_options[0][0], "new_arrival")

	def test_recommended_is_not_offered_when_no_page_has_a_ranking(self):
		frappe.db.set_value("Style Attribute Variant", {"custom_ranking": ("!=", 0)}, "custom_ranking", 0)

		options = product_listing.get_sort_options(False)

		self.assertNotIn("default", dict(options))
		self.assertEqual(options[0][0], "new_arrival")


class TestCurrencySymbol(ExtrasCase):
	def test_the_shop_shows_its_currency_until_the_merchant_hides_it(self):
		for chosen, hidden in (("No", False), ("Yes", True), ("", False), (None, False)):
			for of_the_erp in ("Yes", "No"):
				with self.subTest(chosen=chosen, of_the_erp=of_the_erp):
					with (
						patch.object(guest_gates, "get_rule", return_value=chosen),
						patch.object(frappe.defaults, "get_global_default", return_value=of_the_erp),
					):
						self.assertEqual(currency_signs.is_currency_symbol_hidden(), hidden)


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

	def test_the_texts_follow_the_pictures(self):
		product = self.get_product()

		self.assertEqual(product["image_alts"], ["A red chair seen from the front", ""])

	def test_the_page_uses_the_text_of_a_picture_and_the_title_for_the_others(self):
		product = self.get_product()
		html = render_section(product)

		self.assertIn('alt="A red chair seen from the front"', html)
		self.assertIn(f'alt="{product["title"]}"', html)

	def test_a_page_whose_pictures_have_no_text_adds_nothing(self):
		frappe.db.set_value("Website Slideshow Item", {"parent": self.variant.name}, "image_alt", None)
		frappe.clear_document_cache("Style Attribute Variant", self.variant.name)

		self.assertNotIn("image_alts", self.get_product())


class TestTrust(ExtrasCase):
	def setUp(self):
		super().setUp()
		# a shop that only shows its products promises neither: the default another test rolled back may still be cached
		frappe.db.set_default(guest_gates.PURCHASE_OFF, None)
		settings = frappe.get_doc("Commera Settings")
		settings.custom_delivery_delay = "2 to 4 working days"
		settings.custom_return_days = 30
		settings.custom_promise_note = "Free shipping from 100"
		settings.append("custom_trust_items", {"label": "Secure payment", "icon": "Lock"})
		settings.append("custom_trust_items", {"label": "Made in the shop", "icon": "Store"})
		settings.save()
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def test_the_promises_and_the_items_are_on_the_product(self):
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

		html = render_section(self.get_product())

		self.assertIn("2 to 4 working days", html)
		self.assertIn("Free shipping from 100", html)

	def test_a_shop_that_set_nothing_adds_nothing(self):
		settings = frappe.get_doc("Commera Settings")
		settings.custom_delivery_delay = None
		settings.custom_return_days = 0
		settings.custom_promise_note = None
		settings.set("custom_trust_items", [])
		settings.save()
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

		self.assertNotIn("trust", self.get_product())

	def test_the_page_shows_them_under_the_buttons(self):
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

		html = render_section(self.get_product())

		for text in ("D &#34;1&#34;", "N &#34;2&#34;", "L &#34;3&#34;"):
			self.assertIn(text, html)

	def test_a_negative_return_period_is_refused(self):
		settings = frappe.get_doc("Commera Settings")
		settings.custom_return_days = -5

		with self.assertRaises(frappe.ValidationError):
			settings.save()
