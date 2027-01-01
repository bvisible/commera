"""Commera's own doctypes grant their roles in the doctype JSON. Custom DocPerm rows replace all of a
doctype's own DocPerm rows."""

import frappe
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.model.document import Document
from frappe.modules.utils import get_doc_path
from frappe.permissions import add_permission, setup_custom_perms, update_permission_property  # //// Neoffice
from frappe.tests import IntegrationTestCase

from commera.api.admin.desk_forms import FORM_SETTINGS_FIELDS, get_form_settings

# //// Neoffice — get_store_settings: our own test of who reads the store settings (TestCommeraSettingsReaders).
from commera.api.admin.settings import get_link_options, get_store_settings
from commera.patches import (
	close_coupon_codes_to_commera_admin,  # //// Neoffice
	drop_all_read_from_commera_settings,
	drop_commera_custom_docperms,
)
from commera.platform.roles import ADMIN_PERMISSIONS, COMMERA_ADMIN, add_commera_roles

COMMERA_ADMIN_USER = "permissions-commera-admin@example.com"
WEBSITE_MANAGER = "permissions-website-manager@example.com"
PORTAL_CUSTOMER = "permissions-portal-customer@example.com"  # //// Neoffice
SHOPPER = "permissions-shopper@example.com"
ITEM_MANAGER = "permissions-item-manager@example.com"
RIGHTS = ("read", "write", "create", "delete")


class PermissionsTestCase(IntegrationTestCase):
	def setUp(self):
		self.changed_doctypes = set()
		# Cleanups run last in, first out: the caches are cleared after the rollback.
		self.addCleanup(self.clear_changed_doctypes)
		self.addCleanup(frappe.db.rollback)

	def clear_changed_doctypes(self):
		for doctype in self.changed_doctypes:
			frappe.clear_cache(doctype=doctype)

	def use_json_permissions(self, doctype: str):
		"""What a migrate does to the doctype's DocPerm rows, inside this test's transaction."""
		self.changed_doctypes.add(doctype)
		doc = frappe.get_doc("DocType", doctype)
		doc.set("permissions", read_json_permissions(doc))
		frappe.db.delete("DocPerm", {"parent": doctype})
		for row in doc.permissions:
			row.db_insert()
		frappe.clear_cache(doctype=doctype)

	def copy_permissions_as_commera_did(self, doctype: str):
		"""The old add_commera_roles: copy DocPerm to Custom DocPerm. The JSON's Commera Admin row
		stands in for the row it then added."""
		frappe.db.delete("Custom DocPerm", {"parent": doctype})
		self.use_json_permissions(doctype)
		setup_custom_perms(doctype)


