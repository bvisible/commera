# //// Neoffice — added file (no upstream equivalent)
"""The shop's pages wear the site's footer, as they wear its header: one footer, set in one place (the site editor).
What the shop typed in its own settings moves into it once, and only where it is still empty."""

from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils.jinja import get_jenv
from jinja2 import Undefined
from markupsafe import Markup

from commera.shop_themes.theme_resolver import get_theme_environment

STANDARD_THEME = Path(__file__).resolve().parents[1] / "themes" / "commera_standard"
CLASSIC_FOOTER = "templates/includes/footer.html"
SITE_FOOTER = '<footer class="site-footer">site footer</footer>'
OWN_STANDARD = "mobile: false"
OWN_CLASSIC_MARK = "VAT Certificate"
CONFIG = "Website Header Footer Config"
VARIANT = "Website Header Footer Variant"
SHOP_SETTINGS = "Commera Settings"
THEME_SETTINGS = "Commera Standard Settings"


def standard_footer(**extra):
	environment = get_theme_environment(get_jenv(), [str(STANDARD_THEME)])
	section = frappe._dict(settings=frappe._dict(copyright=""), blocks=[])
	menu = {"handle": "footer", "title": "Footer", "items": []}
	commera = frappe._dict(shop=frappe._dict(get_menu=lambda name: menu))
	context = {"section": section, "commera": commera, "theme": {}, "shop_name": "Linen House", **extra}
	return environment.get_template("theme://sections/footer.html").render(context)


def classic_footer(**extra):
	shop = {
		"get_brand_assets": lambda: frappe._dict(footer_logo="/assets/commera/images/logo.png"),
		"get_shop_details": lambda *args: frappe._dict(name="Linen House"),
		"get_storefront_footer": lambda *args: [],
		"url": lambda path: path,
	}
	return frappe.render_template(CLASSIC_FOOTER, {**shop, **extra})


