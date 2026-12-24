# //// Neoffice — added file (no upstream equivalent): a catalogue or a feed made in two steps.
from commera.commera_b2b.reseller_catalogues.pages import open_making

no_cache = True


def get_context(context):
	open_making(context)
	return context
