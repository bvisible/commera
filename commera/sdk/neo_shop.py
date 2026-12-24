# //// Neoffice — added file (no upstream equivalent)
"""The menus are the site's."""

from frappe import _

from commera.sdk import shop as upstream
from commera.sdk.types import Menu


def read_menu(handle: str) -> Menu | None:
	if handle == "main-menu":
		return {"handle": handle, "title": _("Main menu"), "items": upstream.get_main_menu_items()}
	if handle == "footer":
		return {
			"handle": handle,
			"title": _("Footer", context="Storefront navigation"),
			"items": [upstream.get_footer_menu_item(section) for section in upstream.get_footer_sections()],
		}
	return None
