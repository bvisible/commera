# //// Neoffice — added file (no upstream equivalent): a reseller's brand.
from commera.commera_b2b.reseller_catalogues.pages import open_brand

no_cache = True


def get_context(context):
	open_brand(context)
	return context
