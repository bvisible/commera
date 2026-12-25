# //// Neoffice — added file (no upstream equivalent)
"""A shop taken over while the old shop's switch, off from the start, still hid the filters by size and colour."""

from commera import dormant
from commera.webshop_catalog import migration, preflight


def execute():
	if dormant.is_active() and preflight.is_webshop_installed() and migration.show_attribute_filters():
		print("Commera Settings: the filters by attribute are shown")
