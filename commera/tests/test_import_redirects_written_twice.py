# //// Neoffice — added file (no upstream equivalent): the redirects the import wrote twice leave Website Settings.
import frappe
from frappe.tests import IntegrationTestCase

from commera import old_addresses
from commera.patches import drop_the_import_redirects_commera_already_holds as patch_module
from commera.webshop_catalog import migration

ROW = patch_module.ROW


class TestTheRedirectsTheImportWroteTwice(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.db.rollback)
		if not migration.has_journal_field():
			self.skipTest("the shop never had the migration tool")
		self.suffix = frappe.generate_hash(length=6)
		frappe.db.delete(old_addresses.DOCTYPE)
		frappe.db.delete(ROW, {"parent": patch_module.SETTINGS})
		self.journal = {}
		# A site just installed has none (Frappe gives none during an installation).
		self.set_creation("2020-01-01 08:00:00.000000")

	def set_creation(self, value):
		frappe.db.set_single_value(patch_module.SETTINGS, "creation", value)
		frappe.clear_document_cache(patch_module.SETTINGS)

	def address(self, name):
		return f"zz-{self.suffix}/{name}"

	def write_row(self, address, target):
		"""As the import wrote it: straight into the table, without a word in the history of Website Settings."""
		row = frappe.get_doc(
			{
				"doctype": ROW,
				"parent": patch_module.SETTINGS,
				"parenttype": patch_module.SETTINGS,
				"parentfield": "route_redirects",
				"source": patch_module.escape(address),
				"target": target,
				"redirect_http_status": "301",
			}
		)
		row.db_insert()
		return row.name

	def record(self, address, target, noted=True):
		old_addresses.remember(address, target)
		if noted:
			name = frappe.db.get_value(old_addresses.DOCTYPE, {"source": address})
			created = self.journal.setdefault("redirects", {}).setdefault("created", {})
			created.setdefault(old_addresses.DOCTYPE, []).append(name)

	def run_patch(self):
		migration.save_journal(self.journal)
		patch_module.execute()

	def test_a_row_the_journal_proves_and_ours_answers_goes_and_is_kept_in_the_journal(self):
		address = self.address("lamp-1.5")
		name = self.write_row(address, "/products/lamp")
		self.record(address, "/products/lamp")

		self.run_patch()

		self.assertFalse(frappe.db.exists(ROW, name))
		self.assertEqual(old_addresses.get_recorded(address), "/products/lamp")
		[kept] = migration.get_journal()["redirects"][patch_module.KEPT]
		self.assertEqual((kept["name"], kept["target"]), (name, "/products/lamp"))

	def test_the_address_a_website_item_had_before_the_import_is_a_proof_too(self):
		address = self.address("chair")
		name = self.write_row(address, "/products/chair")
		self.record(address, "/products/chair", noted=False)
		self.journal = {"pages": {"website_items": {"WEB-ITM-1": {"route": address}, "WEB-ITM-2": {}}}}

		self.run_patch()

		self.assertFalse(frappe.db.exists(ROW, name))

	def test_what_the_journal_does_not_prove_or_leads_elsewhere_or_has_no_twin_stays(self):
		unproven, elsewhere, alone = (self.address(name) for name in ("unproven", "elsewhere", "alone"))
		rows = [
			self.write_row(unproven, "/products/a"),
			self.write_row(elsewhere, "/about"),
			self.write_row(alone, "/products/c"),
		]
		self.record(unproven, "/products/a", noted=False)
		self.record(elsewhere, "/products/b")

		self.run_patch()

		self.assertEqual([name for name in rows if frappe.db.exists(ROW, name)], rows)

	def test_a_redirect_the_merchant_typed_stays_even_when_the_import_wrote_the_same(self):
		address = self.address("typed")
		settings = frappe.get_doc(patch_module.SETTINGS)
		settings.append("route_redirects", {"source": address, "target": "/products/typed"})
		settings.save(ignore_version=False)
		self.record(address, "/products/typed")

		self.run_patch()

		self.assertTrue(frappe.db.exists(ROW, {"source": address}))

	def test_a_redirect_typed_so_long_ago_that_its_history_is_gone_stays_too(self):
		address = self.address("typed-long-ago")
		settings = frappe.get_doc(patch_module.SETTINGS)
		settings.append("route_redirects", {"source": address, "target": "/products/typed"})
		settings.save(ignore_version=False)
		frappe.db.delete("Version", {"ref_doctype": patch_module.SETTINGS})
		self.record(address, "/products/typed")

		self.run_patch()

		self.assertTrue(frappe.db.exists(ROW, {"source": address}))

	def test_a_site_whose_settings_have_no_creation_keeps_them_all(self):
		self.set_creation(None)
		address = self.address("which-one")
		name = self.write_row(address, "/products/which-one")
		self.record(address, "/products/which-one")

		self.run_patch()

		self.assertTrue(frappe.db.exists(ROW, name))

	def test_a_second_run_changes_nothing(self):
		address = self.address("twice")
		self.write_row(address, "/products/twice")
		self.record(address, "/products/twice")
		self.run_patch()
		journal = migration.get_journal()

		patch_module.execute()

		self.assertEqual(migration.get_journal(), journal)
