# //// Neoffice — added file (no upstream equivalent)
"""Which themes a shop may delete, and how one made in Builder goes with its pages.

Upstream deletes only a Sections theme whose files are kept in Desk (`theme.delete_theme`), for who may delete theme
files: the System Manager. The shop's owner has Builder themes, which upstream offers no way to delete."""

import frappe

from commera.builder_themes.theme import delete_builder_theme
from commera.platform.roles import require_theme_deleter
from commera.shop_themes.doctype.shop_theme.shop_theme import (
	BASE_THEME,
	BUILDER_THEME_TYPE,
	resolve_active_theme,
)


def get_deletion_refusal(theme, active_theme, parents):
	"""Why this theme stays, or None. Only a theme made in Builder on this site goes; an app's own stay."""
	if theme.name == active_theme:
		return frappe._("{0} is the live theme. Switch to another theme first.").format(theme.theme_name)
	if (
		theme.is_standard
		or theme.use_as_starter
		or theme.name == BASE_THEME
		or theme.theme_type != BUILDER_THEME_TYPE
	):
		return frappe._("{0} was not made in Frappe Builder on this site, so it stays.").format(
			theme.theme_name
		)
	if theme.name in parents:
		return frappe._("Another theme is built on {0}. Delete that one first.").format(theme.theme_name)


def delete_own_theme(theme: str) -> bool:
	"""Delete a theme made in Builder on this site, with its pages. False when it is another kind of theme and the
	caller may delete theme files: upstream's own deletion decides."""
	require_theme_deleter()
	row = frappe.db.get_value(
		"Shop Theme",
		theme,
		["name", "theme_name", "theme_type", "is_standard", "use_as_starter"],
		as_dict=True,
	)
	if not row:
		frappe.throw(frappe._("Theme {0} is not installed on this site").format(theme))
	if row.theme_type != BUILDER_THEME_TYPE and frappe.has_permission("Shop Theme File", ptype="delete"):
		return False

	parents = set(frappe.get_all("Shop Theme", filters={"parent_theme": theme}, pluck="parent_theme"))
	if refusal := get_deletion_refusal(row, resolve_active_theme(), parents):
		frappe.throw(refusal)

	delete_builder_theme(theme)
	return True
