# //// Neoffice — added file (no upstream equivalent): the catalogues a reseller made.
from commera.commera_b2b.reseller_catalogues.pages import open_list

no_cache = True


def get_context(context):
	open_list(context)
	return context
