# //// Neoffice — added file (no upstream equivalent)
# New, refurbished or second-hand belongs to the shop: a site that never had the webshop keeps it, and one that had it
# shows the same units as before, its Item untouched.

import subprocess
import sys
from contextlib import ExitStack
from unittest import TestCase
from unittest.mock import patch

import frappe
from frappe.model.base_document import get_controller

from commera import dormant
from commera.catalog.product_sheet import read_size_values, save_sheet
from commera.patches import move_the_condition_to_the_website_item as move
from commera.tests.shop_sheet_support import mark, read, use_condition_fields
from commera.tests.test_occasions import OccasionCase
from commera.webshop_catalog import shop_sheet
from commera.webshop_catalog.condition import get_conditions, is_kept_on_the_item_too
from commera.webshop_catalog.used_units import get_units_by_model, read_units

FIELDS = shop_sheet.CONDITION_FIELDS


class TestTheMerchantSaysIt(OccasionCase):
	def test_the_state_chosen_is_kept_and_the_unit_enters_the_second_hand(self):
		save_sheet(self.second_template, {"condition": "Second-hand"})
		self.refresh()

		self.assertEqual(read(self.second_template, "item_condition"), "Second-hand")
		values, _varies = read_size_values([self.second_size])
		self.assertEqual(values["condition"], "Second-hand")
		self.assertEqual(get_conditions([self.second_size]), {self.second_size: "Second-hand"})
		self.assertEqual(self.get_listed(condition="used"), {self.second.name})

	def test_a_size_that_comes_later_is_of_the_same_state(self):
		mark(self.second_template, "Refurbished")
		later = self.make_size_item("M", self.second_template)

		self.assertEqual(get_conditions([later]), {later: "Refurbished"})
		shop_sheet.ensure_sheet(later)
		self.assertEqual(read(later, "item_condition"), "Refurbished")

	def test_new_again_it_leaves_the_second_hand(self):
		save_sheet(self.second_template, {"condition": "Second-hand"})
		save_sheet(self.second_template, {"condition": "New"})
		self.refresh()

		self.assertEqual(get_conditions([self.second_template, self.second_size]), {})
		self.assertEqual(self.get_listed(condition="used"), set())


