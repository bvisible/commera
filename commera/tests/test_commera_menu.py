# Copyright (c) 2026, company@bwhstudios.com and Contributors
# See license.txt

import frappe
from frappe.tests import IntegrationTestCase

from commera.api.admin import menus, theme
from commera.commera_ecommerce.doctype.commera_menu import commera_menu
from commera.commera_ecommerce.doctype.commera_menu.commera_menu import (
	FOOTER,
	HEADER,
	THEME_SETTINGS,
	get_menu_tree,
)

# //// Neoffice — the shop's places take menus of the site
from commera.commera_ecommerce.doctype.commera_menu.menu_links import (
	clear_menu_tree_cache,
)
from commera.shop_data import get_header_data, get_storefront_menu
from commera.store_frame import get_storefront_footer

# //// Neoffice — see builder_header_support.py
from commera.tests.builder_header_support import without_builder_chrome
from commera.www import footer_editor_preview, navbar_editor_preview

PREFIX = "Test CM"
# //// Neoffice — the second CI lane runs the upstream Builder, which has no site menus
NO_SITE_MENUS = "the Builder installed here has no site menus"


class CommeraMenuTestCase(IntegrationTestCase):
	def setUp(self):
		self.tag = frappe.generate_hash(length=8)
		frappe.db.savepoint("commera_menu_test")
		self.reset_caches()

	def tearDown(self):
		frappe.db.rollback(save_point="commera_menu_test")
		self.reset_caches()

	def reset_caches(self):
		frappe.clear_document_cache(THEME_SETTINGS, THEME_SETTINGS)
		frappe.flags.commera_preview_menus = None
		clear_menu_tree_cache()

	def make_menu(self, menu_type=HEADER):
		return commera_menu.create_menu(f"{PREFIX} {menu_type} {self.tag}", menu_type).name

	def add(self, menu, label, parent=None, link_type=None, link_target=None):
		tree = menus.add_node(menu, parent, label, link_type, link_target)["menu"]
		return find_by_label(tree, label)

	def make_collection(self, label):
		collection = frappe.new_doc("Commera Collection")
		collection.title = label
		return collection.insert()

	def pick(self, **slots):
		theme.save_theme_settings(frappe.db.get_single_value(THEME_SETTINGS, "active_theme"), **slots)
		self.reset_caches()


def find_by_label(nodes, label):
	for node in nodes:
		if node["label"] == label:
			return node
		if found := find_by_label(node["children"], label):
			return found
	return None


