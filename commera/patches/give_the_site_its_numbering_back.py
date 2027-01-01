# //// Neoffice — added file (no upstream equivalent).
import frappe

from commera.orders.naming import RETURN_SERIES, TRANSACTION_SERIES, get_series_options


def execute():
	"""Take out the series Commera had put first; documents already numbered with them keep their name."""
	naming_settings = frappe.get_single("Document Naming Settings")
	for doctype, series in TRANSACTION_SERIES.items():
		options = naming_settings.get_options_list(get_series_options(doctype))
		own = [option for option in options if option not in (series, RETURN_SERIES.get(doctype))]
		if own and own != options:
			naming_settings.set_series_options_in_meta(doctype, "\n".join(own))
