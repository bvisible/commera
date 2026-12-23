from unittest.mock import patch

import frappe
from frappe.apps import get_default_path
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.permissions import setup_custom_perms
from frappe.tests import IntegrationTestCase
from frappe.utils import set_request
from frappe.website.serve import get_response

from commera.api.permission import has_app_permission
from commera.patches import (
	add_commera_admin_to_item_writers,
	grant_commera_admin_delivery_note_cancel_delete,
	# //// Neoffice — the patch that lets the shop's owner write the settings.
	grant_commera_admin_settings_write,
	grant_commera_admin_stock_write,
	# //// Neoffice — the patches that let the shop's owner draft a supplier order and a sales invoice, then throw a draft away.
	grant_commera_admin_supplier_order_and_invoice_delete,
	grant_commera_admin_supplier_order_and_invoice_drafts,
	grant_commera_admin_translation_rights,
)
from commera.roles import (
	ADMIN_PERMISSIONS,
	AUTOMATION_DOCTYPES,  # //// Neoffice — Frappe 16 doctypes
	COMMERA_ADMIN,
	COMMERA_USER,
	add_admin_permission,
	add_commera_roles,
	remove_commera_permissions,
	save_commera_default_app,
)
from commera.tests.test_plugins import OTHER_APP, PluginTestCase, page
from commera.www import commera as dashboard

ADMIN = "roles-admin@example.com"
SYSTEM_MANAGER = "roles-system-manager@example.com"
PICKER = "roles-picker@example.com"
ITEM_WRITER = "roles-item-writer@example.com"
WEBSITE_USER = "roles-website-user@example.com"
PATCH_ITEM_WRITER = "roles-patch-item-writer@example.com"
PATCH_DISABLED_ITEM_WRITER = "roles-patch-disabled@example.com"
PATCH_WEBSITE_USER = "roles-patch-website-user@example.com"
PATCH_STOCK_USER = "roles-patch-stock-user@example.com"
GRANTED_ADMIN = "roles-granted-admin@example.com"
GRANTED_USER = "roles-granted-user@example.com"
# //// Neoffice — Frappe 16 serves the desk at /desk, Frappe 15 at /app.
DESK = "/app" if int(frappe.__version__.split(".")[0]) < 16 else "/desk"
LANDING_PICKER = "roles-landing-picker@example.com"
LANDING_ADMIN = "roles-landing-admin@example.com"
# //// Neoffice — the doctype is named "Commera Content Translation" here: upstream's name collides with another app's on a site (b3e6b363).
TRANSLATION_ROW = {"parent": "Commera Content Translation", "role": COMMERA_ADMIN, "permlevel": 0}
ITEM_ROW = {"parent": "Item", "role": COMMERA_ADMIN, "permlevel": 0}
# //// Neoffice — what Nora drafts in the dashboard as the shop's owner, who holds no Purchase User or Accounts User.
DRAFT_DOCTYPES = ("Purchase Order", "Sales Invoice")
DRAFT_RIGHTS = ("read", "write", "create")
# //// Neoffice — the card's "Undo" throws a draft away: a validated document cannot be deleted, so this reaches drafts only
DELETE_RIGHT = ("delete",)
VALIDATE_RIGHTS = ("submit", "cancel", "amend")
# //// Neoffice — what ERPNext reads for the shop's owner while a draft is filled: picked, never written
SELECT_DOCTYPES = ("Purchase Taxes and Charges Template", "Account")


def get_other_role_rows(doctype):
	rows = frappe.get_all(
		"Custom DocPerm",
		filters={"parent": doctype, "role": ("!=", COMMERA_ADMIN)},
		fields=["role", "permlevel", "read", "write", "create", "delete", "if_owner"],
		order_by="role, permlevel",
	)
	return [dict(row) for row in rows]


def customize_permissions(doctype):
	"""Custom DocPerm rows with a Commera Admin row, as a merchant's Role Permission Manager edit leaves."""
	setup_custom_perms(doctype)
	add_admin_permission(doctype, ("read",))


