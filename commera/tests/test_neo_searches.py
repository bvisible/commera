# //// Neoffice — added file (no upstream equivalent): the lists of the dashboard, searched in every spelling, still count and turn pages.
"""What stands at upstream's addresses (api/admin/neo_searches.py) finds a name in every way it is written
(test_a_search_finds_every_spelling.py). Here, that it answers as upstream does: its totals, tabs, order, pages and refusals."""

from itertools import product
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, now_datetime

from commera.api.admin import navigation, reviews
from commera.search import spellings
from commera.search.spelling_fixtures import BUYER, OWNER, EverySpelling, at, make_buyer, make_owner, put
from commera.tests.test_admin_theme import STARTER_THEME as THEME
from commera.tests.test_dashboard_refuses_the_others import acting_as

# One word, as it may be written. The letter keeps the names apart: for the database « œ » and « oe » are one.
DISHES = ("Zzroesti A", "Zzrösti B", "Zzrœsti C")


class TestTheDashboardsSearches(EverySpelling, IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.addClassCleanup(frappe.clear_cache)
		make_owner()
		make_buyer()
		for at_row, dish in enumerate(DISHES):
			put("Brand", dish, brand=dish)
			put("Shop Web Page", dish, route=f"zz-dish-{at_row}", content="Zz", published=int(at_row < 2))
			put(
				"Commera Menu",
				f"zz-menu-{at_row}",
				title=dish,
				enabled=1,
				lft=9001 + 2 * at_row,
				rgt=9002 + 2 * at_row,
			)
			frappe.db.set_value(
				"Commera Menu", f"zz-menu-{at_row}", "menu_type", "Footer" if at_row else "Header"
			)
			put(
				"File",
				f"zz-photo-{at_row}",
				file_name=f"{dish}.png",
				file_url=f"/files/zz-{at_row}.png",
				file_type="PNG",
			)
			put(
				"Product Review",
				f"ZZ-REVIEW-{at_row}",
				rating=(4, 5, 3)[at_row],
				review_title=dish,
				is_published=int(at_row > 0),
			)
			# the first is the latest, and Frappe lists somebody the files that are theirs
			written_on = add_days(now_datetime(), -at_row)
			frappe.db.set_value("File", f"zz-photo-{at_row}", {"creation": written_on, "owner": OWNER})
			frappe.db.set_value("Product Review", f"ZZ-REVIEW-{at_row}", "creation", written_on)

	def ask(self, address, *args, **kwargs):
		with acting_as(OWNER):
			return at(address)(*args, **kwargs)

	def test_the_reviews_are_counted_and_ordered_whatever_the_spelling(self):
		def listed(**asked):
			answer = self.ask("reviews.get_reviews", search="zzroesti", **asked)
			self.assertEqual(answer["tab_counts"], {"unpublished": 1, "published": 2})
			return [row["review_title"] for row in answer["reviews"]], answer["total"]

		self.assertEqual(listed(), (["Zzroesti A"], 1))
		self.assertEqual(listed(tab="published"), (["Zzrösti B", "Zzrœsti C"], 2))
		self.assertEqual(listed(tab="published", sort_order="asc"), (["Zzrœsti C", "Zzrösti B"], 2))
		self.assertEqual(
			listed(tab="published", sort_by="rating", sort_order="asc"), (["Zzrœsti C", "Zzrösti B"], 2)
		)
		self.assertEqual(listed(tab="published", page_length=1), (["Zzrösti B"], 2))
		self.assertEqual(listed(tab="published", page_length=1, start=1), (["Zzrœsti C"], 2))

		five_stars = self.ask("reviews.get_reviews", "published", "zzroesti", conditions=[["rating", "=", 5]])
		self.assertEqual(
			(five_stars["total"], five_stars["tab_counts"]), (1, {"unpublished": 0, "published": 1})
		)

	def test_the_photos_turn_their_pages_whatever_the_spelling(self):
		def listed(start):
			answer = self.ask("files.get_image_files", "zzroesti", start, 2)
			return [row["file_name"] for row in answer["files"]], answer["has_more"]

		first, more = listed(0)
		last, no_more = listed(2)
		self.assertEqual(
			(first[0], len(first), more, len(last), no_more), ("Zzroesti A.png", 2, True, 1, False)
		)
		self.assertEqual({*first, *last}, {f"{dish}.png" for dish in DISHES})

	def test_the_pages_are_counted_in_their_tabs_whatever_the_spelling(self):
		for tab, dishes in (("all", DISHES), ("published", DISHES[:2]), ("unpublished", DISHES[2:])):
			with self.subTest(tab):
				answer = self.ask("pages.get_pages", "zzroesti", tab)
				self.assertEqual({row["name"] for row in answer["pages"]}, set(dishes))
				self.assertEqual(answer["total"], len(dishes))
				self.assertEqual(answer["tab_counts"], {"all": 3, "published": 2, "unpublished": 1})
		self.assertEqual(self.ask("pages.get_pages", "zz-dish-1")["total"], 1, "by its address")
		whole = self.ask("pages.get_pages")
		self.assertEqual(
			{key: type(value) for key, value in whole.items()},
			{key: type(value) for key, value in answer.items()},
		)

	def test_the_menus_are_counted_by_their_kind_whatever_the_spelling(self):
		answer = self.ask("menus.list_menus", search="zzroesti")
		# by title, as the database sorts them
		self.assertEqual([row["title"] for row in answer["menus"]], ["Zzroesti A", "Zzrœsti C", "Zzrösti B"])
		self.assertEqual((answer["total"], answer["tab_counts"]), (3, {"Header": 1, "Footer": 2}))
		second = self.ask("menus.list_menus", "Footer", "zzroesti", 1, 1)
		self.assertEqual(([row["title"] for row in second["menus"]], second["total"]), (["Zzrösti B"], 2))

	def test_a_theme_is_tried_on_a_page_or_a_collection_whatever_the_spelling(self):
		rows = [
			{"handle": f"zz-{at_row}", "title": dish, "image": None} for at_row, dish in enumerate(DISHES)
		]
		others = [
			{"handle": f"other-{number}", "title": f"Zzother {number}", "image": None} for number in range(30)
		]
		listed = [*others, *rows]
		with patch("commera.shop_themes.preview_entries.catalog.list_collections", return_value=listed):
			whole = self.ask("theme_layout.get_preview_entries", THEME, "products")
			found = self.ask("theme_layout.get_preview_entries", THEME, "products", "zzroesti")
			many = self.ask("theme_layout.get_preview_entries", THEME, "products", "zzother", 20)
		self.assertEqual(
			(whole["entries"][0]["value"], whole["has_more"]), ("", True), "all the products first"
		)
		self.assertEqual([row["title"] for row in found["entries"]], list(DISHES))
		self.assertEqual((found["has_more"], found["current"]), (False, whole["current"]))
		self.assertEqual((len(many["entries"]), many["has_more"]), (10, False))

		pages = self.ask("theme_layout.get_preview_entries", THEME, "page", "zzroesti")
		self.assertEqual(
			{row["title"] for row in pages["entries"]}, set(DISHES[:2]), "the two that are online"
		)

	def test_a_picker_offers_what_is_typed_first_and_each_name_once(self):
		options = self.ask("navigation.get_link_options", "Brand", "zzroesti")
		self.assertEqual(options[0], {"label": "Zzroesti A", "value": "Zzroesti A"})
		self.assertEqual(sorted(row["value"] for row in options), sorted(DISHES))
		self.assertEqual(self.ask("navigation.get_link_options", "Brand", "zzmeier"), [])

	def test_a_site_without_the_theme_is_answered_as_upstream_does(self):
		with patch.object(spellings, "rule", return_value=None):
			for ours, theirs, asked in (
				("navigation.get_link_options", navigation.get_link_options, ("Brand", "zzrosti")),
				("reviews.get_reviews", reviews.get_reviews, ("published", "zzrosti")),
			):
				with self.subTest(ours):
					answer = self.ask(ours, *asked)
					self.assertEqual(answer, theirs(*asked))
					self.assertNotIn("Zzroesti", str(answer))

	def test_who_may_not_read_a_list_is_refused_its_search(self):
		asked = {
			"customer_emails.get_email_template_options": ("zz",),
			"discounts.search_targets": ("Customer", "zz"),
			"files.get_image_files": ("zz",),
			"integrations.get_link_options": ("Customer Group", "zz"),
			"menus.list_menus": ("all", "zz"),
			"navigation.get_link_options": ("Brand", "zz"),
			"pages.get_pages": ("zz",),
			"reviews.get_reviews": ("published", "zz"),
			"settings.get_link_options": ("Warehouse", "zz"),
			"theme_layout.get_preview_entries": (THEME, "page", "zz"),
		}
		self.assertEqual(frappe.db.get_value("User", BUYER, "user_type"), "Website User")
		for who, (address, arguments) in product(("Guest", BUYER), asked.items()):
			with self.subTest(address, who=who), acting_as(who):
				self.assertRaises(frappe.PermissionError, at(address), *arguments)
