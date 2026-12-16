# //// Neoffice — added file (no upstream equivalent)
"""A shop installed before its menus became the site's: they are copied once and its two places point at the copies."""

from commera.commera_ecommerce.doctype.commera_menu.site_menus import move_to_site_menus


def execute():
	move_to_site_menus()
