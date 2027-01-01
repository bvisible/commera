# //// Neoffice — added file (no upstream equivalent)
"""A shop switched on by hand never ran `after_install`: its next migrate gives it a theme."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase

from commera.setup import migrate, neo_steps
from commera.shop_themes.doctype.shop_theme_settings import shop_theme_settings

SETTINGS = "Shop Theme Settings"


class TestShopSwitchedOnByHand(IntegrationTestCase):
	def test_a_shop_with_no_theme_gets_the_default_one(self):
		frappe.db.set_single_value(SETTINGS, "active_theme", "")
		frappe.clear_document_cache(SETTINGS, SETTINGS)
		neo_steps.give_the_shop_a_theme()
		self.assertEqual(
			frappe.db.get_single_value(SETTINGS, "active_theme"), shop_theme_settings.DEFAULT_THEME
		)

	def test_the_merchants_theme_is_left_alone(self):
		with (
			patch.object(neo_steps, "resolve_active_theme", return_value="The merchant's own"),
			patch.object(neo_steps, "set_default_theme") as set_live,
		):
			neo_steps.give_the_shop_a_theme()
		set_live.assert_not_called()

	def test_every_migrate_runs_the_step(self):
		steps = [step for step in migrate.STEPS if step.run is neo_steps.give_the_shop_a_theme]
		self.assertEqual([(step.on_install, step.on_migrate) for step in steps], [(False, True)])
