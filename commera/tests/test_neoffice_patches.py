# //// Neoffice — added file (no upstream equivalent)
"""patches.txt is upstream's: ours are in neoffice_patches.txt, and Frappe runs both lists."""

import importlib
from pathlib import Path

import frappe
import frappe.modules.patch_handler as patch_handler
from frappe.modules.patch_handler import PatchType
from frappe.tests import UnitTestCase

from commera.neoffice_patches import NOT_RUN_HERE

APP = Path(__file__).resolve().parents[1]
OURS = "commera.patches.give_the_site_its_numbering_back"
UPSTREAMS = "commera.patches.enable_webmcp"


class TestNeofficePatches(UnitTestCase):
	def test_a_migrate_runs_upstreams_patches_then_ours(self):
		patches = patch_handler.get_patches_from_app("commera", patch_type=PatchType.post_model_sync)

		self.assertLess(patches.index(UPSTREAMS), patches.index(OURS))
		self.assertNotIn(OURS, patch_handler.get_patches_from_app("commera", PatchType.pre_model_sync))
		self.assertEqual(patch_handler.get_patches_from_app("commera").count(OURS), 1)
		self.assertIn(OURS, patch_handler.get_all_patches())

	def test_a_patch_whose_file_we_do_not_have_is_not_run(self):
		listed = (APP / "patches.txt").read_text(encoding="utf-8")
		run = {patch.split()[0] for patch in patch_handler.get_patches_from_app("commera")}
		for patch in NOT_RUN_HERE:
			with self.subTest(patch=patch):
				self.assertIn(patch, listed, "upstream dropped it: drop it from NOT_RUN_HERE")
				self.assertNotIn(patch, run)

	def test_every_patch_that_runs_has_its_module(self):
		for patch in patch_handler.get_patches_from_app("commera"):
			with self.subTest(patch=patch):
				self.assertTrue(callable(importlib.import_module(patch.split()[0]).execute))

	def test_ours_are_in_our_file_only(self):
		ours = {
			line.split("#")[0].strip() for line in (APP / "neoffice_patches.txt").read_text().splitlines()
		} - {"", "[pre_model_sync]", "[post_model_sync]"}
		upstream = {line.split("#")[0].strip() for line in (APP / "patches.txt").read_text().splitlines()}
		# The same patch may run again for a reason of ours: its line then ends with a word of its own.
		self.assertLessEqual(ours & upstream, {"commera.patches.seed_customer_emails"})
