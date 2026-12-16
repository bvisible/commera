# //// Neoffice — added file (no upstream equivalent)
"""The search index now holds the titles the Neoffice theme translated: build it once again. Only if the
theme translates into a language."""


def execute():
	# a sleeping site runs no patch of the shop (dormant.py): it runs when the shop is switched on
	from commera.localization.theme_store import get_store

	store = get_store()
	if store is None or not store.languages():
		return
	from commera.search.build import enqueue_full_rebuild

	enqueue_full_rebuild(deduplicate=True)
