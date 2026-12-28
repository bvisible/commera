# //// Neoffice — added file (no upstream equivalent)
"""A takeover before 28.12.2026 left the terms of sale of the former shop behind: its buyers read them again, and accept them
before they order (webshop_catalog/former_shop.py). A shop not taken over yet gets them from its takeover."""

import frappe

from commera.commera_b2b import terms
from commera.webshop_catalog import former_shop, migration, takeover


def execute():
	journal = migration.get_journal()
	if takeover.FIRST_STEP in journal:
		if terms.get_site_page():  # written since at the address: the former terms would answer in its place
			journal[former_shop.TERMS_LOOKED_AT] = 1
		former_shop.take_back_terms(journal)
		migration.save_journal(journal)
		frappe.clear_document_cache(former_shop.SETTINGS, former_shop.SETTINGS)
		terms.forget_the_pages()
