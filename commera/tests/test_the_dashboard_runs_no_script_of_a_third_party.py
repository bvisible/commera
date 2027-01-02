# //// Neoffice — added file (no upstream equivalent)
"""No screen of the merchant runs code served by somebody else.

Upstream's measure of use imports a script of Frappe Cloud in every page of the dashboard, before it asks whether the
measure is on: the merchant's browser is told to run it, and tells where it comes from, with the measure switched off."""

import pathlib
import re
import unittest

import frappe

SOURCES = pathlib.Path(frappe.get_app_path("commera")).parent / "dashboard" / "src"


class TestTheDashboardRunsNoScriptOfAThirdParty(unittest.TestCase):
	def test_the_measure_of_use_is_not_installed(self):
		entry = (SOURCES / "app.js").read_text(encoding="utf-8")
		code = "\n".join(line for line in entry.splitlines() if not line.lstrip().startswith("//"))
		self.assertIn("createApp(App)", code)
		self.assertEqual(re.findall(r"installTelemetry|telemetryPlugin", code), [])

	def test_no_other_source_installs_it(self):
		found = [
			path.relative_to(SOURCES).as_posix()
			for path in SOURCES.rglob("*")
			if path.suffix in (".js", ".ts", ".vue")
			and "installTelemetry(app"
			in re.sub(r"^\s*//.*$", "", path.read_text(encoding="utf-8"), flags=re.M)
		]
		self.assertEqual(found, ["telemetry.js"], "the one that defines it")
