# //// Neoffice — added file (no upstream equivalent)
"""A shop taken over before its « Cross Sell Offers » were read proposes them under its products (cross_offers.py). A shop
not taken over yet receives them with the rest. What the merchant took off a page since is not put back: the offers only."""

import frappe

from commera.webshop_catalog import cross_offers, migration, takeover


def execute():
	journal, offers = migration.get_journal(), cross_offers.get_offers()
	if not offers or takeover.FIRST_STEP not in journal:
		return
	added = 0
	for product in set(frappe.get_all(migration.PAGE, pluck="item_style")):
		added += migration.propose_beside(journal, product, cross_offers.get_offered_items(product, offers))
	if added:
		migration.save_journal(journal)
