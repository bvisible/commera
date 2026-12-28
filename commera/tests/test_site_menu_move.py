# //// Neoffice — added file (no upstream equivalent)
"""The shop's menus moved into the site's (Site Menu): the shop reads them as before, then follows the ERP's tree."""

from contextlib import contextmanager
from unittest.mock import patch

import frappe
from frappe.utils import CallbackManager

from commera.commera_ecommerce.doctype.commera_menu.commera_menu import (
	create_entry,
	create_menu,
	get_menu_tree,
)
from commera.commera_ecommerce.doctype.commera_menu.site_menus import (
	MOVED,
	copy_menu,
	forget_copies,
	move_to_site_menus,
)
from commera.storefront_cache import get_epochs
from commera.tests.test_site_menu_links import SiteMenuCase, read

SLOT = ("Shop Theme Settings", "header_menu")


def read_patches() -> list[str]:
	with open(frappe.get_app_path("commera", "neoffice_patches.txt")) as handle:
		return [line.split()[0] for line in handle if line.startswith("commera.")]


class TestShopMenusMove(SiteMenuCase):
	def setUp(self):
		super().setUp()
		self.own = create_menu(f"Own {self.suffix}", "Header").name
		# the parent group with what the ERP says it contains, in its order; a choice of two; a page of the site
		hire = create_entry(self.own, self.parent, "Item Group", [self.parent]).name
		create_entry(hire, self.chairs, "Item Group", [self.chairs])
		create_entry(hire, self.tents, "Item Group", [self.tents])
		create_entry(self.own, "Both", "Item Group", [self.tents, self.chairs])
		create_entry(self.own, "Guide", "URL", "/guide")
		frappe.db.set_single_value(*SLOT, self.own)

	def shop_menu(self, menu):
		return read(get_menu_tree(menu, enabled_only=True))

	def test_the_shop_reads_the_same_menu_after_the_move(self):
		before = self.shop_menu(self.own)

		copy = move_to_site_menus()[self.own]

		self.assertEqual(self.shop_menu(copy), before)
		self.assertEqual(frappe.db.get_single_value(*SLOT), copy)

	def test_a_moved_menu_follows_the_erp(self):
		copy = move_to_site_menus()[self.own]

		self.switch(self.tents, weightage=10)

		hire = self.shop_menu(copy)[0]
		self.assertEqual([entry[0] for entry in hire[3]], [self.tents, self.chairs])

	def test_a_branch_with_a_switched_off_category_follows_the_erp_too(self):
		self.switch(self.chairs, show_in_website=0)
		before = self.shop_menu(self.own)

		copy = move_to_site_menus()[self.own]

		self.assertEqual(self.shop_menu(copy), before)
		stools = self.make_group("Stools", self.parent)
		self.refresh()
		hire = self.shop_menu(copy)[0]
		self.assertIn(stools, [entry[0] for entry in hire[3]])

	@contextmanager
	def redraws(self):
		"""How many times the site is drawn again: its settings saved, every page out of the cache."""
		from builder.site_menu import CONFIG

		with patch.object(type(frappe.get_single(CONFIG)), "clear_website_cache") as told:
			yield told

	def test_a_whole_menu_draws_the_site_again_once_made_or_removed(self):
		# each entry did: 2.8 seconds apiece on a shop of 230 categories
		with self.redraws() as told:
			copy = copy_menu(self.own)
		self.assertGreater(frappe.db.count("Site Menu", {"parent_site_menu": copy}), 1)
		self.assertEqual(told.call_count, 1)

		with self.redraws() as told:
			forget_copies((self.own,))
		self.assertFalse(frappe.db.exists("Site Menu", copy))
		self.assertEqual(told.call_count, 1)

	def test_a_menu_removed_leaves_no_note_of_its_copy(self):
		note = {"defkey": MOVED + self.own}
		copy_menu(self.own)
		self.assertTrue(frappe.db.exists("DefaultValue", note))

		forget_copies((self.own,))

		self.assertFalse(frappe.db.exists("DefaultValue", note))

	def test_the_shop_forgets_the_pages_once_too_and_again_once_the_menu_is_saved(self):
		self.enterContext(patch.object(frappe.db, "after_commit", CallbackManager()))
		with self.redraws(), patch("frappe.website.utils.clear_website_cache") as forgotten:
			for change in (lambda: copy_menu(self.own), lambda: forget_copies((self.own,))):
				change()
				self.assertFalse(forgotten.called)  # the Builder does it, at the end
				frappe.db.after_commit.run()
				self.assertEqual(forgotten.call_count, 1)
				forgotten.reset_mock()

	def test_what_the_shop_keeps_in_memory_is_forgotten_once_the_menu_is_saved(self):
		self.enterContext(patch.object(frappe.db, "after_commit", CallbackManager()))
		copy_menu(self.own)
		before = dict(get_epochs())

		frappe.db.after_commit.run()

		for domain in ("catalog", "shop"):
			self.assertGreater(get_epochs()[domain], before[domain])

	def test_a_menu_that_could_not_be_made_leaves_the_builder_as_it_was(self):
		entry = "commera.commera_ecommerce.doctype.commera_menu.site_menus.carry_words"
		with patch(entry, side_effect=ValueError), self.assertRaises(ValueError):
			copy_menu(self.own)

		self.assertFalse(frappe.flags.site_menu_filling)
		with self.redraws() as told:
			frappe.get_doc({"doctype": "Site Menu", "title": f"By hand {self.suffix}"}).insert()
		self.assertEqual(told.call_count, 1)

	def test_a_menu_of_nothing_new_draws_nothing_again(self):
		move_to_site_menus()

		with self.redraws() as told:
			move_to_site_menus()
			forget_copies(("ZZ no such menu",))

		self.assertEqual(told.call_count, 0)

	def test_a_second_move_makes_nothing_twice(self):
		first = move_to_site_menus()
		menus = frappe.db.count("Site Menu")

		second = move_to_site_menus()

		self.assertEqual(second, first)
		self.assertEqual(frappe.db.count("Site Menu"), menus)

	def test_a_move_that_was_undone_is_made_again(self):
		# a migrate that fails after the move rolls it back: the mark of the move must not outlive it
		frappe.db.savepoint("undone_move")
		move_to_site_menus()
		frappe.db.get_default("currency")  # anything read after the move fills the cache of the defaults
		frappe.db.rollback(save_point="undone_move")

		copy = move_to_site_menus().get(self.own)

		self.assertTrue(copy and frappe.db.exists("Site Menu", copy))

	def test_a_shop_installed_before_gets_its_menus_moved_by_a_patch(self):
		# nothing else runs the move on a site already installed, and its old menu screens are gone
		self.assertIn("commera.patches.move_shop_menus_to_the_site", read_patches())

		frappe.get_attr("commera.patches.move_shop_menus_to_the_site.execute")()

		copy = frappe.db.get_single_value(*SLOT)
		self.assertNotEqual(copy, self.own)
		self.assertTrue(frappe.db.exists("Site Menu", copy))

	def test_the_site_editor_is_told_where_the_shop_shows_a_menu(self):
		from commera import hooks
		from commera.site_menu_links import shop_places

		copy = move_to_site_menus()[self.own]

		self.assertEqual(shop_places().get(copy), frappe._("Menu of the shop"))
		self.assertIn("commera.site_menu_links.shop_places", hooks.site_menu_places)

	def test_the_translations_screen_no_longer_offers_the_shops_old_menus(self):
		from commera.api.admin import translations

		# a shop that holds its own languages: the screen that lists every resource
		with patch("commera.localization.theme_store.get_store", return_value=None):
			offered = [resource["type"] for resource in translations.get_overview()["resources"]]

		self.assertIn("footer_link", offered)
		self.assertNotIn("menu", offered)

	def test_the_themes_screen_offers_and_takes_the_sites_menus(self):
		from commera.api.admin.theme import build_menu_group, save_menu_slots

		copy = move_to_site_menus()[self.own]

		header = build_menu_group()["fields"][0]
		self.assertEqual((header["fieldname"], header["value"]), ("header_menu", copy))
		self.assertIn(copy, header["options"].split("\n"))
		save_menu_slots({"header_menu": copy})
