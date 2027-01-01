# //// Neoffice — added file (no upstream equivalent)
from commera.discovery import seo
from commera.www import terms_and_conditions

no_cache = True


def get_context(context):
	terms_and_conditions.get_context(context)
	context.seo = seo.build_page_seo({}, display_name=context.title)
	return context
