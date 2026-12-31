# //// Neoffice — added file (no upstream equivalent)
"""The space « Webshop » of the desk, which the theme's accesses name, outlives the webshop."""

import json
from unittest.mock import DEFAULT, patch

import frappe
from frappe.tests import IntegrationTestCase

from commera import dormant, migrate
from commera.webshop_catalog import desk_space
from commera.webshop_catalog.desk_space import MODULE, SPACE, get_space_path, keep_the_space_of_the_shop


def read_the_file() -> dict:
	with open(get_space_path()) as file:
		return json.load(file)


class TestTheShopsSpaceStaysWithoutTheWebshop(IntegrationTestCase):
	def play(self, with_the_webshop: bool = False):
		installed = [app for app in frappe.get_installed_apps() if app != "webshop"]
		if with_the_webshop:
			installed.append("webshop")
		with patch.object(frappe, "get_installed_apps", return_value=installed):
			keep_the_space_of_the_shop()

	def test_it_leads_to_nothing_that_leaves_with_the_webshop(self):
		space = read_the_file()
		self.assertEqual((space["name"], space["module"], space["public"]), (SPACE, MODULE, 1))
		self.assertFalse(space["charts"] or space["number_cards"])
		rows = [row for row in space["links"] if row["type"] == "Link"] + space["shortcuts"]
		self.assertEqual({row.get("link_type", row["type"]) for row in rows}, {"DocType"})
		for doctype in {row["link_to"] for row in rows}:
			with self.subTest(doctype=doctype):
				self.assertNotIn(frappe.db.get_value("DocType", doctype, "module"), (None, "Webshop"))

	def test_every_block_of_the_page_is_there(self):
		space = read_the_file()
		blocks = json.loads(space["content"])
		shown = {
			name: [b["data"][f"{name}_name"] for b in blocks if b["type"] == name]
			for name in ("card", "shortcut")
		}
		self.assertEqual(shown["shortcut"], [row["label"] for row in space["shortcuts"]])
		self.assertEqual(
			shown["card"], [row["label"] for row in space["links"] if row["type"] == "Card Break"]
		)

	def test_the_record_the_webshop_leaves_is_replaced(self):
		import_the_space = desk_space.import_file_by_path
		import_the_space(get_space_path(), force=True)
		frappe.db.set_value("Workspace", SPACE, "module", "Webshop")
		frappe.db.delete("Workspace Link", {"parent": SPACE})
		self.play()
		space = frappe.get_doc("Workspace", SPACE)
		self.assertEqual(space.module, MODULE)
		self.assertEqual(
			[row.label for row in space.links], [row["label"] for row in read_the_file()["links"]]
		)

	def test_a_site_that_has_none_gets_it(self):
		frappe.db.delete("Workspace", {"name": SPACE})
		self.play()
		self.assertTrue(frappe.db.exists("Workspace", {"name": SPACE, "module": MODULE}))

	def test_it_is_left_alone_with_the_webshop_and_once_it_is_ours(self):
		with patch.object(desk_space, "import_file_by_path") as imported:
			self.play(with_the_webshop=True)
			frappe.db.set_value("Workspace", SPACE, "module", MODULE)
			if frappe.db.exists("Workspace", SPACE):
				self.play()
		imported.assert_not_called()

	def test_the_migrate_of_a_sleeping_site_looks_after_it_and_does_nothing_else(self):
		steps = {
			name: DEFAULT
			for name in migrate.after_migrate.__code__.co_names
			if name != "is_active" and callable(getattr(migrate, name, None))
		}
		for awake in (False, True):
			with (
				self.subTest(awake=awake),
				patch.object(dormant, "is_active", return_value=awake),
				patch.object(migrate, "is_active", return_value=awake),
				patch.object(migrate.frappe15, "import_shop_themes"),
				patch.multiple(migrate, **steps) as mocks,
			):
				self.assertIn("after_migrate", dormant.visible_names(["after_migrate", "doc_events"]))
				migrate.after_migrate()
			mocks.pop("keep_the_space_of_the_shop").assert_called_once_with()
			self.assertEqual({mock.called for mock in mocks.values()}, {awake})
