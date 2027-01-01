# //// Neoffice — added file (no upstream equivalent)
"""Who runs the shop does, from its dashboard, what upstream kept to the System Manager, a role no client holds.

Every act here is played by a real user who holds Commera Admin and nothing else, never by Administrator."""

from unittest import skipUnless
from unittest.mock import patch

import frappe
from frappe.permissions import add_permission, setup_custom_perms
from frappe.tests import IntegrationTestCase

from commera.api.admin import theme_layout as theme_layout_api
from commera.api.admin.analytics import get_analytics_settings, save_analytics_settings
from commera.api.admin.builder_theme import create_theme, publish_theme
from commera.api.admin.delivery_options import (
	delete_delivery_option,
	delete_shipping_rule_row,
	get_delivery_options,
	save_delivery_option,
	save_shipping_rule_row,
	toggle_delivery_option,
)
from commera.api.admin.home import set_storefront_published
from commera.api.admin.onboarding import (
	complete_onboarding,
	get_country_defaults,
	get_onboarding,
	get_setup_status,
	save_brand,
	save_profile,
	start_store_setup,
)
from commera.api.admin.plugins import get_plugin_deliveries, get_plugins, set_storefront_enabled
from commera.api.admin.settings import install_demo_data
from commera.api.admin.theme import activate_theme, delete_theme, get_editor_data
from commera.api.admin.theme import create_builder_theme as create_theme_from_dashboard
from commera.builder_themes.pages import HOME, get_theme_pages, is_builder_installed
from commera.patches import grant_commera_admin_shop_owner_actions as rights_patch
from commera.platform.roles import COMMERA_ADMIN, COMMERA_USER
from commera.platform.store_config import get_store_company
from commera.shipping.providers import get_offline_profile
from commera.shop_themes.doctype.shop_theme.shop_theme import BASE_THEME
from commera.tests.test_admin_markets import make_user
from commera.tests.test_admin_theme_layout import publish as publish_layout
from commera.tests.test_delivery_option_charges import set_store_rule
from commera.www.commera import get_boot

SETTINGS = "Commera Settings"
STARTER_THEME = "Commera Standard"
SERVICE = "_Test Owner Delivery"


