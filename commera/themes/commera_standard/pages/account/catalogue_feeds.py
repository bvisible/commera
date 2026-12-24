# //// Neoffice — added file (no upstream equivalent): a reseller's product feeds.
from commera.commera_b2b.reseller_catalogues.pages import open_feeds

no_cache = True


def get_context(context):
	open_feeds(context)
	return context
