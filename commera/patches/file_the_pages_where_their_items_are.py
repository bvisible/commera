# //// Neoffice — added file (no upstream equivalent): see webshop_catalog/page_groups.py
"""A page kept the item group its item had the day the page was made: every page takes the group its item has today."""

from commera.webshop_catalog.page_groups import follow_all_items


def execute():
	follow_all_items()
