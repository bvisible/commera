# Copyright (c) 2026, company@bwhstudios.com and Contributors
# See license.txt

import frappe

from commera.commera_ecommerce.doctype.commera_menu import legacy_menus
from commera.commera_ecommerce.doctype.commera_menu.commera_menu import (
	FOOTER,
	HEADER,
	MENU_DOCTYPE,
	THEME_SETTINGS,
	create_menu,
	get_entry_count,
	get_menu_tree,
)
from commera.commera_ecommerce.doctype.commera_menu.site_menus import copy_of  # //// Neoffice
from commera.localization.content import register
from commera.patches import create_menus_from_categories_and_footer
from commera.tests.test_commera_menu import (  # //// Neoffice — NO_SITE_MENUS
	NO_SITE_MENUS,
	PREFIX,
	CommeraMenuTestCase,
	find_by_label,
)

# Columns of the category tree a site had before collections became flat lists. A site that never had it lacks them.
LEGACY_COLUMNS = {
	"category_name": "varchar(140)",
	"display_name": "varchar(140)",
	"parent_commera_collection": "varchar(140)",
	"show_in_menu": "int(1) not null default 0",
	"display_order": "int(11) not null default 0",
	"lft": "int(11) not null default 0",
	"rgt": "int(11) not null default 0",
	"link_type": "varchar(140)",
	"link_url": "varchar(140)",
}


def add_missing_legacy_columns():
	missing = [name for name in LEGACY_COLUMNS if not frappe.db.has_column(legacy_menus.CATEGORY, name)]
	for name in missing:
		frappe.db.sql_ddl(
			f"alter table `tab{legacy_menus.CATEGORY}` add column `{name}` {LEGACY_COLUMNS[name]}"
		)
	frappe.client_cache.delete_value(f"table_columns::tab{legacy_menus.CATEGORY}")
	return missing


def drop_legacy_columns(columns):
	if columns:
		frappe.db.drop_columns(legacy_menus.CATEGORY, columns)
		frappe.client_cache.delete_value(f"table_columns::tab{legacy_menus.CATEGORY}")


