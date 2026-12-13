# //// Neoffice — added file (no upstream equivalent)
"""The names Commera shares with no other app: what an upstream merge may bring back, and what a site already owns."""

import importlib.util
import json
import pathlib

import frappe
from frappe.tests import IntegrationTestCase

APP = pathlib.Path(frappe.get_app_path("commera"))
SCRIPT = APP.parent / "scripts" / "neoffice_renames.py"


class TestNeofficeRenames(IntegrationTestCase):
	def test_no_renamed_name_is_back_after_a_merge_of_upstream(self):
		if not SCRIPT.exists():
			self.skipTest("the repository scripts are not shipped with the installed app")
		spec = importlib.util.spec_from_file_location("neoffice_renames", SCRIPT)
		module = importlib.util.module_from_spec(spec)
		spec.loader.exec_module(module)
		self.assertEqual(module.leftovers(), [])

	def test_no_module_or_doctype_of_commera_is_owned_by_another_app_on_the_site(self):
		modules = {line.strip() for line in (APP / "modules.txt").read_text().splitlines() if line.strip()}
		for module in modules:
			owner = frappe.db.get_value("Module Def", module, "app_name")
			self.assertIn(owner, (None, "commera"), f"module {module} belongs to {owner}")
		for path in APP.glob("*/doctype/*/*.json"):
			definition = json.loads(path.read_text())
			if definition.get("doctype") != "DocType":
				continue
			owner_module = frappe.db.get_value("DocType", definition["name"], "module")
			self.assertIn(
				owner_module, (None, *modules), f"doctype {definition['name']} lives in {owner_module}"
			)
