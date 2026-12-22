# //// Neoffice — added file (no upstream equivalent)
"""The dashboard keeps a copy of the brand's tokens, so that it is right without the theme. The copy never drifts."""

import os
import re
import unittest

import frappe

SHEETS = ("module_home.css", "neoffice-theme.css")
COPY = ("..", "dashboard", "src", "neoffice", "design-system.css")
TOKEN = re.compile(r"(--[\w-]+)\s*:\s*([^;{}]+);")


def read_tokens(path: str) -> dict:
	"""name -> the value it is first given, which is the light one."""
	with open(path, encoding="utf-8") as sheet:
		tokens = {}
		for name, value in TOKEN.findall(sheet.read()):
			tokens.setdefault(name, " ".join(value.lower().split()))
	return tokens


class TestNeofficeDesignTokens(unittest.TestCase):
	def test_the_copied_tokens_are_the_themes(self):
		if "neoffice_theme" not in frappe.get_installed_apps():
			self.skipTest("the theme that serves the brand's tokens is not installed")
		theme = {}
		for sheet in SHEETS:
			theme |= read_tokens(frappe.get_app_path("neoffice_theme", "public", "css", sheet))
		copy = read_tokens(os.path.join(frappe.get_app_path("commera"), *COPY))

		shared = set(theme) & set(copy)

		self.assertGreater(len(shared), 20, "the theme's sheets no longer declare the tokens")
		self.assertEqual({name: copy[name] for name in shared}, {name: theme[name] for name in shared})