class TestMenuPatch(CommeraMenuTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		# //// Neoffice — a fresh site has no category tree columns; the DDL here commits, so it runs before any test.
		cls.addClassCleanup(drop_legacy_columns, add_missing_legacy_columns())

	def make_category_tab(self):
		self.category_rows = 0
		tab = self.insert_category_row(f"{PREFIX} Tab {self.tag}", route_slug=f"test_cm_tab_{self.tag}")
		column = self.insert_category_row(f"{PREFIX} Column {self.tag}", parent=tab, display_order=1)
		self.insert_category_row(f"{PREFIX} Url {self.tag}", parent=column, link_type="URL", link_url="/sale")
		self.insert_category_row(f"{PREFIX} Hidden {self.tag}", parent=tab, display_order=2, enabled=0)
		return tab

	def insert_category_row(self, label, parent=None, display_order=0, enabled=1, **values):
		name = frappe.generate_hash(length=10)
		self.category_rows += 1
		row = {
			"name": name,
			"title": label,
			"category_name": label,
			"display_name": label,
			"parent_commera_collection": parent,
			"show_in_menu": 1,
			"enabled": enabled,
			"display_order": display_order,
			"lft": 10**7 + self.category_rows,
			"rgt": 10**7 + self.category_rows,
			**values,
		}
		category = frappe.qb.DocType("Commera Collection")
		frappe.qb.into(category).columns(*row).insert(*row.values()).run()
		return name

	def make_footer_section(self, title, links, enabled=1):
		section = frappe.new_doc("Footer Section Config")
		section.section_title = title
		section.enabled = 1
		for order, (label, url) in enumerate(links, start=1):
			section.append(
				"footer_links", {"link_label": label, "link_url": url, "link_order": order, "enabled": 1}
			)
		section.insert()
		settings = frappe.get_doc("Commera Settings")
		settings.append(
			"footer_sections", {"footer_section": section.name, "section_order": 99, "enabled": enabled}
		)
		settings.save()
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		return section

	def test_the_category_menu_is_copied_with_its_order_nesting_and_links(self):
		tab = self.make_category_tab()
		menu = create_menu(f"{PREFIX} {self.tag}", HEADER).name

		legacy_menus.copy_category_menu(menu)

		copied = get_menu_tree(menu)
		self.assertEqual(
			[node["label"] for node in copied],
			[node["label"] for node in legacy_menus.get_category_menu_tree()],
		)
		copied_tab = find_by_label(copied, f"{PREFIX} Tab {self.tag}")
		self.assertEqual((copied_tab["link_type"], copied_tab["collection"]), ("Collection", tab))
		self.assertEqual(copied_tab["href"], f"/products?category=test_cm_tab_{self.tag}")
		self.assertEqual(
			[child["label"] for child in copied_tab["children"]],
			[f"{PREFIX} Column {self.tag}", f"{PREFIX} Hidden {self.tag}"],
		)
		self.assertFalse(copied_tab["children"][1]["visible"])
		url_entry = find_by_label(copied, f"{PREFIX} Url {self.tag}")
		self.assertEqual((url_entry["link_type"], url_entry["href"]), ("URL", "/sale"))

	def test_footer_sections_become_columns_of_links_with_their_translations(self):
		section = self.make_footer_section(
			f"{PREFIX} Help {self.tag}", [("Returns", "/returns"), ("Contact", "/contact")]
		)
		register("Footer Section Config", section.name, "section_title", "ar", "مساعدة")
		menu = create_menu(f"{PREFIX} {self.tag}", FOOTER).name

		legacy_menus.copy_footer_sections(menu)

		column = find_by_label(get_menu_tree(menu), f"{PREFIX} Help {self.tag}")
		self.assertEqual(
			[(link["label"], link["link_type"]) for link in column["children"]],
			[("Returns", "URL"), ("Contact", "URL")],
		)
		self.assertEqual(
			frappe.db.get_value(
				"Commera Content Translation",
				{"reference_doctype": MENU_DOCTYPE, "reference_name": column["name"], "language": "ar"},
				"translated_value",
			),
			"مساعدة",
		)

	def test_a_disabled_footer_section_is_copied_hidden(self):
		self.make_footer_section(f"{PREFIX} Off {self.tag}", [("Link", "/link")], enabled=0)
		menu = create_menu(f"{PREFIX} {self.tag}", FOOTER).name

		legacy_menus.copy_footer_sections(menu)

		self.assertFalse(find_by_label(get_menu_tree(menu), f"{PREFIX} Off {self.tag}")["visible"])

	def test_no_footer_sections_leaves_an_empty_footer_menu(self):
		settings = frappe.get_doc("Commera Settings")
		settings.footer_sections = []
		settings.save()
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		menu = create_menu(f"{PREFIX} {self.tag}", FOOTER).name

		legacy_menus.copy_footer_sections(menu)

		self.assertEqual(get_entry_count(menu), 0)

	def test_the_patch_runs_twice_without_duplicating_and_points_empty_slots_at_its_menus(self):
		# //// Neoffice — the places point at menus of the site, which the upstream Builder does not have
		if not frappe.db.exists("DocType", "Site Menu"):
			self.skipTest(NO_SITE_MENUS)
		frappe.db.set_single_value(THEME_SETTINGS, {"header_menu": None, "footer_menu": None})
		self.reset_caches()

		create_menus_from_categories_and_footer.execute()
		first = count_menus()
		create_menus_from_categories_and_footer.execute()

		self.assertEqual(count_menus(), first)
		settings = frappe.get_doc(THEME_SETTINGS)
		# //// Neoffice — the places point at the copies among the site's menus
		self.assertEqual(
			frappe.db.get_value("Site Menu", settings.header_menu, "title"), legacy_menus.MAIN_MENU
		)
		# //// Neoffice — the footer's copy too
		self.assertEqual(
			frappe.db.get_value("Site Menu", settings.footer_menu, "title"), legacy_menus.FOOTER_MENU
		)

	def test_the_patch_leaves_a_slot_the_merchant_already_picked(self):
		# //// Neoffice — the places point at menus of the site, which the upstream Builder does not have
		if not frappe.db.exists("DocType", "Site Menu"):
			self.skipTest(NO_SITE_MENUS)
		mine = create_menu(f"{PREFIX} {self.tag}", HEADER).name
		frappe.db.set_single_value(THEME_SETTINGS, "header_menu", mine)
		self.reset_caches()

		create_menus_from_categories_and_footer.execute()

		# //// Neoffice — the merchant's pick stays, as its copy among the site's menus
		self.assertEqual(frappe.db.get_single_value(THEME_SETTINGS, "header_menu"), copy_of(mine))


def count_menus():
	return (
		frappe.db.count(MENU_DOCTYPE, {"parent_commera_menu": ("is", "not set")}),
		frappe.db.count(MENU_DOCTYPE),
	)
