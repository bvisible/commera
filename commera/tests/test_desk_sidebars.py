import json
import unittest  # //// Neoffice — for the skip of the Sidebar test below
import xml.etree.ElementTree as ET
from pathlib import Path

import frappe
from frappe.tests import IntegrationTestCase

# //// Neoffice — upstream imports get_sidebar_bases at the top; the Sidebar doctype is Frappe 16
# only, so the import is guarded.
try:
	from frappe.desk.doctype.sidebar.sidebar import get_sidebar_bases
except (
	ImportError
):  # //// Neoffice — the Sidebar doctype is Frappe 16; Frappe 15 still has the shipped files to check.
	get_sidebar_bases = None

MODULES = ("Commera Ecommerce", "Shop Themes", "Discounts", "Shipping")

# //// Neoffice — the shop's menus are the site's (Site Menu), edited in the site editor: the former records are
# //// kept and no screen offers them. The footer editor is gone the same way: its documents stay for the update
# //// that copies their values into the site's footer, and only its place in the menu left.
# //// Neoffice — the takeover journal is one read-only record the update reads to undo a takeover: no screen lists it.
RETIRED = {"Commera Menu", "Footer Section Config", "Commera Takeover Journal"}


def read_shipped_sidebar(module: str) -> dict:
	folder = frappe.scrub(module)
	path = Path(frappe.get_module_path(module)) / "sidebar" / folder / f"{folder}.json"
	return json.loads(path.read_text())


class TestDeskSidebars(IntegrationTestCase):
	# //// Neoffice — Frappe 15 has no Sidebar doctype: the test is skipped there.
	@unittest.skipIf(get_sidebar_bases is None, "The Sidebar doctype is Frappe 16")
	def test_the_desk_uses_the_shipped_sidebar(self):
		bases = get_sidebar_bases(list(MODULES))
		for module in MODULES:
			self.assertFalse(bases[module].computed, f"{module} fell back to a computed sidebar")

	def test_every_link_opens_an_existing_record(self):
		for module in MODULES:
			for item in read_shipped_sidebar(module)["items"]:
				if item["type"] != "Link":
					continue
				self.assertTrue(
					frappe.db.exists(item["link_type"], item["link_to"]),
					f"{module}: {item['link_type']} {item['link_to']} does not exist",
				)

	def test_every_doctype_of_the_module_is_listed(self):
		for module in MODULES:
			listed = {
				item["link_to"]
				for item in read_shipped_sidebar(module)["items"]
				if item["type"] == "Link" and item["link_type"] == "DocType"
			}
			doctypes = frappe.get_all(
				"DocType",
				filters={"module": module, "istable": 0, "custom": 0, "read_only": 0},
				pluck="name",
			)
			# //// Neoffice — see RETIRED above
			self.assertEqual(
				sorted(set(doctypes) - listed - RETIRED), [], f"{module} sidebar leaves these out"
			)

	def test_module_icons_resolve_in_the_desk_sprite(self):
		# //// Neoffice — Frappe 15 puts "/assets/" before an icon file itself; Frappe 16 takes the path whole.
		assets = "" if int(frappe.__version__.split(".")[0]) < 16 else "/assets/"
		self.assertIn(f"{assets}commera/icons/module-icons.svg", frappe.get_hooks("app_include_icons"))
		sprite = ET.parse(frappe.get_app_path("commera", "public", "icons", "module-icons.svg"))
		symbols = {symbol.get("id") for symbol in sprite.findall("{*}symbol")}
		for module in MODULES:
			sidebar = read_shipped_sidebar(module)
			self.assertTrue(sidebar["header_icon"].endswith("-soft"), module)
			icons = [sidebar["header_icon"], *(row["icon"] for row in sidebar["items"])]
			for icon in icons:
				if icon and icon.startswith("commera-"):
					self.assertIn(f"icon-{icon}", symbols, module)

	def test_every_top_level_row_has_an_icon(self):
		# Rows inside a group draw no icon in the desk, so only top-level rows and groups need one.
		for module in MODULES:
			sidebar = read_shipped_sidebar(module)
			self.assertTrue(sidebar["header_icon"], f"{module} has no header icon")
			for item in sidebar["items"]:
				if not item["child"]:
					self.assertTrue(item["icon"], f"{module}: {item['label']} has no icon")
