# //// Neoffice — added file (no upstream equivalent): one category, one address, one suggestion.
"""Two requests that asked for the category « Products » at once each found none and made one, at the same address. The search
then drew neither of them, and the menu held both (26.12.2026)."""

import threading
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.catalog.collection_products import CATEGORY, add_category_collection
from commera.search.typeahead import get_category_links
from commera.webshop_catalog import migration


class TestACategoryIsMadeOnce(IntegrationTestCase):
	"""Commits on purpose: another connection only sees committed rows. Everything made here is deleted."""

	def setUp(self):
		self.title = f"ZZ Once {frappe.generate_hash(length=6)}"
		self.threads = []
		self.addCleanup(self.delete_committed)

	def delete_committed(self):
		frappe.db.rollback()
		for thread in self.threads:  # a test that failed midway left them waiting for this rollback
			thread.join(20)
		frappe.db.commit()
		for name in frappe.get_all(CATEGORY, {"title": ("like", f"{self.title}%")}, pluck="name"):
			frappe.delete_doc(CATEGORY, name, ignore_permissions=True, force=True)
		frappe.db.commit()

	def made(self, title=None):
		return frappe.get_all(CATEGORY, {"title": title or self.title}, pluck="name", order_by="creation")

	def ask_elsewhere(self, title=None):
		"""Another request asks for the category: its thread, and where the thread leaves its answer."""
		site, sites_path, answers = frappe.local.site, frappe.local.sites_path, []

		def ask():
			frappe.init(site, sites_path=sites_path)
			frappe.connect()
			try:
				answers.append(add_category_collection(title or self.title))
				frappe.db.commit()
			except Exception as error:
				answers.append(error)
			finally:
				frappe.destroy()

		thread = threading.Thread(target=ask)
		thread.start()
		self.threads.append(thread)
		return thread, answers

	def test_the_one_another_request_made_meanwhile_is_taken(self):
		self.assertEqual(self.made(), [])  # what this request reads stands as of now
		thread, answers = self.ask_elsewhere()
		thread.join(20)

		self.assertEqual([add_category_collection(self.title)], answers)

		frappe.db.commit()
		self.assertEqual(self.made(), answers)

	def test_a_request_waits_for_the_one_that_is_making_it(self):
		made = add_category_collection(self.title)
		thread, answers = self.ask_elsewhere()
		thread.join(1)
		waited = thread.is_alive()
		frappe.db.commit()
		thread.join(20)

		self.assertTrue(waited)
		self.assertEqual(answers, [made])
		frappe.db.commit()
		self.assertEqual(self.made(), [made])

	def test_a_run_makes_the_categories_alone(self):
		self.assertEqual(self.made(), [])
		thread, answers = self.ask_elsewhere()
		thread.join(20)
		seen = {}

		def make_the_categories(*_arguments):
			seen["made"] = self.made()
			seen["thread"], seen["answers"] = self.ask_elsewhere(f"{self.title} next")
			seen["thread"].join(1)
			seen["waited"] = seen["thread"].is_alive()

		no_product = patch.object(migration, "get_included_products", return_value=([], {}))
		with patch.dict(migration.RUNNERS, {"categories": make_the_categories}), no_product:
			migration.run_steps(["categories"], [self.title])
		seen["thread"].join(20)

		self.assertEqual(seen["made"], answers)  # what the run before it saved
		self.assertTrue(seen["waited"])
		frappe.db.commit()
		self.assertEqual(self.made(f"{self.title} next"), seen["answers"])

	def test_two_of_one_address_are_suggested_once(self):
		first = add_category_collection(self.title)
		second = add_category_collection(f"{self.title} again")
		frappe.db.set_value(
			CATEGORY, second, "route_slug", frappe.db.get_value(CATEGORY, first, "route_slug")
		)

		self.assertEqual([link["name"] for link in get_category_links([second, first])], [second])
