# //// Neoffice — added file (no upstream equivalent)
"""A shop switched on by hand never ran `after_install`: its next migrate gives it a theme."""

from unittest.mock import DEFAULT, patch

import frappe
from frappe.tests import IntegrationTestCase

from commera import migrate

SETTINGS = "Shop Theme Settings"


class TestShopSwitchedOnByHand(IntegrationTestCase):
	def test_a_shop_with_no_theme_gets_the_default_one(self):
		frappe.db.set_single_value(SETTINGS, "active_theme", "")
		frappe.clear_document_cache(SETTINGS, SETTINGS)
		migrate.give_the_shop_a_theme()
		self.assertEqual(frappe.db.get_single_value(SETTINGS, "active_theme"), migrate.DEFAULT_THEME)

	def test_the_merchants_theme_is_left_alone(self):
		with (
			patch.object(migrate, "resolve_active_theme", return_value="The merchant's own"),
			patch.object(migrate, "set_live_theme") as set_live,
		):
			migrate.give_the_shop_a_theme()
		set_live.assert_not_called()

	def test_every_migrate_runs_the_step(self):
		steps = {
			name: DEFAULT
			for name in migrate.after_migrate.__code__.co_names
			if callable(getattr(migrate, name, None))
		}
		with patch.object(migrate.frappe15, "import_shop_themes"), patch.multiple(migrate, **steps) as mocks:
			migrate.after_migrate()
		self.assertIn("give_the_shop_a_theme", mocks)
		mocks["give_the_shop_a_theme"].assert_called_once_with()
