# //// Neoffice — added file (no upstream equivalent)
"""The names Commera shares with no other app: what an upstream merge may bring back, and what a site already owns."""

import importlib.util
import json
import pathlib

import frappe
from frappe.tests import IntegrationTestCase

from commera.neoffice_templates import NAMES_OF_OTHER_APPS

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

	# //// Neoffice — the theme's own doctype is named "Content Translation": hooks.py listens to it (85f7e794).
	def test_a_line_naming_the_themes_own_doctype_is_not_an_old_name(self):
		if not SCRIPT.exists():
			self.skipTest("the repository scripts are not shipped with the installed app")
		spec = importlib.util.spec_from_file_location("neoffice_renames", SCRIPT)
		module = importlib.util.module_from_spec(spec)
		spec.loader.exec_module(module)
		text = '\t"Content Translation": {\n\t\t"on_update": "x",\n\t},\n'
		text += '\t"Commera Content Translation": {},\n'

		shielded, kept = module.shield("commera/hooks.py", text)

		self.assertEqual(len(kept), 1)
		self.assertNotIn('"Content Translation"', shielded.replace('"Commera Content Translation"', ""))
		self.assertEqual(module.unshield(shielded, kept), text)
		# a file that does not name the theme's doctype is read whole
		self.assertEqual(module.shield("commera/api/admin/orders.py", text), (text, []))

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

	def test_no_template_of_commera_has_the_name_of_a_template_of_another_app(self):
		own = {str(path.relative_to(APP)) for path in (APP / "templates").rglob("*") if path.is_file()}
		own = {name for name in own if not name.endswith(("__init__.py", ".pyc"))} - NAMES_OF_OTHER_APPS
		for app in frappe.get_installed_apps():
			if app == "commera":
				continue
			other = pathlib.Path(frappe.get_app_path(app)) / "templates"
			if other.is_dir():
				taken = {str(path.relative_to(other.parent)) for path in other.rglob("*") if path.is_file()}
				self.assertEqual(own & taken, set(), f"{app} has a template of the same name")