class TestWhatTheItemSaid(OccasionCase):
	"""A site whose Item still has the webshop's fields, with the values of its used units."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		use_condition_fields(cls)

	def setUp(self):
		super().setUp()
		if is_kept_on_the_item_too():
			self.skipTest("the webshop's own Website Item copies the Item")

	def say_on_item(self, item_code, condition, grade=None, model=None, details=None):
		frappe.db.set_value(
			"Item", item_code, dict(zip(FIELDS, (condition, grade, model, details), strict=True))
		)

	def take_over(self):
		move.execute()
		self.refresh()

	def read_items(self):
		return frappe.get_all("Item", fields=["name", "modified", *FIELDS], order_by="name")

	def test_the_same_units_are_used_before_and_after_and_the_item_is_not_written(self):
		model = self.size_item_codes[0]
		self.say_on_item(self.second_size, "Second-hand", "Very Good", model, "A scratch")
		of_items = self.read_items()
		self.assertEqual(self.get_listed(condition="used"), set())

		self.take_over()

		shown = [self.second_template, self.second_size, self.item_template, *self.size_item_codes]
		self.assertEqual(get_conditions(shown), {self.second_size: "Second-hand"})
		unit = read_units([self.second_size])[self.second_size]
		self.assertEqual([unit[field] for field in FIELDS], ["Second-hand", "Very Good", model, "A scratch"])
		self.assertEqual(get_units_by_model(), {model: [self.second_size]})
		self.assertEqual(self.get_listed(condition="used"), {self.second.name})
		self.assertEqual(self.get_used_count(), 1)
		self.assertEqual(self.read_items(), of_items)

	def test_a_new_size_of_a_used_product_stays_new(self):
		other = self.make_size_item("M", self.second_template)
		self.say_on_item(self.second_template, "Refurbished")
		self.say_on_item(self.second_size, "Refurbished")
		self.say_on_item(other, "New")

		self.take_over()

		self.assertEqual(
			get_conditions([self.second_template, self.second_size, other]),
			dict.fromkeys((self.second_template, self.second_size), "Refurbished"),
		)

	def test_the_item_is_believed_where_the_two_differ(self):
		mark(self.second_size, "Second-hand", condition_grade="Fair")
		self.say_on_item(self.second_size, "New")

		self.take_over()

		self.assertEqual(get_conditions([self.second_size]), {})

	def test_an_item_the_shop_does_not_know_gets_no_sheet(self):
		of_the_erp = self.make_item_template()
		self.say_on_item(of_the_erp, "Second-hand", "Good")

		self.take_over()

		self.assertIsNone(shop_sheet.get_sheet(of_the_erp))

	def test_new_again_a_unit_stays_new_when_its_sheets_are_saved_or_made_later(self):
		for code in (self.second_template, self.second_size):
			self.say_on_item(code, "Second-hand")
		self.take_over()
		save_sheet(self.second_template, {"condition": "New"})
		later = self.make_size_item("M", self.second_template)
		self.say_on_item(later, "Second-hand")

		frappe.get_doc("Website Item", shop_sheet.get_sheet(self.second_template)).save()
		for code in (self.second_size, later):
			shop_sheet.ensure_sheet(code)

		self.assertEqual(get_conditions([self.second_template, self.second_size, later]), {})

	def test_a_size_put_in_the_shop_later_brings_the_state_that_is_its_own(self):
		if not hasattr(get_controller("Website Item"), "take_the_condition_of_the_item"):
			self.skipTest("the Website Item is not Commera's here")
		shop_sheet.ensure_sheet(self.second_template)
		later = self.make_size_item("M", self.second_template)
		self.say_on_item(later, "Second-hand", "Good")

		shop_sheet.ensure_sheet(later)

		self.assertEqual(read(later, "item_condition", "condition_grade"), ("Second-hand", "Good"))

	def test_a_shop_that_wakes_up_takes_it_over_once(self):
		frappe.db.delete("Patch Log", {"patch": move.__name__})
		self.say_on_item(self.second_size, "Second-hand", "Good")

		self.wake_up()
		self.assertEqual(get_conditions([self.second_size]), {self.second_size: "Second-hand"})

		mark(self.second_size, "New")
		self.wake_up()
		self.assertEqual(get_conditions([self.second_size]), {})

	def wake_up(self):
		"""`activate` without its installation, which writes in the site's files and commits."""
		quiet = (
			"frappe.installer.update_site_config",
			"frappe.model.sync.sync_for",
			"frappe.utils.dashboard.sync_dashboards",
			"frappe.core.doctype.scheduled_job_type.scheduled_job_type.sync_jobs",
			"frappe.clear_cache",
			"frappe.db.commit",
		)
		with ExitStack() as patches:
			for name in quiet:
				patches.enter_context(patch(name))
			patches.enter_context(patch("frappe.get_hooks", return_value=frappe._dict()))
			ours = "frappe.modules.patch_handler.get_patches_from_app"
			patches.enter_context(patch(ours, return_value=[move.__name__]))
			dormant.activate()


class TestTheModulesLoadInAnyOrder(TestCase):
	"""A worker's first request may be any of these: commera.catalog.grid, which imports half the shop, is not loaded yet."""

	def test_each_loads_first(self):
		for module in ("commera.catalog.media", "commera.api.admin.product_sheet", "commera.catalog.grid"):
			with self.subTest(module):
				lines = f"import sys; sys.path[:] = {sys.path!r}; import {module}"
				done = subprocess.run([sys.executable, "-c", lines], capture_output=True, text=True)
				self.assertEqual(done.returncode, 0, done.stderr[-600:])
