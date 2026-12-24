# //// Neoffice — added file (no upstream equivalent): what the shop tells the Builder's site editor about itself.
"""A link /site-editor/… sends a shop administrator who builds no pages to the editor inside the shop."""

import ast
from pathlib import Path
from unittest import TestCase

APP = Path(__file__).resolve().parents[1]


def declared(name: str):
	"""The value neoffice_hooks.py gives ``name``, read from the source: these two are plain lists."""
	for node in ast.parse((APP / "neoffice_hooks.py").read_text(encoding="utf-8")).body:
		if isinstance(node, ast.Assign) and any(getattr(target, "id", "") == name for target in node.targets):
			return ast.literal_eval(node.value)
	return None


class TestSiteEditorHooks(TestCase):
	def test_the_shop_administrator_may_use_the_editor(self):
		self.assertEqual(declared("site_editor_roles"), ["Commera Admin"])

	def test_the_address_the_shop_declares_is_a_route_of_its_dashboard(self):
		address = declared("site_editor_address")
		self.assertEqual(address, ["/commera/storefront/site"])
		router = (APP.parent / "dashboard" / "src" / "router.js").read_text(encoding="utf-8")
		self.assertIn(f"path: '{address[0].removeprefix('/commera')}/:path(.*)*'", router)
