# //// Neoffice — added file (no upstream equivalent)
"""A server that denies every `/vendor/` URL answers 403 for the scripts upstream keeps in `vendor` folders: Alpine never
started. Upstream's folders and templates stay as they are; what a page asks for is `lib`, a link to the same files."""

import re
from pathlib import Path

import frappe
from frappe.tests import IntegrationTestCase
from jinja2 import Environment, TemplateNotFound

from commera.shop_themes.theme_resolver import read_template_source

APP_SCRIPT = re.compile(r"/assets/commera/(js/[^\"'?]+\.js)")
THEME_SCRIPT = re.compile(r"shop_theme_asset_url\('([^']+)'\)")


class TestServedFilesAvoidVendorPaths(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(setattr, frappe.local, "jloader", None)
		self.app = Path(frappe.get_app_path("commera"))
		self.public = self.app / "public"

	def loaded(self):
		"""Every template as a page gets it: its path in the app, and its source once loaded."""
		frappe.local.jloader = None
		loader = frappe.get_jloader()
		environment = Environment(loader=loader)
		for folder in ("templates", "www"):
			for template in sorted((self.app / folder).rglob("*.html")):
				name = template.relative_to(self.app).as_posix()
				yield name, loader.get_source(environment, f"commera/{name}")[0]
				try:
					source, path, _is_current = loader.get_source(environment, name)
				except TemplateNotFound:
					continue
				if path == str(template):
					yield name, source
		for template in sorted(self.app.glob("theme*/**/*.html")):  # theme_overlay holds the pages we rewrote
			yield template.relative_to(self.app).as_posix(), read_template_source(str(template))[0]

	def test_each_vendor_folder_has_its_link(self):
		folders = [path for path in self.public.rglob("vendor") if path.is_dir()]
		self.assertTrue(folders)
		for folder in folders:
			link = folder.with_name("lib")
			self.assertTrue(link.is_symlink() and link.resolve() == folder.resolve(), folder)

	def test_no_page_asks_for_a_file_of_a_vendor_folder(self):
		vendor = re.compile(r"(assets/commera|scripts)/[^\"']*vendor/")
		asking = [name for name, source in self.loaded() if vendor.search(source)]
		self.assertEqual(asking, [])

	def test_each_script_a_page_asks_for_exists(self):
		missing, found = [], 0
		for name, source in self.loaded():
			for url in APP_SCRIPT.findall(source):
				found += 1
				if not (self.public / url).is_file():
					missing.append(f"{name}: {url}")
			for path in THEME_SCRIPT.findall(source):
				if path.endswith(".js") and not list((self.public / "themes").glob(f"*/{path}")):
					missing.append(f"{name}: theme {path}")
		self.assertTrue(found)
		self.assertEqual(missing, [])