class TestMenuEditing(CommeraMenuTestCase):
	def test_entries_nest_and_keep_the_order_they_are_moved_into(self):
		menu = self.make_menu()
		women = self.add(menu, "Women")
		men = self.add(menu, "Men")
		self.add(menu, "Dresses", parent=women["name"])

		menus.move_node(men["name"], "", 0)

		tree = menus.get_editor_data(menu)["menu"]
		self.assertEqual([node["label"] for node in tree], ["Men", "Women"])
		self.assertEqual([node["label"] for node in tree[1]["children"]], ["Dresses"])

	def test_a_header_menu_holds_three_levels_and_a_footer_two(self):
		header = self.make_menu(HEADER)
		tab = self.add(header, "Tab")
		column = self.add(header, "Column", parent=tab["name"])
		link = self.add(header, "Link", parent=column["name"])
		with self.assertRaises(frappe.ValidationError):
			self.add(header, "Too deep", parent=link["name"])

		footer = self.make_menu(FOOTER)
		footer_column = self.add(footer, "Help")
		footer_link = self.add(footer, "Returns", parent=footer_column["name"])
		with self.assertRaises(frappe.ValidationError):
			self.add(footer, "Too deep", parent=footer_link["name"])

	def test_an_entry_cannot_move_into_another_menu(self):
		first, second = self.make_menu(), self.make_menu(FOOTER)
		entry = self.add(first, "Sale")
		target = self.add(second, "Help")

		with self.assertRaises(frappe.ValidationError):
			menus.move_node(entry["name"], target["name"], 0)

	def test_deleting_an_entry_takes_its_children(self):
		menu = self.make_menu()
		tab = self.add(menu, "Tab")
		self.add(menu, "Child", parent=tab["name"])

		self.assertEqual(menus.get_delete_preview(tab["name"])["count"], 1)
		self.assertEqual(menus.delete_node(tab["name"])["menu"], [])

	# //// Neoffice — three tests of a "live" menu of the shop are gone: the shop's places name menus of the site now
	def test_the_menu_list_counts_entries(self):
		menu = self.make_menu()
		tab = self.add(menu, "Tab")
		# //// Neoffice — the shop's places take menus of the site
		self.add(menu, "Child", parent=tab["name"])

		row = next(row for row in menus.get_menus() if row["name"] == menu)
		# //// Neoffice — the shop's places take menus of the site
		self.assertEqual((row["menu_type"], row["entries"]), (HEADER, 2))

	def test_a_new_header_menu_starts_with_a_main_menu_section(self):
		header = menus.create_menu(f"{PREFIX} Seeded {self.tag}", HEADER)["name"]
		footer = menus.create_menu(f"{PREFIX} Seeded {self.tag}", FOOTER)["name"]

		self.assertEqual([node["label"] for node in get_menu_tree(header)], ["Main menu"])
		self.assertEqual(get_menu_tree(footer), [])

	def test_the_menu_list_filters_by_type_and_search(self):
		header, footer = self.make_menu(HEADER), self.make_menu(FOOTER)

		listing = menus.list_menus(tab=FOOTER, search=self.tag)
		self.assertEqual([row["name"] for row in listing["menus"]], [footer])
		self.assertEqual(listing["tab_counts"], {HEADER: 1, FOOTER: 1})
		self.assertEqual(menus.list_menus(search=self.tag, page_length=1)["total"], 2)
		self.assertIn(header, [row["name"] for row in menus.list_menus(search=self.tag)["menus"]])

	def test_a_menu_switches_type_when_its_entries_fit(self):
		menu = self.make_menu(HEADER)
		column = self.add(menu, "Help")
		self.add(menu, "Returns", parent=column["name"])

		self.assertEqual(menus.set_menu_type(menu, FOOTER)["max_depth"], 2)

		menus.set_menu_type(menu, HEADER)
		self.add(menu, "Deep", parent=find_by_label(get_menu_tree(menu), "Returns")["name"])
		with self.assertRaises(frappe.ValidationError):
			menus.set_menu_type(menu, FOOTER)

	def test_switching_to_a_footer_moves_deep_entries_up_into_their_column(self):
		menu = self.make_menu(HEADER)
		tab = self.add(menu, "Women")
		column = self.add(menu, "Clothing", parent=tab["name"])
		self.add(menu, "Dresses", parent=column["name"])

		self.assertEqual(menus.get_type_change_preview(menu, FOOTER)["entries_to_move"], 1)
		menus.set_menu_type(menu, FOOTER, move_entries_up=1)

		tree = get_menu_tree(menu)
		self.assertEqual([child["label"] for child in tree[0]["children"]], ["Clothing", "Dresses"])
		self.assertEqual(menus.get_type_change_preview(menu, FOOTER)["entries_to_move"], 0)

	# //// Neoffice — test_a_live_menu_keeps_its_type is gone: no Commera Menu is "live" now,
	# the shop's places take menus of the site.
	def test_a_slot_holds_only_a_top_level_menu_of_its_own_type(self):
		footer = self.make_menu(FOOTER)
		entry = self.add(self.make_menu(HEADER), "Tab")["name"]
		settings = frappe.get_doc(THEME_SETTINGS)
		for menu in (footer, entry):
			settings.header_menu = menu
			self.assertRaises(frappe.ValidationError, settings.save)

		# A menu stored in the wrong slot before this check is still live, so it keeps its type.
		frappe.db.set_single_value(THEME_SETTINGS, "header_menu", footer)
		self.reset_caches()
		self.assertRaises(frappe.ValidationError, menus.set_menu_type, footer, HEADER)

	# //// Neoffice — the shop's places take menus of the site: a spare menu is the only kind left to delete here
	def test_a_spare_menu_is_deleted_with_its_entries(self):
		spare = self.make_menu()
		self.add(spare, "Tab")
		# //// Neoffice — the shop's places take menus of the site

		menus.delete_menu(spare)

		self.assertFalse(frappe.db.exists("Commera Menu", {"parent_commera_menu": spare}))
		self.assertFalse(frappe.db.exists("Commera Menu", spare))

	def test_a_menu_needs_a_type(self):
		with self.assertRaises(frappe.ValidationError):
			menus.create_menu(f"{PREFIX} {self.tag}", "Sidebar")


