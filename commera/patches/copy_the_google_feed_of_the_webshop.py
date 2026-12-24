# //// Neoffice — added file (no upstream equivalent)
"""A shop already switched over keeps its Google feed as a new switch-over copies it: its state and its token. The items
kept out of it are said on their Website Items, where the feed reads them."""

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
	migration.save_journal(journal)