class TestTheShopWearsTheSitesFooter(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.enterContext(
			patch.dict(frappe.local.conf, {"commera_active": 1})
		)  # a sleeping Commera has no templates

	def test_the_standard_theme_wears_the_sites_footer(self):
		calls = []

		def site_footer(**kwargs):
			calls.append(kwargs)
			return Markup(SITE_FOOTER)

		html = standard_footer(render_site_footer=site_footer)

		self.assertIn("site footer", html)
		self.assertNotIn(OWN_STANDARD, html)
		self.assertEqual(len(calls), 1)

	def test_a_site_with_no_footer_configured_leaves_the_standard_theme_its_own(self):
		html = standard_footer(render_site_footer=lambda **kwargs: "")

		self.assertIn(OWN_STANDARD, html)

	def test_a_site_without_the_builder_keeps_the_standard_themes_own_footer(self):
		html = standard_footer(render_site_footer=Undefined())

		self.assertIn(OWN_STANDARD, html)

	def test_the_classic_footer_wears_the_sites_footer_too(self):
		html = classic_footer(render_site_footer=lambda **kwargs: Markup(SITE_FOOTER))

		self.assertIn("site footer", html)
		self.assertNotIn(OWN_CLASSIC_MARK, html)

	def test_a_site_with_no_footer_configured_leaves_the_classic_footer_its_own(self):
		html = classic_footer(render_site_footer=lambda **kwargs: "")

		self.assertIn(OWN_CLASSIC_MARK, html)

	def test_a_site_without_the_builder_keeps_the_classic_footer(self):
		html = classic_footer(render_site_footer=Undefined())

		self.assertIn(OWN_CLASSIC_MARK, html)


def read_patches() -> list[str]:
	with open(frappe.get_app_path("commera", "neoffice_patches.txt")) as handle:
		return [line.split()[0] for line in handle if line.startswith("commera.")]


SHOP = {
	"contact_phone": "+41 79 123 45 67",
	"contact_email": "shop@essai.ch",
	"working_hours": "Lu - Ve : 8 h - 17 h",
	"payment_methods_image": "/files/essai-payments.png",
}
NETWORKS = {
	"instagram_url": "https://instagram.com/essai",
	"facebook_url": "https://facebook.com/essai",
	"x_url": "https://x.com/essai",
	"pinterest_url": "https://pinterest.com/essai",
	"youtube_url": "https://youtube.com/@essai",
}
SITE_FIELDS = (
	"show_footer_contact",
	"business_phone",
	"business_email",
	"footer_hours_text",
	"footer_payment_image",
	"show_social_links",
	"instagram_url",
	"facebook_url",
	"twitter_url",
	"pinterest_url",
	"youtube_url",
)


class TestTheShopFooterMovesToTheSite(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		from commera.shop_footer_move import footer_blocks_exist

		if not footer_blocks_exist():
			self.skipTest("the Builder installed here has no footer blocks")
		for doctype, values in ((SHOP_SETTINGS, SHOP), (THEME_SETTINGS, NETWORKS)):
			for field, value in values.items():
				self.keep_single(doctype, field)
				frappe.db.set_single_value(doctype, field, value)
		for field in SITE_FIELDS:
			self.keep_single(CONFIG, field)
			frappe.db.set_single_value(CONFIG, field, 0 if field.startswith("show_") else "")

	def keep_single(self, doctype, field):
		before = frappe.db.get_single_value(doctype, field)
		self.addCleanup(frappe.db.set_single_value, doctype, field, before)

	def move(self):
		from commera.shop_footer_move import move_shop_footer_to_the_site

		return move_shop_footer_to_the_site()

	def site(self, field):
		return frappe.db.get_single_value(CONFIG, field)

	def test_what_the_shop_typed_is_in_the_site_footer_afterwards(self):
		self.move()

		self.assertEqual(self.site("business_phone"), "+41 79 123 45 67")
		self.assertEqual(self.site("business_email"), "shop@essai.ch")
		self.assertEqual(self.site("footer_hours_text"), "Lu - Ve : 8 h - 17 h")
		self.assertEqual(self.site("footer_payment_image"), "/files/essai-payments.png")

	def test_the_contact_the_shop_showed_stays_shown(self):
		self.move()

		self.assertEqual(self.site("show_footer_contact"), 1)

	def test_the_networks_of_the_shop_theme_become_the_sites(self):
		self.move()

		self.assertEqual(self.site("instagram_url"), "https://instagram.com/essai")
		self.assertEqual(self.site("facebook_url"), "https://facebook.com/essai")
		self.assertEqual(self.site("twitter_url"), "https://x.com/essai")
		self.assertEqual(self.site("pinterest_url"), "https://pinterest.com/essai")
		self.assertEqual(self.site("youtube_url"), "https://youtube.com/@essai")
		self.assertEqual(self.site("show_social_links"), 1)

	def test_what_the_site_already_says_is_never_overwritten(self):
		frappe.db.set_single_value(CONFIG, "business_phone", "+41 21 555 00 00")
		frappe.db.set_single_value(CONFIG, "pinterest_url", "https://pinterest.com/the-site")
		frappe.db.set_single_value(CONFIG, "footer_hours_text", "Sur rendez-vous")

		self.move()

		self.assertEqual(self.site("business_phone"), "+41 21 555 00 00")
		self.assertEqual(self.site("pinterest_url"), "https://pinterest.com/the-site")
		self.assertEqual(self.site("footer_hours_text"), "Sur rendez-vous")
		self.assertEqual(self.site("business_email"), "shop@essai.ch")

	def test_the_networks_a_classic_shop_typed_become_the_sites(self):
		for field in NETWORKS:
			frappe.db.set_single_value(THEME_SETTINGS, field, "")
		for field in ("facebook_url", "twitter_url", "instagram_url"):
			self.keep_single(SHOP_SETTINGS, field)
			frappe.db.set_single_value(SHOP_SETTINGS, field, f"https://example.com/{field}")

		self.move()

		self.assertEqual(self.site("facebook_url"), "https://example.com/facebook_url")
		self.assertEqual(self.site("twitter_url"), "https://example.com/twitter_url")
		self.assertEqual(self.site("instagram_url"), "https://example.com/instagram_url")
		self.assertEqual(self.site("show_social_links"), 1)

	def test_a_second_move_changes_nothing(self):
		first = self.move()
		second = self.move()

		self.assertTrue(first)
		self.assertEqual(second, {})

	def test_a_shop_that_typed_nothing_moves_nothing(self):
		for field in (*SHOP, *NETWORKS):
			doctype = SHOP_SETTINGS if field in SHOP else THEME_SETTINGS
			frappe.db.set_single_value(doctype, field, "")

		self.assertEqual(self.move(), {})
		self.assertEqual(self.site("show_footer_contact"), 0)
		self.assertEqual(self.site("show_social_links"), 0)

	def test_a_value_the_site_would_refuse_is_left_behind(self):
		# a stored phone number or address that fails the site's own checks would make every later save of the footer fail
		frappe.db.set_single_value(SHOP_SETTINGS, "contact_phone", "call me maybe")
		frappe.db.set_single_value(SHOP_SETTINGS, "contact_email", "not an address")
		frappe.db.set_single_value(SHOP_SETTINGS, "payment_methods_image", "/private/files/essai.png")
		frappe.db.set_single_value(THEME_SETTINGS, "x_url", "javascript:alert(1)")

		self.move()

		self.assertFalse(self.site("business_phone"))
		self.assertFalse(self.site("business_email"))
		self.assertFalse(self.site("footer_payment_image"))
		self.assertFalse(self.site("twitter_url"))
		self.assertFalse(self.site("show_footer_contact"))

	def test_every_site_variant_gets_what_it_lacks(self):
		names = frappe.get_all(VARIANT, pluck="name", limit=1)
		if not names:
			self.skipTest("no site variant on this instance")
		name = names[0]
		for field in SITE_FIELDS:
			before = frappe.db.get_value(VARIANT, name, field)
			self.addCleanup(frappe.db.set_value, VARIANT, name, field, before, update_modified=False)
			frappe.db.set_value(
				VARIANT, name, field, 0 if field.startswith("show_") else "", update_modified=False
			)

		self.move()

		self.assertEqual(frappe.db.get_value(VARIANT, name, "business_email"), "shop@essai.ch")
		self.assertEqual(frappe.db.get_value(VARIANT, name, "pinterest_url"), "https://pinterest.com/essai")

	def test_a_shop_installed_before_gets_its_footer_moved_by_a_patch(self):
		# nothing else runs the move on a site already installed
		self.assertIn("commera.patches.move_shop_footer_to_the_site", read_patches())

		frappe.get_attr("commera.patches.move_shop_footer_to_the_site.execute")()

		self.assertEqual(self.site("business_email"), "shop@essai.ch")


class TestAShopWithoutTheBuilderFooterBlocks(IntegrationTestCase):
	def test_nothing_is_read_and_nothing_is_written(self):
		from commera import shop_footer_move

		with (
			patch.object(shop_footer_move, "footer_blocks_exist", return_value=False),
			patch.object(shop_footer_move, "what_the_shop_typed") as typed,
		):
			self.assertEqual(shop_footer_move.move_shop_footer_to_the_site(), {})

		typed.assert_not_called()
