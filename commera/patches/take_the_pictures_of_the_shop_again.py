# //// Neoffice — added file (no upstream equivalent)
from commera.shop_themes.shop_picture import forget_pictures


def execute():
	"""The pictures a shop took of its themes carried the name of who took them: they are taken again, as a visitor."""
	forget_pictures()