class TestCommeraAdminRights(PermissionsTestCase):
	def setUp(self):
		super().setUp()
		create_user(COMMERA_ADMIN_USER, COMMERA_ADMIN)

	def test_a_commera_admin_reads_and_manages_markets_in_desk(self):
		self.use_json_permissions("Commera Market")

		self.assert_rights("Commera Market", RIGHTS)
		with self.set_user(COMMERA_ADMIN_USER):
			self.assertIsInstance(frappe.get_list("Commera Market", pluck="name"), list)

	def test_a_commera_admin_reads_commera_settings_and_a_shopper_does_not(self):
		frappe.db.delete("Custom DocPerm", {"parent": "Commera Settings"})
		self.use_json_permissions("Commera Settings")
		create_user(SHOPPER, "Customer")

		self.assert_rights("Commera Settings", ("read",))
		self.assertFalse(frappe.has_permission("Commera Settings", "read", user=SHOPPER))

	def test_the_patch_takes_read_from_all_on_a_site_that_copied_the_old_rows(self):
		self.copy_permissions_as_commera_did("Commera Settings")
		add_permission("Commera Settings", "All")
		create_user(SHOPPER, "Customer")

		drop_all_read_from_commera_settings.execute()

		self.assertFalse(frappe.has_permission("Commera Settings", "read", user=SHOPPER))
		self.assert_rights("Commera Settings", ("read",))

	def test_a_commera_admin_manages_translations_and_theme_text(self):
		# //// Neoffice — the doctype is named "Commera Content Translation" here: upstream's name collides with another app's on a site (b3e6b363).
		for doctype, rights in (("Commera Content Translation", RIGHTS), ("Theme Layout", RIGHTS[:3])):
			frappe.db.delete("Custom DocPerm", {"parent": doctype})
			self.use_json_permissions(doctype)
			self.assert_rights(doctype, rights)

	# //// Neoffice — a code of the shop and a gift card are one ERP document, Coupon Code: the shop's screens write it.
	def test_a_commera_admin_has_no_right_on_the_codes_of_the_shop(self):
		self.changed_doctypes.add("Coupon Code")
		frappe.db.delete("Custom DocPerm", {"parent": "Coupon Code"})
		frappe.clear_cache(doctype="Coupon Code")

		add_commera_roles()

		self.assert_no_right("Coupon Code")

	# //// Neoffice — as above, on a site that gave the role its rights
	def test_the_patch_takes_the_codes_from_the_commera_admin_and_from_nobody_else(self):
		for site in ("untouched", "a role added", "every other role taken away"):
			with self.subTest(site=site):
				self.changed_doctypes.add("Coupon Code")
				frappe.db.delete("Custom DocPerm", {"parent": "Coupon Code"})
				frappe.clear_cache(doctype="Coupon Code")
				setup_custom_perms("Coupon Code")
				if site == "a role added":
					add_permission("Coupon Code", "Sales User")
				others = self.rights_by_role("Coupon Code")
				add_permission("Coupon Code", COMMERA_ADMIN)
				for right in RIGHTS:
					update_permission_property("Coupon Code", COMMERA_ADMIN, 0, right, 1)
				if site == "every other role taken away":
					others = set()
					frappe.db.delete(
						"Custom DocPerm", {"parent": "Coupon Code", "role": ["!=", COMMERA_ADMIN]}
					)
					frappe.clear_cache(doctype="Coupon Code")
				self.assert_rights("Coupon Code", RIGHTS)

				close_coupon_codes_to_commera_admin.execute()

				self.assert_no_right("Coupon Code")
				after = self.rights_by_role("Coupon Code")
				if site == "every other role taken away":
					after = {rule for rule in after if rule[0] != "System Manager"}
				self.assertEqual(after, others)
				kept = bool(frappe.db.exists("Custom DocPerm", {"parent": "Coupon Code"}))
				self.assertEqual(kept, site != "untouched")

	def rights_by_role(self, doctype: str) -> set[tuple]:  # //// Neoffice
		return {
			(row.role, *(row.get(right) for right in RIGHTS)) for row in frappe.get_meta(doctype).permissions
		}

	def assert_no_right(self, doctype: str):  # //// Neoffice
		for right in ("select", *RIGHTS):
			with self.subTest(doctype=doctype, right=right):
				self.assertFalse(frappe.has_permission(doctype, right, user=COMMERA_ADMIN_USER))

	def assert_rights(self, doctype: str, rights: tuple[str, ...]):
		for right in rights:
			with self.subTest(doctype=doctype, right=right):
				self.assertTrue(frappe.has_permission(doctype, right, user=COMMERA_ADMIN_USER))


