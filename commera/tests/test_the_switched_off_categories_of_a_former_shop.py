# //// Neoffice — added file (no upstream equivalent)
"""In the former shop a category switched off closed itself and nothing below. Taken over, it closed its whole branch: a shop
whose top category was off lost nearly every category, its filter, and the old addresses of those categories."""

from unittest.mock import patch

import frappe

from commera import site_menu_links
from commera.commera_b2b.reseller_catalogues import choice
from commera.commera_ecommerce.doctype.commera_menu import commera_menu
from commera.patches import carry_the_categories_of_the_former_shop
from commera.site_menu_links import category_branches
from commera.tests.test_closed_categories import ClosedCase
from commera.webshop_catalog import (
	carriers,
	category_pages,
	closed_categories,
	listing,
	migration,
	takeover,
)


class FormerCase(ClosedCase):
	"""« Hire » is not shown and holds « Tents » and « Chairs », which are; « Lamps » and « Bulbs » below it are both off."""

	def setUp(self):
		super().setUp()
		self.outdoor = None
		self.lamps = self.make_group("Lamps", is_group=1)
		self.bulbs = self.make_group("Bulbs", self.lamps)
		for group in (self.parent, self.lamps, self.bulbs):
			frappe.db.set_value("Item Group", group, "show_in_website", 0)
		self.journal = {}
		self.refresh()

	def move_under_outdoor(self):
		"""« Hire » goes under a category that is shown."""
		self.outdoor = self.make_group("Outdoor", is_group=1)
		group = frappe.get_doc("Item Group", self.parent)
		group.parent_item_group = self.outdoor
		group.save()

	def take_over(self):
		"""The step of the takeover that brings the categories."""
		done = migration.run_categories(self.journal, [], {})
		self.refresh()
		return done

	def drawn(self):
		"""{category: the one it is drawn under} of what a visitor sees among ours."""
		found = {}

		def walk(nodes, above):
			for node in nodes:
				found[node["group"]] = above
				walk(node["children"], node["group"])

		walk(category_pages.get_tree(), None)
		ours = (self.outdoor, self.parent, self.tents, self.chairs, self.lamps, self.bulbs)
		return {group: above for group, above in found.items() if group in ours}


class TestTheCategoriesOfTheFormerShop(FormerCase):
	def test_a_visitor_sees_the_categories_he_saw(self):
		self.take_over()

		self.assertEqual(self.drawn(), {self.tents: None, self.chairs: None})
		for group in (self.tents, self.chairs):
			self.assertEqual(self.get_facet(group)["count"], 1)
			self.assertEqual(self.visit(category=self.handle_of(group)).status_code, 200)
		self.assertIsNone(self.get_facet(self.parent))
		self.assertEqual(self.leads_to(category=self.handle_of(self.parent)), (302, "/products", {}))
		hidden = category_pages.get_hidden_groups()
		self.assertEqual(
			hidden & {self.parent, self.tents, self.chairs, self.lamps, self.bulbs},
			{self.parent, self.lamps, self.bulbs},
		)

	def test_they_are_drawn_under_the_first_category_above_that_is_shown(self):
		self.move_under_outdoor()
		self.take_over()

		self.assertEqual(
			self.drawn(), {self.outdoor: None, self.tents: self.outdoor, self.chairs: self.outdoor}
		)
		self.assertEqual(self.get_facet(self.outdoor)["count"], 2)
		held = category_branches([self.outdoor])[self.outdoor]
		self.assertEqual({node["value"] for node in held}, {self.tents, self.chairs})
		offered = {row.name: row.parent for row in choice.get_groups()}
		self.assertEqual(offered[self.tents], self.outdoor)
		self.assertNotIn(self.parent, offered)

	def test_the_menu_the_takeover_makes_says_the_same(self):
		self.move_under_outdoor()
		self.take_over()

		above = {
			row.title: row.parent_commera_menu
			for row in frappe.get_all(
				"Commera Menu",
				filters={"title": ("in", [self.outdoor, self.tents, self.parent])},
				fields=["title", "parent_commera_menu"],
			)
		}
		self.assertEqual(set(above), {self.outdoor, self.tents})
		self.assertEqual(
			frappe.db.get_value(commera_menu.MENU_DOCTYPE, above[self.tents], "title"), self.outdoor
		)

	def test_a_rollback_forgets_them(self):
		self.take_over()
		renamed = frappe.rename_doc("Item Group", self.parent, f"{self.parent} Plus")
		migration.undo_categories(self.journal)
		self.refresh()

		self.assertEqual(carriers.get_carriers() & {self.parent, renamed}, set())

	def test_a_product_followed_before_the_takeover_settles_nothing(self):
		"""While the former shop still serves, a save of a Website Item plays this step for its product."""
		frappe.db.set_value("Item Group", self.parent, "show_in_website", 1)
		with patch.dict(frappe.flags, {migration.FOLLOW_FLAG: True}):
			self.take_over()
		frappe.db.set_value("Item Group", self.parent, "show_in_website", 0)

		self.take_over()

		self.assertEqual(self.drawn(), {self.tents: None, self.chairs: None})


