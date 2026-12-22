# //// Neoffice — added file (no upstream equivalent)
"""A shop already switched over gets the addresses of the old shop's other pages, as a new switch-over records them."""

from commera import old_addresses
from commera.webshop_catalog.migration import get_retired_page_redirects


def execute():
	# A shop never switched over recorded nothing: nothing redirects until it is.
	if not old_addresses.get_recorded(old_addresses.OLD_LISTING):
		return
	for old, new in get_retired_page_redirects().items():
		old_addresses.remember(old, new)
