# //// Neoffice — added file (no upstream equivalent): a shop switched on before its menus' shop entry was converted.
from commera import old_addresses
from commera.webshop_catalog import migration


def execute():
	"""A switched shop's menu entries that hold the old listing's address hold the new one; a shop never switched is left."""
	if not old_addresses.get_recorded(old_addresses.OLD_LISTING):
		return
	journal = migration.get_journal()
	if migration.convert_listing_links(journal):
		migration.save_journal(journal)
