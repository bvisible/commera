def apply_webshop_extras(item_codes: list[str]) -> dict:
	# //// Neoffice — the webshop's page data for each batch the importer made, when the migration key is on.
	from commera.webshop_catalog.migration import apply_page_data

	return apply_page_data(item_codes)
