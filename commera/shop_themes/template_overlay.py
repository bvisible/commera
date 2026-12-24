# //// Neoffice — added file (no upstream equivalent)
"""`<app>/theme_overlay/<theme>/`: the templates we rewrote whole, drawn in place of upstream's at the same path.
Upstream's file keeps its own text, so a merge never meets ours: scripts/neoffice_guards.py asks us to read its changes."""

import os
import shutil
from pathlib import Path

FOLDER = "theme_overlay"


def find_folder(theme_dir) -> str | None:
	"""Our folder for this folder of a theme."""
	themes, slug = os.path.split(str(theme_dir).rstrip(os.sep))
	app, name = os.path.split(themes)
	folder = os.path.join(app, FOLDER, slug)
	return folder if name == "themes" and os.path.isdir(folder) else None


def put_ahead(theme_dirs) -> list[str]:
	"""The folders of a theme, each after ours. What a shop wrote itself (theme_records.py) stays ahead of both."""
	return [
		str(folder) for theme_dir in theme_dirs for folder in (find_folder(theme_dir), theme_dir) if folder
	]


def find_drawn(path) -> str:
	"""The file drawn for this file of a theme: ours, or itself."""
	path = Path(path)
	for theme_dir in path.parents:
		if folder := find_folder(theme_dir):
			ours = Path(folder, path.relative_to(theme_dir))
			return str(ours if ours.is_file() else path)
	return str(path)


def lay(theme_dir, copy) -> None:
	"""Put our templates over a copy of this folder of a theme."""
	if folder := find_folder(theme_dir):
		shutil.copytree(folder, copy, dirs_exist_ok=True)
