# //// Neoffice — added file (no upstream equivalent)
"""A shop already switched over keeps its Google feed as a new switch-over copies it: its state, its token, its excluded items."""

from commera import old_addresses
from commera.webshop_catalog import fields, migration


def execute():
	# A shop never switched over has its feed copied by the switch-over itself.
	if not old_addresses.get_recorded(old_addresses.OLD_LISTING):
		return
	# Patches run before `after_migrate` makes the fields: this patch makes the ones it fills.
	fields.install_fields("google_feed")
	journal = migration.get_journal()
	migration.copy_google_feed_settings(journal)
	migration.copy_google_exclusions(journal, [])
	migration.save_journal(journal)
