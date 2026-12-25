# //// Neoffice — added file (no upstream equivalent)
"""A shop already taken over from an ERP whose tree of item groups was damaged: its root was another group."""

from commera import dormant
from commera.webshop_catalog.category_repair import repair_item_groups


def execute():
	if dormant.is_active() and repair_item_groups():
		print("Item Group: the tree was numbered again from its parents")
