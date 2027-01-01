# //// Neoffice — for the change below
from commera.localization.languages import seed_default_storefront_language


def execute():
	# //// Neoffice — upstream publishes English and Arabic, as its stores served /en/ and /ar/. None of ours did: a site that
	# //// takes the app by an update opened an English shop. It starts in the site's language, as an install does.
	seed_default_storefront_language()
