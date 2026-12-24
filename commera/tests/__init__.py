# Copyright (c) 2026, company@bwhstudios.com and Contributors
# See license.txt

"""Fixture helpers shared across the app's test suites."""

import frappe

from commera import neo_core  # //// Neoffice
from commera.install import TEST_ITEM_GROUP

# //// Neoffice — the shop does not offer cash on delivery; its code stays and so do its tests, which offer it here.
neo_core.CASH_ON_DELIVERY_OFFERED = True


def get_test_item() -> str:
	"""A plain sellable item to hang fixtures off: a bare CI site ships none, and `Item[0]` throws."""
	item_code = "ZZ Test Item"
	if not frappe.db.exists("Item", item_code):
		frappe.get_doc(
			{
				"doctype": "Item",
				"item_code": item_code,
				"item_name": item_code,
				"item_group": TEST_ITEM_GROUP,
				"stock_uom": "Nos",
				"is_stock_item": 0,
			}
		).insert(ignore_permissions=True)

	return item_code


def make_test_configurator(item_group: str) -> str:
	item = frappe.get_doc(
		{
			"doctype": "Item",
			"item_code": f"ZZ-STYLE-{frappe.generate_hash(length=8).upper()}",
			"item_group": item_group,
			"stock_uom": "Nos",
		}
	).insert(ignore_permissions=True)
	return (
		frappe.get_doc(
			{
				"doctype": "Style Attribute Configurator",
				"item_template": item.name,
				"item_attribute": get_test_attribute(),
			}
		)
		.insert(ignore_permissions=True)
		.name
	)


def get_test_attribute() -> str:
	attribute = "ZZ Test Attribute"
	if not frappe.db.exists("Item Attribute", attribute):
		frappe.get_doc(
			{
				"doctype": "Item Attribute",
				"attribute_name": attribute,
				"item_attribute_values": [{"attribute_value": "ZZ Value", "abbr": "ZZV"}],
			}
		).insert(ignore_permissions=True)
	return attribute


def get_test_configurator() -> str:
	"""The configurator every Style Attribute Variant fixture points at, created on first ask."""
	attribute = "ZZ Test Attribute"
	if not frappe.db.exists("Item Attribute", attribute):
		frappe.get_doc(
			{
				"doctype": "Item Attribute",
				"attribute_name": attribute,
				"item_attribute_values": [{"attribute_value": "ZZ Value", "abbr": "ZZV"}],
			}
		).insert(ignore_permissions=True)

	name = f"{get_test_item()} {attribute}"
	if not frappe.db.exists("Style Attribute Configurator", name):
		frappe.get_doc(
			{
				"doctype": "Style Attribute Configurator",
				"item_template": get_test_item(),
				"item_attribute": attribute,
			}
		).insert(ignore_permissions=True)

	return name


def pick_test_menu(test, menu_type="Header"):
	from commera.commera_ecommerce.doctype.commera_menu.commera_menu import (
		SLOT_FIELDS,
		THEME_SETTINGS,
		create_menu,
		delete_subtree,
	)
	from commera.commera_ecommerce.doctype.commera_menu.menu_links import clear_menu_tree_cache

	def set_slot(menu):
		frappe.db.set_single_value(THEME_SETTINGS, SLOT_FIELDS[menu_type], menu)
		frappe.clear_document_cache(THEME_SETTINGS, THEME_SETTINGS)
		clear_menu_tree_cache()

	menu = create_menu(f"Test Menu {frappe.generate_hash(length=8)}", menu_type).name
	previous = frappe.db.get_single_value(THEME_SETTINGS, SLOT_FIELDS[menu_type])
	set_slot(menu)
	test.addCleanup(delete_subtree, menu)
	test.addCleanup(set_slot, previous)
	return menu


# //// Neoffice — since the shop's two places take a menu of the site, a test that saves the shop's settings
# //// fills them as a shop does. Where the Builder has no site menus (upstream) the places keep the shop's own.
def pick_site_menu(test, menu_type, *entries):
	"""Put a menu holding these entries, each (title, address, entries under it), in the shop's place."""
	from commera.commera_ecommerce.doctype.commera_menu.commera_menu import (
		SLOT_FIELDS,
		THEME_SETTINGS,
		create_entry,
	)
	from commera.commera_ecommerce.doctype.commera_menu.menu_links import clear_menu_tree_cache

	if not frappe.db.exists("DocType", "Site Menu"):
		# //// Neoffice — upstream Builder: the places take the shop's own menus, filled the same way

		def add_entries(parent, rows):
			for title, address, children in rows:
				entry = (
					create_entry(parent, title, "URL", address) if address else create_entry(parent, title)
				)
				add_entries(entry.name, children)

		menu = pick_test_menu(test, menu_type)
		add_entries(menu, entries)
		return menu

	made = []

	def insert(title, parent, order, address):
		values = {"doctype": "Site Menu", "title": title, "parent_site_menu": parent}
		if address:
			values.update(link_type="url", link_url=address)
		made.append(frappe.get_doc({**values, "display_order": order, "enabled": 1}).insert().name)
		return made[-1]

	def add(under, rows):
		for order, (title, address, children) in enumerate(rows, 1):
			add(insert(title, under, order, address), children)

	def set_slot(menu):
		frappe.db.set_single_value(THEME_SETTINGS, SLOT_FIELDS[menu_type], menu)
		frappe.clear_document_cache(THEME_SETTINGS, THEME_SETTINGS)
		clear_menu_tree_cache()

	def delete():
		for name in reversed(made):
			frappe.delete_doc_if_exists("Site Menu", name, force=True)

	menu = insert(f"Test Site Menu {frappe.generate_hash(length=8)}", None, 0, None)
	add(menu, entries)
	previous = frappe.db.get_single_value(THEME_SETTINGS, SLOT_FIELDS[menu_type])
	set_slot(menu)
	test.addCleanup(delete)
	test.addCleanup(set_slot, previous)
	return menu


# //// Neoffice — every selling Shipping Rule is a delivery option of the shop, ERPNext's own test records
# included: they cover other countries, and a checkout under test would be refused.
def ignore_erp_rule_options(testcase) -> None:
	"""This test's shop offers no option priced by an ERP rule."""
	from commera.shipping.pricing import get_enabled_services

	offered = frappe.get_all(
		"Shipping Service", filters={"enabled": 1, "custom_shipping_rule": ["is", "set"]}, pluck="name"
	)
	for name in offered:
		frappe.db.set_value("Shipping Service", name, "enabled", 0)
	get_enabled_services.clear_cache()
	testcase.addCleanup(get_enabled_services.clear_cache)
	for name in offered:
		testcase.addCleanup(frappe.db.set_value, "Shipping Service", name, "enabled", 1)