class TestMenuLinks(CommeraMenuTestCase):
	def test_a_collection_entry_opens_the_collection_and_carries_its_handle(self):
		collection = self.make_collection("Summer")
		# //// Neoffice — the shop's places take menus of the site
		entry = self.add(
			self.make_menu(),
			"Summer",
			link_type="Collection",
			link_target=collection.name,
		)

		self.assertEqual(entry["href"], f"/products?category={collection.route_slug}")
		self.assertEqual(entry["route_slug"], collection.route_slug)
		self.assertEqual(entry["link_label"], "Summer")

	def test_a_page_entry_shows_only_once_the_page_is_published(self):
		page = frappe.new_doc("Shop Web Page")
		page.name = f"{PREFIX} Page {self.tag}"
		page.published = 0
		page.content = "<p>Returns within 30 days.</p>"
		page.insert()
		menu = self.make_menu()
		self.add(menu, "Returns", link_type="Page", link_target=page.name)

		self.assertIsNone(find_by_label(get_menu_tree(menu, enabled_only=True), "Returns"))

		page.db_set("published", 1)
		clear_menu_tree_cache()
		entry = find_by_label(get_menu_tree(menu, enabled_only=True), "Returns")
		self.assertEqual(entry["href"], f"/page/{page.route}")

	def test_an_item_group_entry_under_a_collection_tab_filters_inside_the_tab(self):
		collection = self.make_collection("Women")
		menu = self.make_menu()
		tab = self.add(menu, "Women", link_type="Collection", link_target=collection.name)
		# //// Neoffice — the shop's places take menus of the site
		self.add(
			menu,
			"All",
			parent=tab["name"],
			link_type="Item Group",
			link_target=["All Item Groups"],
		)

		child = find_by_label(get_menu_tree(menu), "All")
		self.assertTrue(child["href"].startswith(f"/products?category={collection.route_slug}&subcategory="))

	def test_a_script_url_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			# //// Neoffice — the shop's places take menus of the site
			self.add(
				self.make_menu(),
				"Bad",
				link_type="URL",
				link_target="javascript:alert(1)",
			)

	def test_switching_the_link_type_clears_the_old_target(self):
		collection = self.make_collection("Old")
		# //// Neoffice — the shop's places take menus of the site
		entry = self.add(
			self.make_menu(),
			"Entry",
			link_type="Collection",
			link_target=collection.name,
		)

		menus.update_node(entry["name"], link_type="URL", link_target="https://example.com")

		values = frappe.db.get_value("Commera Menu", entry["name"], ["link_collection", "link_url"])
		self.assertEqual(values, (None, "https://example.com"))

	def test_each_target_link_type_needs_a_target(self):
		menu = self.make_menu()
		for link_type in ("Collection", "Product", "Page"):
			# //// Neoffice — the shop's places take menus of the site
			with (
				self.subTest(link_type=link_type),
				self.assertRaises(frappe.ValidationError),
			):
				self.add(menu, f"Entry {link_type}", link_type=link_type, link_target="")

	def test_a_hidden_entry_takes_its_children_off_the_storefront(self):
		menu = self.make_menu()
		tab = self.add(menu, "Tab")
		self.add(menu, "Child", parent=tab["name"])

		menus.set_visibility(tab["name"], 0)

		self.assertEqual(get_menu_tree(menu, enabled_only=True), [])
		self.assertFalse(find_by_label(get_menu_tree(menu), "Tab")["visible"])


