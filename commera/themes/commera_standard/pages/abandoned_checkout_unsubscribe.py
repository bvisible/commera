# //// Neoffice — no text of its own any more (upstream repeats the title here, and imports `_` for it)
from commera.discovery import seo
from commera.www import abandoned_checkout_unsubscribe

no_cache = True


def get_context(context):
	abandoned_checkout_unsubscribe.get_context(context)
	context.seo = seo.build_page_seo(
		{"noindex": 1}, display_name=context.title
	)  # //// Neoffice — the page's own title
	return context
