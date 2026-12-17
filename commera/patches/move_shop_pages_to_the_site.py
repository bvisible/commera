# //// Neoffice — added file (no upstream equivalent)
"""A shop installed before its information pages became the site's: each is copied once into the site, and its old
address leads to the new one."""

from commera.shop_pages_move import move_shop_pages_to_the_site


def execute():
	move_shop_pages_to_the_site()
