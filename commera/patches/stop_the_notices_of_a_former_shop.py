# //// Neoffice — added file (no upstream equivalent)
"""A shop taken over before 28.12.2026 told each buyer twice that the order was received: see former_notices.py."""

from commera.webshop_catalog import former_notices, left_behind, migration, takeover


def execute():
	journal = migration.get_journal()
	if takeover.FIRST_STEP not in journal or takeover.read_awaited():
		return
	report = former_notices.stop(journal)
	migration.save_journal(journal)
	left_behind.keep({"notices": report})
