# //// Neoffice — added file (no upstream equivalent)
"""A shop taken over before 28.12.2026 whose former one had a category off above others that were shown: they are back in it
(webshop_catalog/carriers.py). One not taken over yet keeps them from its takeover."""

from commera.webshop_catalog import carriers, fields, migration, takeover


def execute():
	fields.install_fields("category_carriers")
	journal = migration.get_journal()
	if takeover.FIRST_STEP in journal:
		carriers.mark(journal, closed_since=carriers.get_shown_by_a_takeover(journal))
		migration.save_journal(journal)
