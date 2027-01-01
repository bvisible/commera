# //// Neoffice — added file (no upstream equivalent)
"""Frappe 15 desk navigation: one Workspace per module, written from the module's Frappe 16 sidebar.
Run `python3 commera/desk_workspaces.py` to write the files, `--check` to compare. A test keeps both in step."""

import json
import sys
from pathlib import Path

APP_PATH = Path(__file__).resolve().parent

# The desk user of Commera, never System Manager (fleet rule: that role is Administrator's alone).
ROLES = ("Commera Admin",)

# Bumped when this module changes what it writes. The file's `modified` is the later of this and the sidebar's,
# so Frappe imports a changed file again at the next migrate.
GENERATOR_MODIFIED = "2027-01-01 12:00:00.000000"

# One space per module that ships a sidebar. The icons are Lucide names of the theme's sprite, as the other spaces use.
SPACES = (
	{
		"module": "Commera",
		"label": "Commera Ecommerce",
		"icon": "lucide-store",
		"sequence_id": 51.0,
	},
	{
		"module": "Discounts",
		"label": "Commera Discounts",
		"icon": "lucide-badge-percent",
		"sequence_id": 51.1,
	},
	{"module": "Shipping", "label": "Commera Shipping", "icon": "lucide-truck", "sequence_id": 51.2},
	{"module": "Shop Themes", "label": "Commera Shop Themes", "icon": "lucide-palette", "sequence_id": 51.3},
)

# Upstream's rows for what no shop here has: its cloud (cloud/urls.py), and plugins made in Studio, an app we do not install.
NOT_HERE = frozenset({"Commera Cloud Settings", "Commera Custom Plugin"})

QUICK_ACCESS = "Quick access"
SECTIONS = "Sections"


def scrub(name: str) -> str:
	return name.strip().replace(" ", "_").replace("-", "_").lower()


def sidebar_path(module: str) -> Path:
	folder = scrub(module)
	return APP_PATH / folder / "sidebar" / folder / f"{folder}.json"


def workspace_path(module: str, label: str) -> Path:
	return APP_PATH / scrub(module) / "workspace" / scrub(label) / f"{scrub(label)}.json"


def split_sidebar(items: list[dict]) -> tuple[list[dict], list[dict]]:
	"""The rows outside any section, and the sections with their rows, in sidebar order."""
	top, sections = [], []
	for item in items:
		if item.get("link_to") in NOT_HERE:
			continue
		if item["type"] == "Section Break":
			sections.append({"label": item["label"], "rows": []})
		elif item["child"] and sections:
			sections[-1]["rows"].append(item)
		else:
			top.append(item)
	return top, sections


def shortcut_of(item: dict) -> dict:
	shortcut = {"label": item["label"], "link_to": item["link_to"], "type": item["link_type"]}
	if item["link_type"] == "DocType":
		shortcut["doc_view"] = "List"
	return shortcut


def link_of(item: dict) -> dict:
	return {
		"hidden": 0,
		"is_query_report": 1 if item["link_type"] == "Report" else 0,
		"label": item["label"],
		"link_count": 0,
		"link_to": item["link_to"],
		"link_type": item["link_type"],
		"onboard": 0,
		"type": "Link",
	}


def card_break_of(section: dict) -> dict:
	return {
		"hidden": 0,
		"is_query_report": 0,
		"label": section["label"],
		"link_count": len(section["rows"]),
		"link_type": "DocType",
		"onboard": 0,
		"type": "Card Break",
	}


def header_block(block_id: str, text: str) -> dict:
	return {
		"id": block_id,
		"type": "header",
		"data": {"text": f'<span class="h4"><b>{text}</b></span>', "col": 12},
	}


def content_of(shortcuts: list[dict], sections: list[dict]) -> list[dict]:
	blocks = []
	if shortcuts:
		blocks.append(header_block("hdr_quick", QUICK_ACCESS))
		for index, shortcut in enumerate(shortcuts):
			data = {"shortcut_name": shortcut["label"], "col": 3}
			blocks.append({"id": f"shortcut_{index}", "type": "shortcut", "data": data})
	if shortcuts and sections:
		blocks.append({"id": "spacer_0", "type": "spacer", "data": {"col": 12}})
	if sections:
		blocks.append(header_block("hdr_sections", SECTIONS))
		for index, section in enumerate(sections):
			data = {"card_name": section["label"], "col": 4}
			blocks.append({"id": f"card_{index}", "type": "card", "data": data})
	return blocks


def build_workspace(space: dict, sidebar: dict) -> dict:
	"""The Workspace document of a space, from the sidebar of its module."""
	top, sections = split_sidebar(sidebar["items"])
	shortcuts = [shortcut_of(item) for item in top if item["type"] == "Link"]
	links = []
	for section in sections:
		links.append(card_break_of(section))
		links.extend(link_of(row) for row in section["rows"] if row["type"] == "Link")

	label = space["label"]
	return {
		"charts": [],
		"content": json.dumps(content_of(shortcuts, sections), separators=(",", ":")),
		"creation": "2026-12-14 00:00:00.000000",
		"custom_blocks": [],
		"docstatus": 0,
		"doctype": "Workspace",
		"for_user": "",
		"hide_custom": 0,
		"icon": space["icon"],
		"idx": 0,
		"indicator_color": "green",
		"is_hidden": 0,
		"label": label,
		"links": links,
		"modified": max(GENERATOR_MODIFIED, sidebar["modified"]),
		"modified_by": "Administrator",
		"module": space["module"],
		"name": label,
		"number_cards": [],
		"owner": "Administrator",
		"parent_page": "",
		"public": 1,
		"quick_lists": [],
		"roles": [{"role": role} for role in ROLES],
		"sequence_id": space["sequence_id"],
		"shortcuts": shortcuts,
		"title": label,
	}


def render(workspace: dict) -> str:
	"""The text Frappe writes for a document: sorted keys, one space of indent."""
	return json.dumps(workspace, indent=1, sort_keys=True, ensure_ascii=False) + "\n"


def generated_files() -> dict[Path, str]:
	files = {}
	for space in SPACES:
		with sidebar_path(space["module"]).open() as handle:
			sidebar = json.load(handle)
		workspace = build_workspace(space, sidebar)
		files[workspace_path(space["module"], space["label"])] = render(workspace)
	return files


def main(argv: list[str]) -> int:
	check = "--check" in argv
	stale = []
	for path, text in generated_files().items():
		if path.exists() and path.read_text() == text:
			continue
		stale.append(path)
		if not check:
			path.parent.mkdir(parents=True, exist_ok=True)
			path.write_text(text)
	for path in stale:
		print(("stale  " if check else "wrote  ") + str(path.relative_to(APP_PATH.parent)))
	return 1 if check and stale else 0


if __name__ == "__main__":
	sys.exit(main(sys.argv[1:]))
