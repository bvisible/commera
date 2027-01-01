# //// Neoffice — added file (no upstream equivalent)
"""Frappe 15 has no Sidebar doctype, so each Commera sidebar has a Workspace beside it (commera/desk_workspaces.py).
These tests keep the two in step and prove the workspace opens, for Administrator and for a Commera Admin."""

import json
from pathlib import Path

import frappe
from frappe.tests import IntegrationTestCase

from commera import desk_workspaces
from commera.desk_workspaces import NOT_HERE, ROLES, SPACES, sidebar_path, workspace_path

APP_PATH = Path(frappe.get_app_path("commera"))
LINK_TYPES = ("DocType", "Page", "Report", "Dashboard")


def read_json(path: Path) -> dict:
	return json.loads(path.read_text())


def sidebar_links(module: str) -> list[tuple[str, str]]:
	return [
		(item["link_type"], item["link_to"])
		for item in read_json(sidebar_path(module))["items"]
		if item["type"] == "Link" and item["link_to"] not in NOT_HERE
	]


def workspace_file(space: dict) -> dict:
	return read_json(workspace_path(space["module"], space["label"]))


def workspace_links(workspace: dict) -> list[tuple[str, str]]:
	rows = [(row["link_type"], row["link_to"]) for row in workspace["links"] if row["type"] == "Link"]
	return rows + [(row["type"], row["link_to"]) for row in workspace["shortcuts"]]


def offered_links(page: dict) -> set[tuple[str, str]]:
	"""What `get_desktop_page` offers: the cards' links and the shortcuts."""
	offered = {
		(link["link_type"], link["link_to"]) for card in page["cards"]["items"] for link in card["links"]
	}
	return offered | {(shortcut["type"], shortcut["link_to"]) for shortcut in page["shortcuts"]["items"]}


def open_workspace(label: str) -> dict:
	from frappe.desk.desktop import get_desktop_page

	return get_desktop_page(json.dumps({"name": label, "title": label, "public": 1}))


def workspace_links_of(space: dict) -> list[tuple[str, str]]:
	return workspace_links(workspace_file(space))


def make_user(email: str, roles: list[str]) -> str:
	if not frappe.db.exists("User", email):
		frappe.get_doc(
			{
				"doctype": "User",
				"email": email,
				"first_name": "Commera",
				"send_welcome_email": 0,
				"user_type": "System User",
				"roles": [{"role": role} for role in roles],
			}
		).insert(ignore_permissions=True)
	return email


class TestDeskWorkspaces(IntegrationTestCase):
	def tearDown(self):
		frappe.set_user("Administrator")

	def test_the_files_are_what_the_generator_writes(self):
		for path, text in desk_workspaces.generated_files().items():
			self.assertEqual(
				path.read_text(), text, f"{path.name} is stale: run python3 commera/desk_workspaces.py"
			)

	def test_every_module_with_a_sidebar_has_a_workspace(self):
		with_sidebar = {read_json(path)["module"] for path in APP_PATH.glob("*/sidebar/*/*.json")}
		self.assertEqual(with_sidebar, {space["module"] for space in SPACES})

	def test_a_workspace_lists_the_same_records_as_its_sidebar(self):
		for space in SPACES:
			workspace = workspace_links_of(space)
			sidebar = sidebar_links(space["module"])
			self.assertEqual(sorted(workspace), sorted(sidebar), space["module"])

	def test_every_doctype_of_a_sidebar_is_in_its_workspace(self):
		for space in SPACES:
			listed = {name for kind, name in workspace_links_of(space) if kind == "DocType"}
			wanted = {name for kind, name in sidebar_links(space["module"]) if kind == "DocType"}
			self.assertEqual(sorted(wanted - listed), [], f"{space['module']} workspace leaves these out")
			self.assertEqual(sorted(listed - wanted), [], f"{space['module']} workspace adds these")

	def test_the_sections_keep_their_rows_in_order(self):
		for space in SPACES:
			sidebar = read_json(sidebar_path(space["module"]))["items"]
			expected = []
			for item in sidebar:
				if item["type"] == "Section Break":
					expected.append((item["label"], []))
				elif item["child"] and expected and item["link_to"] not in NOT_HERE:
					expected[-1][1].append(item["link_to"])
			found = []
			for row in workspace_file(space)["links"]:
				if row["type"] == "Card Break":
					found.append((row["label"], []))
				else:
					found[-1][1].append(row["link_to"])
			self.assertEqual(found, expected, space["module"])

	def test_the_page_shows_every_shortcut_and_every_card(self):
		for space in SPACES:
			workspace = workspace_file(space)
			blocks = json.loads(workspace["content"])
			shown_shortcuts = [b["data"]["shortcut_name"] for b in blocks if b["type"] == "shortcut"]
			shown_cards = [b["data"]["card_name"] for b in blocks if b["type"] == "card"]
			self.assertEqual(shown_shortcuts, [row["label"] for row in workspace["shortcuts"]])
			self.assertEqual(
				shown_cards, [row["label"] for row in workspace["links"] if row["type"] == "Card Break"]
			)
			self.assertEqual(len({b["id"] for b in blocks}), len(blocks), "block ids repeat")

	def test_the_roles_are_those_of_commera_and_never_system_manager(self):
		for space in SPACES:
			roles = [row["role"] for row in workspace_file(space)["roles"]]
			self.assertEqual(roles, list(ROLES), space["module"])
			self.assertNotIn("System Manager", roles)

	def test_the_workspace_belongs_to_its_module_and_has_an_icon(self):
		for space in SPACES:
			workspace = workspace_file(space)
			self.assertEqual(workspace["module"], space["module"])
			self.assertTrue(workspace["icon"].startswith("lucide-"), space["module"])
			self.assertEqual(
				(workspace["public"], workspace["is_hidden"], workspace["parent_page"]), (1, 0, "")
			)

	def test_the_site_holds_each_workspace_once(self):
		for space in SPACES:
			rows = frappe.get_all("Workspace", filters={"name": space["label"]}, pluck="module")
			self.assertEqual(rows, [space["module"]], f"{space['label']}: migrate the site")
			self.assertEqual(frappe.db.count("Workspace", {"module": space["module"]}), 1, space["module"])

	def test_administrator_is_offered_every_link_of_the_sidebar(self):
		for space in SPACES:
			frappe.set_user("Administrator")
			page = open_workspace(space["label"])
			self.assertEqual(offered_links(page), set(sidebar_links(space["module"])), space["module"])

	def test_a_commera_admin_is_offered_the_doctypes_the_account_can_read(self):
		user = make_user("commera-desk-admin@example.com", list(ROLES))
		frappe.set_user(user)
		for space in SPACES:
			wanted = {
				name
				for kind, name in sidebar_links(space["module"])
				if kind == "DocType" and frappe.has_permission(name, "read")
			}
			try:
				page = open_workspace(space["label"])
			except frappe.PermissionError:
				# The desk keeps a module out of an account that reads none of its doctypes.
				self.assertEqual(wanted, set(), space["module"])
				continue
			offered = {name for kind, name in offered_links(page) if kind == "DocType"}
			self.assertEqual(offered, wanted, space["module"])
