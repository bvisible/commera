# //// Neoffice — added file (no upstream equivalent)
"""A shop taken over after its welcome kept the empty list the welcome had made: it sells again at the lists of the shop it
replaced (webshop_catalog/former_shop.py). One not taken over yet is repaired by its takeover."""

from commera.webshop_catalog import former_shop, migration, takeover


def execute():
	journal = migration.get_journal()
	if takeover.FIRST_STEP in journal:
		former_shop.take_back_lists(journal)
		migration.save_journal(journal)
