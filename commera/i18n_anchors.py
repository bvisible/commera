# //// Neoffice — added file (no upstream equivalent)
"""Labels the desk must find under their document: the bare word stays empty on purpose (`locale/keep_empty.txt`), and
the extractor (`localization/gettext_extractors.py`) only gives the template bare words."""

from frappe import _


def _i18n_anchors():
	"""Never called: it exists so that the extractor finds the strings."""
	_("Tracking", context="Quotation")
	_("Tracking", context="Sales Order")
	_("Tracking", context="Shipment")
	_(
		"A clean storefront for any catalog"
	)  # the description of Commera Standard, a record (api/admin/theme.py)