class TestCommeraCustomDocPerm(PermissionsTestCase):
	# //// Neoffice — upstream's ADMIN_PERMISSIONS names no Commera doctype; ours keeps Commera Settings, Swatch and Commera
	# //// Event: a site with Custom DocPerm rows for one of them ignores the doctype JSON (b5ddf740).
	def test_admin_permissions_name_three_commera_doctypes_and_no_other(self):
		commera_doctypes = [doctype for doctype in ADMIN_PERMISSIONS if get_app(doctype) == "commera"]
		# //// Neoffice — upstream expects []: ours keeps three (see above).
		self.assertEqual(commera_doctypes, ["Commera Settings", "Swatch", "Commera Event"])

	def test_adding_the_roles_leaves_commera_doctypes_without_custom_docperm(self):
		frappe.db.delete("Custom DocPerm", {"parent": ["in", drop_commera_custom_docperms.COMMERA_DOCTYPES]})

		add_commera_roles()

		self.assertFalse(
			frappe.db.exists(
				"Custom DocPerm", {"parent": ["in", drop_commera_custom_docperms.COMMERA_DOCTYPES]}
			)
		)

	def test_the_patch_drops_rows_that_copy_the_doctype_permissions(self):
		# //// Neoffice — the doctype is named "Commera Content Translation" here: upstream's name collides with another app's on a site (b3e6b363).
		for doctype in ("Commera Content Translation", "Theme Layout"):
			self.copy_permissions_as_commera_did(doctype)

		drop_commera_custom_docperms.execute()

		# //// Neoffice — the doctype is named "Commera Content Translation" here: upstream's name collides with another app's on a site (b3e6b363).
		for doctype in ("Commera Content Translation", "Theme Layout"):
			with self.subTest(doctype=doctype):
				self.assertFalse(frappe.db.exists("Custom DocPerm", {"parent": doctype}))
				roles = {row.role for row in frappe.get_meta(doctype).permissions}
				self.assertIn(COMMERA_ADMIN, roles)

	def test_the_patch_keeps_commera_settings_rows(self):
		frappe.db.delete("Custom DocPerm", {"parent": "Commera Settings"})
		setup_custom_perms("Commera Settings")
		rows = get_custom_rows("Commera Settings")

		drop_commera_custom_docperms.execute()

		self.assertTrue(rows)
		self.assertEqual(get_custom_rows("Commera Settings"), rows)

	def test_the_patch_keeps_rows_a_merchant_changed(self):
		# //// Neoffice — the doctype is named "Commera Content Translation" here: upstream's name collides with another app's on a site (b3e6b363).
		self.copy_permissions_as_commera_did("Commera Content Translation")
		add_permission("Commera Content Translation", "Sales User")
		self.copy_permissions_as_commera_did("Theme Layout")
		frappe.db.set_value("Custom DocPerm", {"parent": "Theme Layout", "role": COMMERA_ADMIN}, "delete", 1)
		# //// Neoffice — the doctype is named "Commera Content Translation" here: upstream's name collides with another app's on a site (b3e6b363).
		before = {
			doctype: get_custom_rows(doctype) for doctype in ("Commera Content Translation", "Theme Layout")
		}

		drop_commera_custom_docperms.execute()

		for doctype, rows in before.items():
			with self.subTest(doctype=doctype):
				self.assertEqual(get_custom_rows(doctype), rows)

	def test_a_role_added_to_the_doctype_json_applies_after_the_patch(self):
		# //// Neoffice — the doctype is named "Commera Content Translation" here: upstream's name collides with another app's on a site (b3e6b363).
		self.copy_permissions_as_commera_did("Commera Content Translation")
		drop_commera_custom_docperms.execute()
		create_user(WEBSITE_MANAGER, "Website Manager")

		# The next release adds a role to the JSON, and the migrate syncs it into DocPerm.
		# //// Neoffice — the doctype is named "Commera Content Translation" here: upstream's name collides with another app's on a site (b3e6b363).
		add_docperm("Commera Content Translation", "Website Manager")

		self.assertTrue(frappe.has_permission("Commera Content Translation", "read", user=WEBSITE_MANAGER))


# //// Neoffice — our own checks of who reads the store settings: the dashboard's get_store_settings answers a Commera
# Admin and refuses a portal customer. The doctype JSON grants the read to Commera Admin and upstream's
# drop_all_read_from_commera_settings takes it from the role All. Our own patch for the same leak (it swapped
# All for Desk User) is removed: upstream's design wins, and a desk form reads the settings through get_form_settings.
class TestCommeraSettingsReaders(PermissionsTestCase):  # //// Neoffice
	"""The store settings hold the search server address, the warehouse and the price lists: a Commera Admin reads
	them, a customer of the portal does not."""

	def setUp(self):
		# //// Neoffice — the site-installed-before case is gone with our patch limit_commera_settings_read_to_desk_users.
		super().setUp()
		create_user(COMMERA_ADMIN_USER, COMMERA_ADMIN)
		portal = frappe.get_doc(
			{
				"doctype": "User",
				"email": PORTAL_CUSTOMER,
				"first_name": "Portal",
				"user_type": "Website User",
				"send_welcome_email": 0,
			}
		).insert(ignore_permissions=True)
		portal.add_roles("Customer")

	def start_from_json(self):
		frappe.db.delete("Custom DocPerm", {"parent": "Commera Settings"})
		self.use_json_permissions(
			"Commera Settings"
		)  # //// Neoffice — only the JSON permissions: upstream's patch clears the rest

	def can_read(self, user: str) -> bool:
		return bool(frappe.has_permission("Commera Settings", "read", user=user))

	def test_a_portal_customer_does_not_read_the_store_settings(self):
		self.start_from_json()

		self.assertFalse(self.can_read(PORTAL_CUSTOMER))
		with self.set_user(PORTAL_CUSTOMER), self.assertRaises(frappe.PermissionError):
			get_store_settings()

	def test_a_commera_admin_still_reads_the_store_settings(self):  # //// Neoffice
		self.start_from_json()
		add_commera_roles()
		# //// Neoffice — what upstream's JSON and patch leave the Commera Admin: the read.
		self.assertTrue(self.can_read(COMMERA_ADMIN_USER))
		with self.set_user(COMMERA_ADMIN_USER):
			self.assertIn("store_name", get_store_settings())


