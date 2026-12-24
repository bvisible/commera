# //// Neoffice — added file (no upstream equivalent): a reseller's margins.
from commera.commera_b2b.reseller_catalogues.pages import open_margins

no_cache = True


def get_context(context):
	open_margins(context)
	return context