class TestTheSwitchKeepsItsMeaning(FormerCase):
	"""What the merchant switches off since closes its whole branch, as it does in any shop."""

	def test_the_category_that_only_carried_the_others(self):
		self.take_over()
		self.set_shown(self.parent, 1)
		self.assertEqual(self.drawn()[self.tents], self.parent)

		self.set_shown(self.parent, 0)

		self.assertEqual(self.drawn(), {})
		self.assertEqual(self.leads_to(category=self.handle_of(self.tents)), (302, "/products", {}))

	def test_a_category_above_it(self):
		self.move_under_outdoor()
		self.take_over()

		self.set_shown(self.outdoor, 0)

		self.assertEqual(self.drawn(), {})
		self.assertIsNotNone(closed_categories.get_way_out(self.handle_of(self.tents), []))

	def test_one_of_those_it_carries(self):
		self.take_over()

		self.set_shown(self.tents, 0)

		self.assertEqual(self.drawn(), {self.chairs: None})

	def test_another_save_of_the_category_changes_nothing(self):
		self.take_over()
		with self.set_user(self.keeper):
			frappe.get_doc("Item Group", self.parent).save()
		self.refresh()

		self.assertEqual(self.drawn(), {self.tents: None, self.chairs: None})

	def test_a_save_that_sends_the_switch_as_a_text(self):
		self.take_over()
		with self.set_user(self.keeper):
			group = frappe.get_doc("Item Group", self.parent)
			group.show_in_website = "0"
			group.save()
		self.refresh()

		self.assertEqual(self.drawn(), {self.tents: None, self.chairs: None})

	def test_what_he_switched_off_since_stays_so_at_the_next_takeover(self):
		self.set_shown(self.parent, 1)
		self.take_over()
		self.set_shown(self.parent, 0)

		self.take_over()

		self.assertEqual(self.drawn(), {})


class TestAShopTakenOverBefore(FormerCase):
	"""Its journal says which categories the former shop showed: the others that are off were off there."""

	def take_over_as_before(self):
		self.take_over()
		self.journal["categories"].pop(carriers.LOOKED_AT, None)
		frappe.db.set_value("Item Group", {"name": ("is", "set")}, carriers.FIELD, 0)
		self.refresh()

	def update(self):
		if self.journal.get("categories"):
			self.journal.setdefault(takeover.FIRST_STEP, {})
		migration.save_journal(self.journal)
		carry_the_categories_of_the_former_shop.execute()
		self.journal = migration.get_journal()
		self.refresh()

	def test_an_update_brings_its_categories_back(self):
		self.take_over_as_before()
		self.assertEqual(self.drawn(), {})

		self.update()

		self.assertEqual(self.drawn(), {self.tents: None, self.chairs: None})

	def test_the_pages_and_the_sitemaps_already_drawn_are_drawn_again(self):
		self.take_over_as_before()
		with (
			patch.object(site_menu_links, "forget_the_pages") as pages,
			patch.object(category_pages, "forget_the_sitemaps") as sitemaps,
		):
			self.update()

		pages.assert_called_once()
		sitemaps.assert_called_once()

	def test_one_the_merchant_switched_off_since_stays_closed(self):
		frappe.db.set_value("Item Group", self.parent, "show_in_website", 1)
		self.take_over_as_before()
		self.set_shown(self.parent, 0)

		self.update()

		self.assertEqual(self.drawn(), {})

	def test_a_collection_that_bears_its_name_says_nothing_of_it(self):
		"""One the former shop kept as a selection of products, on its own page."""
		self.take_over_as_before()
		collection = frappe.db.get_value("Commera Collection", {"title": self.parent})
		if not collection:
			collection = frappe.get_doc({"doctype": "Commera Collection", "title": self.parent}).insert().name
		frappe.db.set_value("Commera Collection", collection, listing.GROUP_FIELD, listing.COLLECTION_GROUP)
		self.journal["categories"].setdefault("filled", []).append([collection, listing.GROUP_FIELD])

		self.update()

		self.assertLessEqual({self.tents, self.chairs}, set(self.drawn()))

	def test_a_shop_not_taken_over_yet_is_left_to_its_takeover(self):
		for journal in ({}, {"categories": {"filled": []}}):
			with self.subTest(journal=journal):
				migration.save_journal(journal)
				carry_the_categories_of_the_former_shop.execute()
				self.refresh()

				self.assertNotIn(carriers.LOOKED_AT, migration.get_journal().get("categories", {}))
				self.assertEqual(self.drawn(), {})
