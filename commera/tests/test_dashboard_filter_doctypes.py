# //// Neoffice — added file (no upstream equivalent)
import re
import unittest
from pathlib import Path

import frappe
from frappe.tests import IntegrationTestCase

FRAPPE_15 = int(frappe.__version__.split(".")[0]) < 16

# Frappe 15 has no automation engine, and the Automations screen is not offered there.
NEEDS_THE_AUTOMATION_ENGINE = {"Automation Flow"}

# A literal doctype only: a bound one (`:doctype="filterDoctype"`) is read where it is given.
DOCTYPE_PROPS = re.compile(r'(?<![:\w-])(?:filter-doctype|doctype)="([^"]+)"')


class TestDashboardFilterDoctypes(IntegrationTestCase):
	"""The Filter of a dashboard list asks the server for the meta of its doctype: one that does not exist ends every
	visit of that list in a 403 (a shop discount is a Pricing Rule here, and the Commera Discount doctype is gone)."""

	def test_every_list_filter_names_a_doctype_that_exists(self):
		source = Path(frappe.get_app_path("commera")).parent / "dashboard" / "src"
		if not source.is_dir():
			self.skipTest("the dashboard sources are not in this checkout")

		missing = {}
		for path in sorted(source.rglob("*.vue")):
			for line in path.read_text().splitlines():
				if "filter-doctype=" not in line and "<Filter " not in line:
					continue
				for doctype in DOCTYPE_PROPS.findall(line):
					if FRAPPE_15 and doctype in NEEDS_THE_AUTOMATION_ENGINE:
						continue
					if not frappe.db.exists("DocType", doctype):
						missing.setdefault(doctype, []).append(path.name)

		self.assertEqual(missing, {})