class TestSettingsLinkOptions(PermissionsTestCase):
	# //// Neoffice — the shop owner (Commera Admin alone) saves the settings (patch grant_commera_admin_settings_write):
	# //// he gets the options, even of a doctype he cannot read; whoever cannot save the settings is refused.
	def test_options_need_settings_write_and_a_shop_owner_gets_them(self):
		create_user(COMMERA_ADMIN_USER, COMMERA_ADMIN)
		create_user(WEBSITE_MANAGER, "Website Manager")
		# //// Neoffice — an item editor cannot save the settings; the JSON's rows are the ones judged.
		create_user(ITEM_MANAGER, "Item Manager")
		self.use_json_permissions("Commera Settings")

		# //// Neoffice — the shop owner gets the options, whatever he may read.
		with self.set_user(COMMERA_ADMIN_USER):
			self.assertIsInstance(get_link_options("Terms and Conditions"), list)
			self.assertTrue(get_link_options("Warehouse"))
			with self.assertRaises(frappe.ValidationError):
				get_link_options("Sales Invoice")
		with self.set_user(WEBSITE_MANAGER):
			self.assertTrue(get_link_options("Warehouse"))
		# //// Neoffice — whoever cannot save the settings is refused.
		with self.set_user(ITEM_MANAGER), self.assertRaises(frappe.PermissionError):
			get_link_options("Warehouse")


class TestFormSettings(PermissionsTestCase):
	def test_an_item_editor_reads_only_the_settings_the_item_form_shows(self):
		create_user(ITEM_MANAGER, "Item Manager")

		with self.set_user(ITEM_MANAGER):
			self.assertEqual(set(get_form_settings("Item")), set(FORM_SETTINGS_FIELDS["Item"]))
			with self.assertRaises(frappe.PermissionError):
				get_form_settings("Commera Settings")

	# //// Neoffice — Frappe 15's `frappe.xcall` ignores its request type, so the Desk forms reach this method by POST.
	def test_the_desk_forms_reach_the_settings_by_post_as_frappe_15_sends_it(self):
		allowed = frappe.allowed_http_methods_for_whitelisted_func[get_form_settings]
		self.assertIn("POST", allowed)
		self.assertIn("GET", allowed)


def read_json_permissions(doc: Document) -> list[dict]:
	path = get_doc_path(doc.module, "DocType", doc.name) / f"{frappe.scrub(doc.name)}.json"
	return frappe.get_file_json(path)["permissions"]


def add_docperm(doctype: str, role: str):
	row = frappe.get_doc("DocType", doctype).append("permissions", {"role": role, "read": 1})
	row.idx = 99
	row.db_insert()
	frappe.clear_cache(doctype=doctype)


def get_app(doctype: str) -> str:
	return frappe.db.get_value("Module Def", frappe.db.get_value("DocType", doctype, "module"), "app_name")


def get_custom_rows(doctype: str) -> list[dict]:
	return frappe.get_all(
		"Custom DocPerm",
		filters={"parent": doctype},
		fields=["role", "permlevel", *RIGHTS],
		order_by="role, permlevel",
	)