class TestShopOwnerActions(IntegrationTestCase):
	def setUp(self):
		# The code under test may commit (a shop setup does): what it made would outlive the rollback, and later
		# tests of the same site would see it.
		no_commit = patch.object(frappe.db, "commit")
		no_commit.start()
		self.addCleanup(no_commit.stop)
		frappe.set_user("Administrator")
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.clear_cache)
		# A site holding Custom DocPerm rows ignores the doctype JSON: this is what a migrate runs there.
		rights_patch.execute()
		self.owner = make_user(COMMERA_ADMIN)

	def as_a_live_site(self):
		# Upstream's frappe.only_for lets every user through under tests.
		return patch.dict(frappe.local.flags, {"in_test": False})

	def test_the_owner_saves_the_analytics_settings(self):
		with self.set_user(self.owner):
			save_analytics_settings(fb_pixel_id="1234567890")
			self.assertEqual(get_analytics_settings()["fb_pixel_id"], "1234567890")

	def test_the_owner_runs_the_delivery_options_and_their_prices(self):
		company = get_store_company()
		account = frappe.db.get_value("Account", {"company": company, "root_type": "Expense", "is_group": 0})
		self.addCleanup(set_store_rule, frappe.db.get_single_value(SETTINGS, "shipping_rule"))
		set_store_rule(None)
		offline = get_offline_profile()

		# The freight account is picked by the code, never by the merchant; a test chart may not name one.
		with (
			patch("commera.api.admin.shipping_rates.get_freight_account", return_value=account),
			self.set_user(self.owner),
		):
			self.assertFalse(get_delivery_options()["read_only"])
			save_delivery_option(values={"title": SERVICE, "provider": offline})
			screen = save_shipping_rule_row(
				values={"shipping_service": SERVICE, "from_value": 0, "shipping_amount": 9}
			)
			row = next(row for row in screen["rule_rows"] if row["shipping_service"] == SERVICE)
			screen = save_shipping_rule_row(
				name=row["name"],
				values={"shipping_service": SERVICE, "from_value": 0, "shipping_amount": 12},
			)
			row = next(row for row in screen["rule_rows"] if row["shipping_service"] == SERVICE)
			self.assertEqual(row["shipping_amount"], 12)
			screen = delete_shipping_rule_row(row["name"])
			self.assertFalse([row for row in screen["rule_rows"] if row["shipping_service"] == SERVICE])
			save_shipping_rule_row(
				values={"shipping_service": SERVICE, "from_value": 0, "shipping_amount": 5}
			)
			toggle_delivery_option(SERVICE, 0)
			self.assertEqual(frappe.db.get_value("Shipping Service", SERVICE, "enabled"), 0)
			delete_delivery_option(SERVICE)

		self.assertFalse(frappe.db.exists("Shipping Service", SERVICE))

	def test_the_owner_opens_and_closes_the_shop(self):
		with self.set_user(self.owner):
			self.assertTrue(get_boot().can_publish)
			for published in (0, 1):
				set_storefront_published(published)
				self.assertEqual(frappe.db.get_single_value(SETTINGS, "storefront_published"), published)

	def test_the_owner_goes_through_the_setup_of_a_site_already_set_up(self):
		frappe.db.set_single_value(SETTINGS, "onboarding_completed", 0)

		with self.set_user(self.owner):
			self.assertTrue(get_boot().onboarding_pending)
			self.assertTrue(get_onboarding())
			self.assertTrue(get_country_defaults("Switzerland"))
			self.assertEqual(save_profile("Zz Owner")["full_name"], "Zz Owner")
			status = start_store_setup(
				store_name="Zz Owner Store",
				country="Switzerland",
				currency="CHF",
				time_zone="Europe/Zurich",
			)
			self.assertEqual(status["status"], "done")
			self.assertEqual(get_setup_status()["status"], "done")
			save_brand(brand_logo="")
			complete_onboarding()
			self.assertFalse(get_boot().onboarding_pending)

		self.assertEqual(frappe.db.get_single_value(SETTINGS, "store_name"), "Zz Owner Store")

	def test_the_owner_neither_builds_the_erp_nor_replaces_a_password(self):
		with self.as_a_live_site(), self.set_user(self.owner):
			with patch(
				"commera.setup.onboarding.get_setup_status", return_value={"status": "idle", "error": None}
			):
				with self.assertRaises(frappe.PermissionError):
					start_store_setup(
						store_name="Zz Owner Store",
						country="Switzerland",
						currency="CHF",
						time_zone="Europe/Zurich",
					)
			with patch("commera.setup.onboarding.needs_password_setup", return_value=False):
				with self.assertRaises(frappe.PermissionError):
					save_profile("Zz Owner", password="Zz-another-long-passphrase-9182")
			with self.assertRaises(frappe.PermissionError):
				install_demo_data()

	def test_the_owner_reads_the_plugins(self):
		with self.set_user(self.owner):
			self.assertIsInstance(get_plugins(), list)
			self.assertIn("total", get_plugin_deliveries("commera"))
			# The guard alone: the switch writes the settings, which its own suite checks with a real write.
			with patch("commera.storefront.plugins.set_storefront_enabled") as switch:
				set_storefront_enabled(app="commera", enabled=True)
		switch.assert_called_once_with("commera", True)

	def test_the_owner_publishes_a_page_of_the_shop(self):
		activate_theme(STARTER_THEME)

		with self.set_user(self.owner):
			layout = theme_layout_api.get_editor(STARTER_THEME)["default_layout"]
			theme_layout_api.save_draft(
				STARTER_THEME, "index", layout, theme_layout_api.get_editor(STARTER_THEME)["revision"]
			)
			publish_layout(STARTER_THEME, "index", layout)

		self.assertTrue(
			frappe.db.get_value("Theme Layout", {"theme": STARTER_THEME, "page": "index"}, "published_layout")
		)

	@skipUnless(is_builder_installed(), "Frappe Builder is not installed on this site")
	def test_the_owner_creates_and_publishes_a_builder_theme(self):
		with self.set_user(self.owner):
			self.assertEqual(create_theme("Zz Owner Theme")["theme"], "Zz Owner Theme")
			create_theme_from_dashboard("Zz Owner Theme Two")
			# Writing a Shop Theme over the API builds a DocType and moves theme folders: the owner gets neither.
			self.assertFalse(frappe.has_permission("Shop Theme", ptype="write"))
			self.assertFalse(frappe.has_permission("Shop Theme", ptype="create"))

		home = frappe.get_doc("Builder Page", get_theme_pages("Zz Owner Theme")[HOME])
		# A page holding only its body block counts as not designed and is skipped: give it a child.
		home.draft_blocks = frappe.as_json(
			[{"element": "div", "blockId": "root", "children": [{"element": "p", "blockId": "hello"}]}]
		)
		home.blocks = home.draft_blocks
		home.save()
		# Reading a theme publishes none of its pages: that stays with who may write them, or runs the shop.
		reader = frappe.get_doc({"doctype": "Role", "role_name": "Zz Theme Reader"}).insert().name
		add_permission("Shop Theme", reader)
		with self.set_user(make_user(reader)), self.assertRaises(frappe.PermissionError):
			publish_theme("Zz Owner Theme")
		with self.set_user(self.owner):
			publish_theme("Zz Owner Theme")
		self.assertEqual(frappe.db.get_value("Builder Page", home.name, "published"), 1)

		# A page taken out of the themes' own route is the site's: it keeps asking for the Builder's right.
		frappe.db.set_value("Builder Page", home.name, "route", "zz-owner-not-a-theme-page")
		frappe.clear_document_cache("Builder Page", home.name)
		with self.set_user(self.owner), self.assertRaises(frappe.PermissionError):
			publish_theme("Zz Owner Theme")

	def test_a_portal_account_and_a_shop_user_are_refused_every_one(self):
		calls = {
			"analytics": lambda: save_analytics_settings(fb_pixel_id="1"),
			"create theme": lambda: create_theme("Zz Refused Theme"),
			"publish theme": lambda: publish_theme(STARTER_THEME),
			"create theme from the dashboard": lambda: create_theme_from_dashboard("Zz Refused Theme"),
			"publish a page": lambda: theme_layout_api.publish(STARTER_THEME, "index", "{}", "none"),
			"save delivery": lambda: save_delivery_option(values={"title": "Zz Refused"}),
			"switch delivery": lambda: toggle_delivery_option("Zz Refused", 0),
			"delete delivery": lambda: delete_delivery_option("Zz Refused"),
			"save price": lambda: save_shipping_rule_row(values={"shipping_service": "Zz Refused"}),
			"delete price": lambda: delete_shipping_rule_row("Zz Refused"),
			"open the shop": lambda: set_storefront_published(1),
			"finish setup": complete_onboarding,
			"brand": lambda: save_brand(brand_logo=""),
			"profile": lambda: save_profile("Zz"),
			"store setup": lambda: start_store_setup(
				store_name="Zz", country="Switzerland", currency="CHF", time_zone="Europe/Zurich"
			),
			"plugin switch": lambda: set_storefront_enabled(app="commera", enabled=True),
			"plugins": get_plugins,
		}
		for role in (None, COMMERA_USER):
			user = make_user(role)
			for what, call in calls.items():
				with self.subTest(role=role or "portal", what=what):
					with (
						self.as_a_live_site(),
						self.set_user(user),
						self.assertRaises(frappe.PermissionError),
					):
						call()

	def test_the_patch_gives_the_rights_to_a_site_that_holds_custom_rows(self):
		for doctype, rights in rights_patch.SHOP_RIGHTS.items():
			setup_custom_perms(doctype)
			frappe.db.delete("Custom DocPerm", {"parent": doctype, "role": COMMERA_ADMIN})

			rights_patch.execute()

			row = frappe.db.get_value(
				"Custom DocPerm",
				{"parent": doctype, "role": COMMERA_ADMIN, "permlevel": 0},
				list(rights),
				as_dict=True,
			)
			self.assertTrue(row and all(row.values()), f"{doctype}: {row}")

	@skipUnless(is_builder_installed(), "Frappe Builder is not installed on this site")
	def test_the_owner_deletes_a_theme_he_made_with_its_pages(self):
		activate_theme(STARTER_THEME)
		with self.set_user(self.owner):
			create_theme_from_dashboard("Zz Owner Doomed")
			pages = list(get_theme_pages("Zz Owner Doomed").values())
			folder = frappe.db.get_value("Shop Theme", "Zz Owner Doomed", "builder_folder")
			shown = {row["name"]: row for row in get_editor_data()["themes"]}
			self.assertTrue(shown["Zz Owner Doomed"]["can_delete"])

			screen = delete_theme("Zz Owner Doomed")

			# Deleting a Shop Theme over the API stays with who may delete one: the owner gets no such right.
			self.assertFalse(frappe.has_permission("Shop Theme", ptype="delete"))

		self.assertNotIn("Zz Owner Doomed", [row["name"] for row in screen["themes"]])
		self.assertFalse(frappe.db.exists("Shop Theme", "Zz Owner Doomed"))
		self.assertFalse(frappe.db.exists("Builder Page", {"name": ["in", pages]}))
		self.assertFalse(frappe.db.exists("Builder Project Folder", folder))

	@skipUnless(is_builder_installed(), "Frappe Builder is not installed on this site")
	def test_the_owner_keeps_the_live_theme_and_the_ones_an_app_ships(self):
		activate_theme(STARTER_THEME)
		with self.set_user(self.owner):
			create_theme_from_dashboard("Zz Owner Live")
		pages = list(get_theme_pages("Zz Owner Live").values())
		activate_theme("Zz Owner Live")

		with self.set_user(self.owner):
			shown = {row["name"]: row for row in get_editor_data()["themes"]}
			for kept in ("Zz Owner Live", STARTER_THEME, BASE_THEME):
				self.assertFalse(shown[kept]["can_delete"], kept)
				with self.assertRaises(frappe.ValidationError):
					delete_theme(kept)

		for kept in ("Zz Owner Live", STARTER_THEME, BASE_THEME):
			self.assertTrue(frappe.db.exists("Shop Theme", kept), kept)
		self.assertEqual(frappe.db.count("Builder Page", {"name": ["in", pages]}), len(pages))

	@skipUnless(is_builder_installed(), "Frappe Builder is not installed on this site")
	def test_a_theme_another_is_built_on_goes_after_that_one(self):
		with self.set_user(self.owner):
			create_theme_from_dashboard("Zz Owner Parent")
		child = frappe.get_doc(
			{
				"doctype": "Shop Theme",
				"theme_name": "Zz Owner Child",
				"theme_type": "Builder",
				"parent_theme": "Zz Owner Parent",
			}
		).insert()

		with self.set_user(self.owner):
			with self.assertRaises(frappe.ValidationError):
				delete_theme("Zz Owner Parent")
			delete_theme(child.name)
			delete_theme("Zz Owner Parent")

		self.assertFalse(frappe.db.exists("Shop Theme", {"name": ["in", ["Zz Owner Parent", child.name]]}))

	@skipUnless(is_builder_installed(), "Frappe Builder is not installed on this site")
	def test_a_user_who_is_not_the_owner_deletes_no_theme(self):
		with self.set_user(self.owner):
			create_theme_from_dashboard("Zz Owner Doomed")

		with self.as_a_live_site(), self.set_user(make_user(COMMERA_USER)):
			with self.assertRaises(frappe.PermissionError):
				delete_theme("Zz Owner Doomed")

		self.assertTrue(frappe.db.exists("Shop Theme", "Zz Owner Doomed"))