# //// Neoffice — the shop's two places take a menu of the site (the Builder's Site Menu)
class TestThemeMenuSlots(CommeraMenuTestCase):
	def setUp(self):
		super().setUp()
		# //// Neoffice — the places take menus of the site, which the upstream Builder does not have
		if not frappe.db.exists("DocType", "Site Menu"):
			self.skipTest(NO_SITE_MENUS)
		self.switch_the_shop_on()
		# the places of a shop set up before name its own menus until they are moved; here each test fills them
		for slot in ("header_menu", "footer_menu"):
			frappe.db.set_single_value(THEME_SETTINGS, slot, "")
		self.reset_caches()

	# //// Neoffice — the shop's places take menus of the site
	def switch_the_shop_on(self):
		"""A sleeping Commera hides its hooks, among them the one that draws the shop again after a menu is saved."""

		# //// Neoffice — the shop's places take menus of the site
		def forget_hooks():
			frappe.cache.delete_value("app_hooks")
			if hasattr(frappe.local, "doc_events_hooks"):
				del frappe.local.doc_events_hooks

		before = frappe.local.conf.get("commera_active")

		def restore():
			frappe.local.conf["commera_active"] = before
			forget_hooks()

		frappe.local.conf["commera_active"] = 1
		forget_hooks()
		self.addCleanup(restore)

	def site_menu(self, *entries):
		"""A menu of the site holding these entries, each (title, address, entries under it)."""

		def insert(title, parent, order, address):
			values = {
				"doctype": "Site Menu",
				"title": title,
				"parent_site_menu": parent,
			}
			if address:
				values.update(link_type="url", link_url=address)
			return frappe.get_doc({**values, "display_order": order, "enabled": 1}).insert().name

		def add(under, rows):
			for order, (title, address, children) in enumerate(rows, 1):
				add(insert(title, under, order, address), children)

		menu = insert(f"{PREFIX} Site {frappe.generate_hash(length=6)}", None, 0, None)
		add(menu, entries)
		return menu

	def test_theme_settings_offer_each_slot_the_sites_menus(self):
		menu, own = self.site_menu(), self.make_menu()

		fields = {field["fieldname"]: field for field in theme.build_menu_group()["fields"]}
		for slot in ("header_menu", "footer_menu"):
			self.assertIn(menu, fields[slot]["option_labels"])
			self.assertNotIn(own, fields[slot]["option_labels"])

	def test_a_slot_refuses_what_is_not_a_menu_of_the_site(self):
		menu = self.site_menu(("Entry", "/entry", ()))
		entry = frappe.db.get_value("Site Menu", {"parent_site_menu": menu})

		for refused in (self.make_menu(), entry):
			with self.subTest(menu=refused), self.assertRaises(frappe.ValidationError):
				self.pick(header_menu=refused)

	def test_the_storefront_header_shows_the_picked_menu(self):
		# //// Neoffice — the shop's places take menus of the site
		self.pick(header_menu=self.site_menu((f"Picked {self.tag}", "/picked", ())))

		labels = [node["label"] for node in get_header_data().navigation_menu]
		self.assertEqual(labels, [f"Picked {self.tag}"])

	def test_a_saved_entry_reaches_the_storefront_without_a_stale_cache(self):
		# //// Neoffice — the shop's places take menus of the site
		menu = self.site_menu(("Before", "/before", ()))
		self.pick(header_menu=menu)
		self.assertEqual([node["label"] for node in get_storefront_menu()], ["Before"])

		# //// Neoffice — the shop's places take menus of the site
		entry = frappe.get_doc("Site Menu", frappe.db.get_value("Site Menu", {"parent_site_menu": menu}))
		entry.title = "After"
		entry.save()

		self.assertEqual([node["label"] for node in get_storefront_menu()], ["After"])

	def test_the_storefront_footer_shows_the_picked_menu_as_columns_of_links(self):
		# //// Neoffice — the shop's places take menus of the site
		menu = self.site_menu(("Help", None, (("Returns", "/returns", ()), ("Hidden", "/hidden", ()))))
		hidden = frappe.db.get_value("Site Menu", {"title": "Hidden", "link_url": "/hidden"})
		frappe.db.set_value("Site Menu", hidden, "enabled", 0)
		self.pick(footer_menu=menu)

		footer = get_storefront_footer()
		self.assertEqual([column.title for column in footer], ["Help"])
		# //// Neoffice — the shop's places take menus of the site
		self.assertEqual(
			[(link.title, link.url) for link in footer[0].links],
			[("Returns", "/returns")],
		)

	def test_the_rendered_header_and_footer_show_the_menu_being_edited(self):
		# //// Neoffice — the header and footer read here are the shop's own, not the Builder's that take their place.
		self.enterContext(without_builder_chrome())
		header = self.site_menu((f"Tab {self.tag}", "/tab", ()))
		footer = self.site_menu((f"Column {self.tag}", None, ((f"Link {self.tag}", "/link", ()),)))

		header_html = render_preview(navbar_editor_preview, menu=header)
		footer_html = render_preview(footer_editor_preview, menu=footer)

		self.assertIn(f"Tab {self.tag}", header_html)
		self.assertIn(f"Column {self.tag}", footer_html)
		self.assertIn(f"Link {self.tag}", footer_html)

	# //// Neoffice — the shop's places take menus of the site
	def test_a_preview_refuses_what_is_not_a_menu_of_the_site(self):
		with self.assertRaises(frappe.ValidationError):
			render_preview(navbar_editor_preview, menu=self.make_menu(FOOTER))


