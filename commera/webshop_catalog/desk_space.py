# //// Neoffice — added file (no upstream equivalent)
"""The desk space « Webshop » stays on a site the webshop has left. The theme gives the shop by that name (Commera Admin,
and the tabs of the Website space), and an account that holds a space the site no longer has cannot be saved."""

import frappe
from frappe.modules.import_file import import_file_by_path

SPACE = "Webshop"
MODULE = "Commera Catalogue"


def get_space_path() -> str:
	return frappe.get_app_path("commera", "commera_catalogue", "workspace", "webshop", "webshop.json")


def keep_the_space_of_the_shop():
	"""Our file is dated before the webshop's: while that app is there its own space is shown, and once it is gone the
	record it leaves, whose links lead to types the site no longer has, is replaced here."""
	if "webshop" in frappe.get_installed_apps():
		return
	if frappe.db.get_value("Workspace", SPACE, "module") != MODULE:
		import_file_by_path(get_space_path(), force=True)
