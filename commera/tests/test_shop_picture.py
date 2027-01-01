# //// Neoffice — added file (no upstream equivalent)
"""The picture a shop shows of its theme is what a visitor reads: never the name, the account or the cart of who takes it."""

from unittest.mock import patch

import frappe
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.tests import IntegrationTestCase

from commera.api.admin.home import get_store_preview
from commera.api.admin.theme import activate_theme
from commera.api.admin.theme_layout import get_editor, save_thumbnail
from commera.patches import take_the_pictures_of_the_shop_again
from commera.platform.roles import COMMERA_ADMIN
from commera.shop_chrome import get_bridge
from commera.shop_themes import chrome_preview, shop_picture
from commera.shop_themes.theme_resolver import run_page_controller
from commera.storefront import cache as storefront_cache
from commera.storefront.access import is_storefront_hidden
from commera.tests.shop_support import leave_shop, open_on_the_shop
from commera.tests.test_admin_theme_layout import image_data_url
from commera.www import theme_editor_preview

THEME = "Commera Standard"
MERCHANT = "zz-takes-the-picture@example.com"
SCRIPT = "credentials: 'omit'"
NO_CART = "document.documentElement.dataset.cart = 'closed'"


class TestShopPicture(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.clear_cache)
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.set_user, "Administrator")
		frappe.set_user("Administrator")
		leave_shop(self)
		activate_theme(THEME)
		create_user(MERCHANT, COMMERA_ADMIN)
		frappe.set_user(MERCHANT)

	def open_page(self, **form):
		frappe.local.form_dict = frappe._dict(theme=THEME, page="index", lang="en", **form)
		context = frappe._dict()
		theme_editor_preview.get_context(context)
		return context.rendered_html

	def test_the_merchant_photographs_the_page_of_a_visitor(self):
		readers = []

		def run(*args):
			readers.append(frappe.session.user)
			return run_page_controller(*args)

		with patch.object(chrome_preview, "run_page_controller", run):
			picture = self.open_page()

		self.assertEqual(readers, ["Guest"])
		self.assertIn(" data-visitor>", picture)
		self.assertNotIn(MERCHANT, picture)

	def test_no_script_of_the_page_finds_who_is_signed_in(self):
		picture = self.open_page()

		self.assertIn(SCRIPT, picture)
		self.assertLess(picture.index(SCRIPT), picture.index("<body"))

	def test_the_page_of_a_picture_asks_for_no_cart(self):
		"""A visitor has none yet, and the API of a shop not open yet refuses to say so."""
		picture = self.open_page()

		self.assertIn(NO_CART, picture)
		self.assertLess(picture.index(NO_CART), picture.index("<body"))
		self.assertNotIn(".header-icon--cart{display:none}", picture)

	def test_the_sites_bar_asks_for_no_cart_in_a_picture(self):
		"""The Builder's bar reads the cart by itself, unless the shop says that it is closed to this reader."""
		with (
			patch("commera.shop_chrome.takeover.is_awaited", return_value=False),
			patch("commera.shop_chrome.guest_gates.is_cart_closed", return_value=False),
		):
			self.assertFalse(get_bridge(shop_page=True)["cart_closed"])
			with shop_picture.as_visitor():
				self.assertTrue(get_bridge(shop_page=True)["cart_closed"])

	def test_the_draft_of_the_editor_stays_the_merchants(self):
		layout = frappe.as_json(get_editor(THEME)["draft_layout"])

		draft = self.open_page(layout=layout)

		self.assertNotIn(" data-visitor>", draft)
		self.assertNotIn(SCRIPT, draft)
		self.assertNotIn(NO_CART, draft)

	def test_the_merchant_is_signed_in_again_once_the_page_is_drawn(self):
		frappe.session.data.csrf_token = "zz-token"
		self.open_page()

		self.assertEqual(frappe.session.user, MERCHANT)
		self.assertEqual(frappe.session.data.csrf_token, "zz-token")
		self.assertEqual(frappe.local.form_dict.page, "index")
		self.assertFalse(shop_picture.is_drawn())

	def test_a_shop_not_open_yet_is_photographed_as_it_will_open(self):
		frappe.db.set_single_value("Commera Settings", "storefront_published", 0)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		with patch("commera.neo_storefront_access.closure.is_closed", return_value=False):
			with shop_picture.as_visitor():
				self.assertEqual(frappe.session.user, "Guest")
				self.assertFalse(is_storefront_hidden())
			frappe.set_user("Guest")
			self.assertTrue(is_storefront_hidden())

	def test_nothing_drawn_for_a_picture_is_served_to_a_visitor(self):
		def keep(name):
			return storefront_cache.get_or_compute("zz_picture", None, ("shop",), lambda: name)

		self.addCleanup(frappe.flags.pop, "enable_storefront_cache_in_test", None)
		self.addCleanup(storefront_cache.clear_all_storefront_caches)
		frappe.flags.enable_storefront_cache_in_test = True
		storefront_cache.clear_all_storefront_caches()
		frappe.local._commera_sf_dirty_domains = set()
		with shop_picture.as_visitor():
			self.assertEqual(keep("a picture"), "a picture")

		self.assertEqual(keep("a visitor"), "a visitor")
		self.assertEqual(keep("the next one"), "a visitor")


class TestPicturesTakenBefore(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		self.addCleanup(frappe.clear_document_cache, "Shop Theme", THEME)
		self.addCleanup(frappe.db.rollback)
		leave_shop(self)

	def test_they_go_with_their_files_and_home_asks_for_another(self):
		open_on_the_shop(self)
		for scheme, colour in (("light", "white"), ("dark", "black")):
			save_thumbnail(THEME, image_data_url("WEBP", colour), scheme)

		take_the_pictures_of_the_shop_again.execute()

		self.assertEqual(get_store_preview(THEME), {"image": None, "image_dark": None, "capture": THEME})
		left = {"attached_to_doctype": "Shop Theme", "file_name": ("like", "commera_standard-thumbnail%")}
		self.assertFalse(frappe.db.exists("File", left))

	def test_one_put_there_by_hand_stays(self):
		by_hand = frappe.get_doc(
			doctype="File",
			file_name="zz-our-window.png",
			content=b"zz our window",
			is_private=0,
			attached_to_doctype="Shop Theme",
			attached_to_name=THEME,
			attached_to_field="thumbnail",
		).insert()
		self.addCleanup(frappe.delete_doc, "File", by_hand.name, ignore_missing=True, force=True)
		frappe.db.set_value("Shop Theme", THEME, "thumbnail", by_hand.file_url)

		take_the_pictures_of_the_shop_again.execute()

		self.assertEqual(frappe.db.get_value("Shop Theme", THEME, "thumbnail"), by_hand.file_url)