class TestMenuEntryDirectWrites(CommeraMenuTestCase):
	def make_entry(self, link_type=None, link_url=None):
		entry = frappe.new_doc("Commera Menu")
		entry.title = f"{PREFIX} Entry {self.tag}"
		entry.parent_commera_menu = self.make_menu()
		entry.link_type = link_type or ""
		entry.link_url = link_url
		return entry.insert()

	def test_a_script_scheme_url_is_refused(self):
		# //// Neoffice — the shop's places take menus of the site
		for unsafe_url in (
			"javascript:alert(1)",
			"data:text/html,<script>alert(1)</script>",
		):
			with (
				self.subTest(url=unsafe_url),
				self.assertRaises(frappe.ValidationError),
			):
				self.make_entry("URL", unsafe_url)

	def test_an_http_url_and_a_relative_path_are_both_accepted(self):
		entry = self.make_entry("URL", "https://example.com/blog")
		self.assertEqual(entry.link_url, "https://example.com/blog")

		entry.link_url = "/en/products"
		entry.save()
		self.assertEqual(entry.link_url, "/en/products")

	def test_a_url_is_required_when_the_link_type_says_url(self):
		with self.assertRaises(frappe.ValidationError):
			self.make_entry("URL", "")

	def test_a_stale_url_is_dropped_when_the_link_type_moves_off_url(self):
		entry = self.make_entry("URL", "https://example.com/blog")

		entry.link_type = ""
		entry.save()

		self.assertIsNone(entry.link_url)


def render_preview(preview, **form):
	frappe.local.form_dict = frappe._dict(form)
	context = frappe._dict()
	preview.get_context(context)
	return context.rendered_html
