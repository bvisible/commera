# //// Neoffice — added file (no upstream equivalent): the brands a site offers, said to the Builder's brand carousel.
"""The shop answers for the Website Profile the Builder names, whatever site the request is for."""

import ast
from importlib import import_module
from pathlib import Path
from unittest import TestCase
from unittest.mock import MagicMock, patch

import frappe

APP = Path(__file__).resolve().parents[1]
BRANDS = {"Brand One": 3, "Brand Two": 1}


def declared(name: str):
	"""The value neoffice_hooks.py gives ``name``, read from the source: this one is a plain list."""
	for node in ast.parse((APP / "neoffice_hooks.py").read_text(encoding="utf-8")).body:
		if isinstance(node, ast.Assign) and any(getattr(target, "id", "") == name for target in node.targets):
			return ast.literal_eval(node.value)
	return None


class TestTheBrandsASiteOffersTheBuilder(TestCase):
	def setUp(self):
		self.request_profile = frappe._dict(name="Shop A")
		self.profile_seen = []
		self.database = MagicMock()

		def count(filters, key):
			self.profile_seen.append(frappe.local.website_profile_doc)
			return dict(BRANDS)

		# The module's own name for the database, not the request's: nothing here needs a connection.
		database = patch("frappe.db", self.database)
		database.start()
		self.addCleanup(database.stop)
		earlier = getattr(frappe.local, "website_profile_doc", None)
		frappe.local.website_profile_doc = self.request_profile
		self.addCleanup(setattr, frappe.local, "website_profile_doc", earlier)
		counts = patch("commera.builder_blocks.get_facet_counts_qb", side_effect=count)
		self.counts = counts.start()
		self.addCleanup(counts.stop)
		profiles = patch("commera.shop.has_profiles", return_value=True)
		profiles.start()
		self.addCleanup(profiles.stop)

		serving = patch("commera.webshop_catalog.takeover.is_serving", return_value=False)
		self.former_serves = serving.start()
		self.addCleanup(serving.stop)

	def ask(self, profile):
		from commera.builder_blocks import get_site_brands

		return get_site_brands(profile)

	def test_the_shop_declares_itself_the_provider_of_the_builder(self):
		from commera import builder_blocks

		paths = declared("offered_brands_provider")
		self.assertEqual(["commera.builder_blocks.get_site_brands"], paths)
		module, _, function = paths[0].rpartition(".")
		self.assertIs(getattr(import_module(module), function), builder_blocks.get_site_brands)

	def test_no_profile_asked_is_the_shop_of_the_request(self):
		self.assertEqual(BRANDS, self.ask(None))
		self.assertEqual(BRANDS, self.ask(""))
		self.assertEqual([self.request_profile, self.request_profile], self.profile_seen)

	def test_the_shop_of_the_request_is_not_loaded_again(self):
		with patch("frappe.get_cached_doc") as load:
			self.assertEqual(BRANDS, self.ask("Shop A"))
		load.assert_not_called()

	def test_another_shop_is_counted_as_that_shop_and_the_request_gets_its_own_back(self):
		other = frappe._dict(name="Shop B")
		document = MagicMock()
		document.as_dict.return_value = other
		self.database.exists.return_value = True
		with patch("frappe.get_cached_doc", return_value=document) as load:
			self.assertEqual(BRANDS, self.ask("Shop B"))
		load.assert_called_once_with("Website Profile", "Shop B")
		self.assertEqual([other], self.profile_seen)
		self.assertIs(self.request_profile, frappe.local.website_profile_doc)

	def test_the_request_gets_its_own_shop_back_when_the_count_fails(self):
		document = MagicMock()
		document.as_dict.return_value = frappe._dict(name="Shop B")
		self.database.exists.return_value = True
		self.counts.side_effect = RuntimeError("database gone")
		with patch("frappe.get_cached_doc", return_value=document), self.assertRaises(RuntimeError):
			self.ask("Shop B")
		self.assertIs(self.request_profile, frappe.local.website_profile_doc)

	def test_a_profile_with_no_record_is_not_answered_for(self):
		self.database.exists.return_value = False
		self.assertIsNone(self.ask("Shop Gone"))
		self.counts.assert_not_called()

	def test_a_site_without_profiles_is_not_answered_for_a_profile(self):
		with patch("commera.shop.has_profiles", return_value=False):
			self.assertIsNone(self.ask("Shop B"))
		self.counts.assert_not_called()

	def test_the_former_shop_answers_for_its_own_brands_while_it_serves(self):
		"""« No brand » said here took its strip off the home page: this shop has no product yet."""
		self.former_serves.return_value = True
		for profile in (None, "Shop A", "Shop B"):
			with self.subTest(profile=profile):
				self.assertIsNone(self.ask(profile))
		self.counts.assert_not_called()
