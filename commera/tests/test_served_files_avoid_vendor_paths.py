# //// Neoffice — added file (no upstream equivalent)
"""A server that denies every `/vendor/` URL answers 403 for files in a `vendor` folder: Alpine never started.
No served file sits in one, and each script a template loads from the app exists where it says."""

import re
from pathlib import Path

import frappe
from frappe.tests import IntegrationTestCase

APP_SCRIPT = re.compile(r'src="/assets/commera/(js/[^"?]+)')
THEME_SCRIPT = re.compile(r"src=\"\{\{ shop_theme_asset_url\('([^']+)'\) \}\}\"")


class TestServedFilesAvoidVendorPaths(IntegrationTestCase):
	def test_no_served_file_sits_in_a_vendor_folder(self):
		public = Path(frappe.get_app_path("commera", "public"))

		served = sorted(
			path.relative_to(public).as_posix()
			for path in public.rglob("*")
			if path.is_file() and "vendor" in path.relative_to(public).parts[:-1]
		)

		self.assertEqual(served, [])

	def test_each_script_a_template_loads_from_the_app_exists(self):
		app = Path(frappe.get_app_path("commera"))
		public = app / "public"
		missing = []

		for folder in ("templates", "themes", "www"):
			for template in sorted((app / folder).rglob("*.html")):
				text = template.read_text()
				name = template.relative_to(app).as_posix()
				missing += [
					f"{name}: {url}" for url in APP_SCRIPT.findall(text) if not (public / url).is_file()
				]
				missing += [
					f"{name}: theme {path}"
					for path in THEME_SCRIPT.findall(text)
					if not list((public / "themes").glob(f"*/{path}"))
				]

		self.assertEqual(missing, [])
