# //// Neoffice — added file (no upstream equivalent)
"""The picture a shop took of a theme's page is a file as any other. It goes when somebody empties the files of the site, or
with the account that took it, and the theme goes on naming it: both screens then showed a broken image for ever."""

from commera.commera_b2b.reseller_catalogues.pictures import FILES, get_path

PICTURES = ("thumbnail", "thumbnail_dark")


def forget_lost_pictures(theme) -> None:
	"""Take from the theme, as it was read, the pictures whose file is gone: it is then one nobody photographed. One served
	by another host, or by an app, is not ours to look for."""
	for field in PICTURES:
		if theme and (address := theme.get(field)) and address.startswith(FILES) and not get_path(address):
			theme[field] = None