def make_website_user(email: str, *roles: str):
	create_user(email, *roles)
	frappe.db.set_value("User", email, "user_type", "Website User")
	frappe.clear_cache(user=email)


class TestDashboardGate(PluginTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		create_user(ADMIN, COMMERA_ADMIN)
		create_user(SYSTEM_MANAGER, "System Manager")
		create_user(PICKER, COMMERA_USER, "Stock User")
		create_user(ITEM_WRITER, "Item Manager")
		make_website_user(WEBSITE_USER, COMMERA_USER)

	def get_boot(self, user: str) -> frappe._dict:
		with self.set_user(user), patch.object(frappe.db, "commit"):
			return dashboard.get_boot()

	def test_a_commera_admin_and_a_system_manager_get_in_as_admins(self):
		for user in (ADMIN, SYSTEM_MANAGER):
			with self.subTest(user=user):
				self.assertTrue(self.get_boot(user).is_admin)
				self.assertTrue(self.get_boot(user).has_desk)  # //// Neoffice
				self.assertTrue(has_app_permission(user))

	def test_a_commera_user_gets_in_and_sees_only_the_pages_its_roles_allow(self):
		self.write_manifest([page("stock", label="Stock", requires="Stock Entry")])
		self.write_manifest([page("quotes", label="Quotes", requires="Quotation")], app=OTHER_APP)

		boot = self.get_boot(PICKER)

		self.assertFalse(boot.is_admin)
		self.assertFalse(boot.has_desk)  # //// Neoffice — the desk sends this account back to the shop
		self.assertEqual([entry["label"] for entry in boot.plugins["entries"]], ["Stock"])
		self.assertTrue(has_app_permission(PICKER))

	def test_a_commera_user_with_no_visible_page_still_gets_in(self):
		self.write_manifest([page("quotes", label="Quotes", requires="Quotation")])
		self.assertEqual(self.get_boot(PICKER).plugins["entries"], [])

	def test_an_item_writer_without_a_commera_role_is_refused(self):
		self.assertFalse(has_app_permission(ITEM_WRITER))
		with self.assertRaises(frappe.PermissionError):
			self.get_boot(ITEM_WRITER)

	def test_a_website_user_is_refused_even_with_a_commera_role(self):
		self.assertFalse(has_app_permission(WEBSITE_USER))
		with self.assertRaises(frappe.PermissionError):
			self.get_boot(WEBSITE_USER)

	# //// Neoffice — somebody signed in who does not run the store: a customer, a colleague.
	def get_refusal(self, user: str) -> tuple[int, str]:
		with self.set_user(user):
			set_request(method="GET", path="commera")
			response = get_response()
			return response.status_code, response.get_data(as_text=True)

	def test_who_does_not_run_the_store_reads_the_shops_page_with_a_way_back(self):
		for user in (WEBSITE_USER, ITEM_WRITER):
			for hidden, way_back in ((False, 'href="/products"'), (True, 'href="/me"')):
				with (
					self.subTest(user=user, hidden=hidden),
					patch.object(dashboard, "is_storefront_hidden", return_value=hidden),
					patch("commera.storefront_access.get_store_name", return_value="Corner Shop"),
				):
					status, html = self.get_refusal(user)
					self.assertEqual(status, 403)
					self.assertIn(f'class="way-back" {way_back}', html)
					self.assertIn("Corner Shop", html)
					self.assertNotIn("Commera", html)
					self.assertNotIn("/login", html)


class TestCommeraRoles(IntegrationTestCase):
	def test_adding_the_roles_twice_changes_nothing(self):
		add_commera_roles()
		roles = frappe.get_all("Role", filters={"name": ["in", [COMMERA_ADMIN, COMMERA_USER]]}, pluck="name")
		admin_rows = {"role": COMMERA_ADMIN, "parent": ["in", list(ADMIN_PERMISSIONS)]}
		permissions = frappe.get_all("Custom DocPerm", filters=admin_rows, fields=["parent"])

		add_commera_roles()

		self.assertCountEqual(roles, [COMMERA_ADMIN, COMMERA_USER])
		self.assertEqual(frappe.get_all("Custom DocPerm", filters=admin_rows, fields=["parent"]), permissions)
		# //// Neoffice — Frappe 15 has no Automation Flow or Automation Run to hold a right
		expected = [
			doctype
			for doctype in ADMIN_PERMISSIONS
			if doctype not in AUTOMATION_DOCTYPES or frappe.db.exists("DocType", doctype)
		]
		self.assertCountEqual([row.parent for row in permissions], expected)

	def test_a_migrate_never_grants_back_a_revoked_right(self):
		self.addCleanup(frappe.db.rollback)
		add_commera_roles()
		frappe.db.set_value("Custom DocPerm", ITEM_ROW, "delete", 0)

		add_commera_roles()

		self.assertEqual(frappe.db.get_value("Custom DocPerm", ITEM_ROW, ["read", "delete"]), (1, 0))

	def test_uninstall_drops_the_commera_rows_and_keeps_a_merchants_change(self):
		self.addCleanup(frappe.clear_cache)
		self.addCleanup(frappe.db.rollback)
		# //// Neoffice — a real site holds changes of its own on Item, which the uninstall rightly keeps: start from Frappe's rules.
		frappe.db.delete("Custom DocPerm", {"parent": "Item"})
		add_commera_roles()
		merchant_row = {"parent": "Customer", "role": "Stock User", "permlevel": 1, "read": 1}
		frappe.get_doc(
			{
				"doctype": "Custom DocPerm",
				"parenttype": "DocType",
				"parentfield": "permissions",
				**merchant_row,
			}
		).insert()

		remove_commera_permissions()

		self.assertFalse(frappe.db.exists("Custom DocPerm", {"role": ("in", [COMMERA_ADMIN, COMMERA_USER])}))
		self.assertFalse(frappe.db.exists("Custom DocPerm", {"parent": "Item"}))
		self.assertTrue(frappe.db.exists("Custom DocPerm", merchant_row))

	def test_the_translation_rights_patch_sets_only_the_missing_rights(self):
		self.addCleanup(frappe.db.rollback)
		# //// Neoffice — the doctype is named "Commera Content Translation" here: upstream's name collides with another app's on a site (b3e6b363).
		customize_permissions("Commera Content Translation")
		frappe.db.set_value("Custom DocPerm", TRANSLATION_ROW, {"delete": 0, "export": 1, "if_owner": 1})
		other_roles = get_other_role_rows("Commera Content Translation")

		for _run in range(2):
			grant_commera_admin_translation_rights.execute()

		row = frappe.db.get_value("Custom DocPerm", TRANSLATION_ROW, ["*"], as_dict=True)
		self.assertEqual([row[right] for right in ("read", "write", "create", "delete")], [1] * 4)
		self.assertEqual((row.export, row.if_owner, row.submit), (1, 1, 0))
		# //// Neoffice — the doctype is named "Commera Content Translation" here: upstream's name collides with another app's on a site (b3e6b363).
		self.assertEqual(get_other_role_rows("Commera Content Translation"), other_roles)

	def test_the_translation_rights_patch_adds_a_missing_row(self):
		self.addCleanup(frappe.db.rollback)
		customize_permissions("Theme Layout")
		frappe.db.delete("Custom DocPerm", {"parent": "Theme Layout", "role": COMMERA_ADMIN})

		grant_commera_admin_translation_rights.execute()

		key = {"parent": "Theme Layout", "role": COMMERA_ADMIN, "permlevel": 0}
		rights = frappe.db.get_value("Custom DocPerm", key, ["read", "write", "create", "delete"])
		self.assertEqual(rights, (1, 1, 1, 0))

	def test_the_translation_rights_patch_leaves_json_permissions_alone(self):
		self.addCleanup(frappe.db.rollback)
		# //// Neoffice — the doctype is named "Commera Content Translation" here: upstream's name collides with another app's on a site (b3e6b363).
		frappe.db.delete(
			"Custom DocPerm", {"parent": ["in", ["Commera Content Translation", "Theme Layout"]]}
		)

		grant_commera_admin_translation_rights.execute()

		self.assertFalse(
			# //// Neoffice — the doctype is named "Commera Content Translation" here: upstream's name collides with another app's on a site (b3e6b363).
			frappe.db.exists(
				"Custom DocPerm", {"parent": ["in", ["Commera Content Translation", "Theme Layout"]]}
			)
		)

	def test_the_stock_write_patch_lets_an_existing_admin_submit_stock_documents(self):
		self.addCleanup(frappe.db.rollback)
		add_commera_roles()
		for doctype in ("Delivery Note", "Stock Entry"):
			frappe.db.set_value(
				"Custom DocPerm", {"parent": doctype, "role": COMMERA_ADMIN, "permlevel": 0}, "write", 0
			)

		grant_commera_admin_stock_write.execute()

		create_user(GRANTED_ADMIN, COMMERA_ADMIN)
		frappe.clear_cache(user=GRANTED_ADMIN)
		for doctype in ("Delivery Note", "Stock Entry"):
			self.assertTrue(frappe.has_permission(doctype, "write", user=GRANTED_ADMIN), doctype)

	# //// Neoffice — the dashboard saves the settings as the shop's owner, who holds no Website Manager.
	def test_the_settings_patch_lets_an_existing_shop_owner_write_the_settings_and_nothing_wider(self):
		self.addCleanup(frappe.db.rollback)
		add_commera_roles()
		key = {"parent": "Commera Settings", "role": COMMERA_ADMIN, "permlevel": 0}
		frappe.db.set_value("Custom DocPerm", key, {"read": 1, "write": 0, "create": 0, "delete": 0})
		other_roles = get_other_role_rows("Commera Settings")

		for _run in range(2):
			grant_commera_admin_settings_write.execute()

		row = frappe.db.get_value("Custom DocPerm", key, ["read", "write", "create", "delete"])
		self.assertEqual(row, (1, 1, 0, 0))
		self.assertEqual(get_other_role_rows("Commera Settings"), other_roles)
		create_user(GRANTED_ADMIN, COMMERA_ADMIN)
		frappe.clear_cache(user=GRANTED_ADMIN)
		self.assertTrue(frappe.has_permission("Commera Settings", "write", user=GRANTED_ADMIN))

	def test_the_settings_patch_leaves_a_right_the_merchant_took_away_from_another_role(self):
		self.addCleanup(frappe.db.rollback)
		add_commera_roles()
		frappe.db.set_value(
			"Custom DocPerm", {"parent": "Commera Settings", "role": "Website Manager"}, "write", 0
		)

		grant_commera_admin_settings_write.execute()

		self.assertEqual(
			frappe.db.get_value(
				"Custom DocPerm", {"parent": "Commera Settings", "role": "Website Manager"}, "write"
			),
			0,
		)

	# //// Neoffice — Nora drafts a supplier order and a sales invoice as the shop's owner, who holds no Purchase User or Accounts User.
	def test_a_new_shops_owner_drafts_a_supplier_order_and_a_sales_invoice_and_validates_neither(self):
		self.addCleanup(frappe.db.rollback)
		frappe.db.delete(
			"Custom DocPerm", {"parent": ["in", [*DRAFT_DOCTYPES, *SELECT_DOCTYPES]], "role": COMMERA_ADMIN}
		)
		add_commera_roles()
		create_user(GRANTED_ADMIN, COMMERA_ADMIN)
		frappe.clear_cache(user=GRANTED_ADMIN)

		for doctype in DRAFT_DOCTYPES:
			# //// Neoffice — a draft is thrown away by the card's "Undo"
			for ptype in (*DRAFT_RIGHTS, *DELETE_RIGHT):
				with self.subTest(doctype=doctype, ptype=ptype):
					self.assertTrue(frappe.has_permission(doctype, ptype, user=GRANTED_ADMIN))
			for ptype in VALIDATE_RIGHTS:
				with self.subTest(doctype=doctype, ptype=ptype):
					self.assertFalse(frappe.has_permission(doctype, ptype, user=GRANTED_ADMIN))
		# //// Neoffice — ... and what filling the draft reads: picked, never written, never submitted
		for doctype in SELECT_DOCTYPES:
			with self.subTest(doctype=doctype, ptype="select"):
				self.assertTrue(frappe.has_permission(doctype, "select", user=GRANTED_ADMIN))
			# //// Neoffice — "read" too: he picks them in a field, he does not open them
			for ptype in ("read", "write", "create", "delete", *VALIDATE_RIGHTS):
				with self.subTest(doctype=doctype, ptype=ptype):
					self.assertFalse(frappe.has_permission(doctype, ptype, user=GRANTED_ADMIN))

	def test_nobody_else_drafts_them_not_a_commera_user_nor_a_portal_account_nor_a_guest(self):
		self.addCleanup(frappe.db.rollback)
		add_commera_roles()
		create_user(GRANTED_USER, COMMERA_USER)
		make_website_user(PATCH_WEBSITE_USER, COMMERA_USER)
		for email in (GRANTED_USER, PATCH_WEBSITE_USER):
			frappe.clear_cache(user=email)

		for user in (GRANTED_USER, PATCH_WEBSITE_USER, "Guest"):
			# //// Neoffice — the account and the template are no more writable by them than the drafts
			for doctype in (*DRAFT_DOCTYPES, *SELECT_DOCTYPES):
				for ptype in ("write", "create", *DELETE_RIGHT, *VALIDATE_RIGHTS):
					with self.subTest(user=user, doctype=doctype, ptype=ptype):
						self.assertFalse(frappe.has_permission(doctype, ptype, user=user))
			# //// Neoffice — the shop's owner's select on the account and the template is his alone
			for doctype in SELECT_DOCTYPES:
				with self.subTest(user=user, doctype=doctype, ptype="select"):
					self.assertFalse(frappe.has_permission(doctype, "select", user=user))

	def test_the_drafts_patch_lets_an_existing_shop_owner_draft_and_nothing_wider(self):
		self.addCleanup(frappe.db.rollback)
		add_commera_roles()
		for doctype in DRAFT_DOCTYPES:
			setup_custom_perms(doctype)
		sales_key = {"parent": "Sales Invoice", "role": COMMERA_ADMIN, "permlevel": 0}
		# A shop installed before: the invoice row only reads, and the supplier order has no row for the role.
		# //// Neoffice — "delete" too: add_commera_roles gives the shop owner the right to delete a draft invoice, and a shop
		# installed before had none. The patch under test never touches it (the next patch does).
		frappe.db.set_value(
			"Custom DocPerm", sales_key, {"read": 1, "write": 0, "create": 0, "delete": 0, "export": 1}
		)
		frappe.db.delete("Custom DocPerm", {"parent": "Purchase Order", "role": COMMERA_ADMIN})
		# //// Neoffice — a shop installed before has no row for the role on the account and the template
		for doctype in SELECT_DOCTYPES:
			setup_custom_perms(doctype)
			frappe.db.delete("Custom DocPerm", {"parent": doctype, "role": COMMERA_ADMIN})
		other_roles = {
			doctype: get_other_role_rows(doctype) for doctype in (*DRAFT_DOCTYPES, *SELECT_DOCTYPES)
		}

		for _run in range(2):
			grant_commera_admin_supplier_order_and_invoice_drafts.execute()

		for doctype in DRAFT_DOCTYPES:
			key = {"parent": doctype, "role": COMMERA_ADMIN, "permlevel": 0}
			# //// Neoffice — this patch sets read, write and create; deleting a draft comes from the next patch
			rights = frappe.db.get_value("Custom DocPerm", key, [*DRAFT_RIGHTS, "submit", "cancel", "delete"])
			self.assertEqual(rights, (1, 1, 1, 0, 0, 0), doctype)
			self.assertEqual(get_other_role_rows(doctype), other_roles[doctype], doctype)
		# //// Neoffice — the patch adds the select right only, and leaves the other roles' rows as they were
		for doctype in SELECT_DOCTYPES:
			key = {"parent": doctype, "role": COMMERA_ADMIN, "permlevel": 0}
			# //// Neoffice — select only: the "read" a new row gets by default is cleared
			rights = frappe.db.get_value(
				"Custom DocPerm", key, ["select", "read", "write", "create", "delete", "submit"]
			)
			# //// Neoffice — the select right alone
			self.assertEqual(rights, (1, 0, 0, 0, 0, 0), doctype)
			self.assertEqual(get_other_role_rows(doctype), other_roles[doctype], doctype)
		self.assertEqual(frappe.db.get_value("Custom DocPerm", sales_key, "export"), 1)
		create_user(GRANTED_ADMIN, COMMERA_ADMIN)
		frappe.clear_cache(user=GRANTED_ADMIN)
		for doctype in DRAFT_DOCTYPES:
			self.assertTrue(frappe.has_permission(doctype, "create", user=GRANTED_ADMIN), doctype)
			self.assertFalse(frappe.has_permission(doctype, "submit", user=GRANTED_ADMIN), doctype)
			# //// Neoffice — the drafts patch alone does not delete
			self.assertFalse(frappe.has_permission(doctype, "delete", user=GRANTED_ADMIN), doctype)
		# //// Neoffice — and the patched owner picks them, writes none
		for doctype in SELECT_DOCTYPES:
			self.assertTrue(frappe.has_permission(doctype, "select", user=GRANTED_ADMIN), doctype)
			self.assertFalse(frappe.has_permission(doctype, "read", user=GRANTED_ADMIN), doctype)
			self.assertFalse(frappe.has_permission(doctype, "write", user=GRANTED_ADMIN), doctype)

	# //// Neoffice — a shop that already ran the drafts patch lets its owner throw a draft away from the card's "Undo"
	def test_the_delete_patch_lets_an_existing_shop_owner_delete_a_draft_and_nothing_wider(self):
		self.addCleanup(frappe.db.rollback)
		add_commera_roles()
		for doctype in DRAFT_DOCTYPES:
			setup_custom_perms(doctype)
			key = {"parent": doctype, "role": COMMERA_ADMIN, "permlevel": 0}
			# the state the drafts patch leaves: read, write and create, nothing else
			frappe.db.set_value(
				"Custom DocPerm", key, {"read": 1, "write": 1, "create": 1, "delete": 0, "export": 1}
			)
		other_roles = {doctype: get_other_role_rows(doctype) for doctype in DRAFT_DOCTYPES}

		for _run in range(2):
			grant_commera_admin_supplier_order_and_invoice_delete.execute()

		for doctype in DRAFT_DOCTYPES:
			key = {"parent": doctype, "role": COMMERA_ADMIN, "permlevel": 0}
			rights = frappe.db.get_value(
				"Custom DocPerm", key, [*DRAFT_RIGHTS, *DELETE_RIGHT, *VALIDATE_RIGHTS]
			)
			self.assertEqual(rights, (1, 1, 1, 1, 0, 0, 0), doctype)
			self.assertEqual(frappe.db.get_value("Custom DocPerm", key, "export"), 1, doctype)
			self.assertEqual(get_other_role_rows(doctype), other_roles[doctype], doctype)
		create_user(GRANTED_ADMIN, COMMERA_ADMIN)
		frappe.clear_cache(user=GRANTED_ADMIN)
		for doctype in DRAFT_DOCTYPES:
			self.assertTrue(frappe.has_permission(doctype, "delete", user=GRANTED_ADMIN), doctype)
			for ptype in VALIDATE_RIGHTS:
				self.assertFalse(frappe.has_permission(doctype, ptype, user=GRANTED_ADMIN), (doctype, ptype))

	def test_the_delivery_note_patch_grants_cancel_and_delete_to_existing_admins(self):
		self.addCleanup(frappe.db.rollback)
		add_commera_roles()
		key = {"parent": "Delivery Note", "role": COMMERA_ADMIN, "permlevel": 0}
		frappe.db.set_value("Custom DocPerm", key, {"cancel": 0, "delete": 0})

		grant_commera_admin_delivery_note_cancel_delete.execute()

		create_user(GRANTED_ADMIN, COMMERA_ADMIN)
		frappe.clear_cache(user=GRANTED_ADMIN)
		for ptype in ("cancel", "delete"):
			self.assertTrue(frappe.has_permission("Delivery Note", ptype, user=GRANTED_ADMIN), ptype)

	def test_a_commera_admin_can_write_items(self):
		add_commera_roles()
		create_user(GRANTED_ADMIN, COMMERA_ADMIN)
		create_user(GRANTED_USER, COMMERA_USER)
		self.assertTrue(frappe.has_permission("Item", "write", user=GRANTED_ADMIN))
		self.assertFalse(frappe.has_permission("Item", "write", user=GRANTED_USER))

	def test_the_patch_makes_every_enabled_desk_item_writer_an_admin(self):
		create_user(PATCH_ITEM_WRITER, "Item Manager")
		create_user(PATCH_DISABLED_ITEM_WRITER, "Item Manager")
		frappe.db.set_value("User", PATCH_DISABLED_ITEM_WRITER, "enabled", 0)
		make_website_user(PATCH_WEBSITE_USER, "Item Manager")
		create_user(PATCH_STOCK_USER, "Stock User")

		add_commera_admin_to_item_writers.execute()

		self.assertIn(COMMERA_ADMIN, frappe.get_roles(PATCH_ITEM_WRITER))
		for user in (PATCH_DISABLED_ITEM_WRITER, PATCH_WEBSITE_USER, PATCH_STOCK_USER):
			with self.subTest(user=user):
				self.assertNotIn(COMMERA_ADMIN, frappe.get_roles(user))


class TestCommeraUserLanding(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		add_commera_roles()
		create_user(LANDING_PICKER, COMMERA_USER, "Stock User")
		create_user(LANDING_ADMIN, COMMERA_ADMIN, COMMERA_USER)

	def get_desk_response(self, user: str, path: str):
		with self.set_user(user):
			set_request(method="GET", path=path)
			try:
				return get_response()
			finally:
				# //// Neoffice — the request fills the caches that last for one request; the next test must not read them.
				request_cache = getattr(frappe.local, "request_cache", None)
				if request_cache:
					request_cache.clear()

	def test_a_commera_user_lands_on_commera_after_login(self):
		save_commera_default_app(frappe._dict(user=LANDING_PICKER))

		self.assertEqual(frappe.db.get_value("User", LANDING_PICKER, "default_app"), "commera")
		with self.set_user(LANDING_PICKER):
			self.assertEqual(get_default_path(), "/commera")

	def test_login_leaves_an_admins_default_app_alone(self):
		save_commera_default_app(frappe._dict(user=LANDING_ADMIN))
		self.assertFalse(frappe.db.get_value("User", LANDING_ADMIN, "default_app"))

	def test_a_commera_user_is_sent_from_desk_to_commera(self):
		# //// Neoffice — DESK is /app on Frappe 15 and /desk on 16; upstream says /desk.
		for path in (DESK, f"{DESK}/stock-entry"):
			with self.subTest(path=path):
				response = self.get_desk_response(LANDING_PICKER, path)
				self.assertEqual(response.status_code, 301)
				self.assertTrue(response.headers["Location"].endswith("/commera"))

	def test_an_admin_with_commera_user_keeps_desk(self):
		# //// Neoffice — DESK is /app on Frappe 15 and /desk on 16; upstream says /desk.
		self.assertEqual(self.get_desk_response(LANDING_ADMIN, DESK).status_code, 200)
