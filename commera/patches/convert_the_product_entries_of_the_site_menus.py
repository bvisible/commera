# //// Neoffice — added file (no upstream equivalent): a shop switched on before its menus' product entries were converted.
from commera import old_addresses
from commera.webshop_catalog import migration


def execute():
	"""A switched shop's menu entries that still name a Website Item name the product's page; a shop never switched is left."""
	if not old_addresses.get_recorded(old_addresses.OLD_LISTING):
		return
	journal = migration.get_journal()
	if migration.convert_menu_products(journal):
		migration.save_journal(journal)
