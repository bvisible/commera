# //// Neoffice — ours in place of upstream's, whose engine is off: the shopper's gift cards (commera_loyalty).
from frappe import _

from commera.discovery.seo import apply_title_template, default_seo

no_cache = True


def get_context(context):
	# //// Neoffice
	context.seo = {**default_seo(), "title": apply_title_template(_("Gift cards")), "noindex": True}
	return context
