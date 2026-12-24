# //// Neoffice — added file (no upstream equivalent)
# The filters of a list read the option rows since the merge of 2026-12-24. The pages carried from the webshop before
# them had none: their sizes were on sale and in no filter. Upstream's own patch had already run, and names them « Size ».
from commera.webshop_catalog.option_rows import add_missing_option_rows


def execute():
	add_missing_option_rows()
