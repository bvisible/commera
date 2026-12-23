# //// Neoffice — added file (no upstream equivalent)
import re
import unittest
from pathlib import Path

import frappe
from frappe.tests import IntegrationTestCase

from commera import guest_forms

FRAPPE_15 = int(frappe.__version__.split(".")[0]) < 16

# Frappe 15 has no automation engine, and the Automations screen is not offered there.
NEEDS_THE_AUTOMATION_ENGINE = {"Automation Flow"}

# The questions about a product are messages of the site, a doctype of neoffice_theme: without it the menu has no
# Questions (dashboard/tests/unit/questionsMenu.test.js), and its address says that the site keeps none.
NEEDS_THE_THEME = {"Website Message"}

# A literal doctype only: a bound one (`:doctype="filterDoctype"`) is read where it is given.
DOCTYPE_PROPS = re.compile(r'(?<![:\w-])(?:filter-doctype|doctype)="([^"]+)"')


class TestDashboardFilterDoctypes(IntegrationTestCase):
	"""The Filter of a dashboard list asks the server for the meta of its doctype: one that does not exist ends every
	visit of that list in a 403 (a shop discount is a Pricing Rule here, and the Commera Discount doctype is gone)."""

	def test_every_list_filter_names_a_doctype_that_exists(self):
		source = Path(frappe.get_app_path("commera")).parent / "dashboard" / "src"
		if not source.is_dir():
			self.skipTest("the dashboard sources are not in this checkout")

		not_offered = NEEDS_THE_AUTOMATION_ENGINE if FRAPPE_15 else set()
		if not guest_forms.theme_installed():
			not_offered = not_offered | NEEDS_THE_THEME
		missing = {}
		for path in sorted(source.rglob("*.vue")):
			for line in path.read_text().splitlines():
				if "filter-doctype=" not in line and "<Filter " not in line:
					continue
				for doctype in DOCTYPE_PROPS.findall(line):
					if doctype not in not_offered and not frappe.db.exists("DocType", doctype):
						missing.setdefault(doctype, []).append(path.name)

		self.assertEqual(missing, {})
