# //// Neoffice — added file (no upstream equivalent)
"""What an install and a migrate do differently from upstream's list of steps (setup/migrate.py): what would write in the
records of the ERP is left out, and what the shop needs on a Neoffice site comes in after the step it follows."""

import frappe

from commera import frappe15
from commera.commera.doctype.commera_menu.legacy_menus import add_default_menus
from commera.commera.doctype.commera_menu.site_menus import point_places_at_menus
from commera.commera_loyalty.orders import adopt_old_shop_cards
from commera.dormant import is_active
from commera.option_kinds import designate_default_attributes
from commera.shop_themes.doctype.shop_theme.shop_theme import resolve_active_theme
from commera.shop_themes.doctype.shop_theme_settings.shop_theme_settings import (
	DEFAULT_THEME,
	set_default_theme,
)
from commera.webshop_catalog import shop_listing
from commera.webshop_catalog.desk_space import keep_the_space_of_the_shop
from commera.webshop_catalog.fields import install_active_fields

LEFT_OUT = (
	# The series of an invoice or an order are set in Document Naming Settings, by the site alone.
	"add_naming_series",
	# The sign-in of upstream's phone app, open to every site: ours is another app, no other signs in with a shop's accounts.
	"ensure_oauth_client",
	# An Item Attribute « Color » and an Item Group « Store Collections »: the ERP is in use before its shop and has its
	# own, the shop's first settings make what is missing (onboarding.py).
	"add_install_store_options",
	"add_collections_parent",
)


def add_menus_with_starter_links():
	"""The shop shows the site's copy of the footer: the starter links go in before the copy is taken."""
	add_default_menus(seed_footer=True)


def give_the_shop_a_theme():
	"""A shop switched on by hand (`set-config commera_active 1`) never ran after_install: with no theme its pages wore none
	of the shop's styles. A theme already chosen is left alone. `dormant.activate` does the whole first install."""
	if not resolve_active_theme() and frappe.db.exists("Shop Theme", DEFAULT_THEME):
		set_default_theme()


REPLACED = {"add_default_menus": add_menus_with_starter_links}
# After upstream's step: ours, at an install, at a migrate
ADDED = {
	# Frappe 15 does not read the `importable_doctypes` hook.
	"release_payment_gateways_module": ((frappe15.import_shop_themes, True, True),),
	"create_customizations": (
		(point_places_at_menus, True, True),
		# An install marks the patches done: an ERP already set up says its colour and its size here.
		(designate_default_attributes, True, False),
		# A site installed and never migrated needs the fields of the catalogue too: the lists read them.
		(install_active_fields, True, True),
		(shop_listing.backfill, False, True),
		(adopt_old_shop_cards, False, True),
	),
	"seed_default_routes": ((give_the_shop_a_theme, False, True),),
}


def arrange(steps: tuple) -> tuple:
	"""Upstream's steps with ours. A step it renamed stops here: unseen, it would write in the ERP again."""
	known = {step.run.__name__ for step in steps}
	if missing := {*LEFT_OUT, *REPLACED, *ADDED} - known:
		raise LookupError(f"Steps of Commera's setup that upstream no longer names: {sorted(missing)}")
	arranged = []
	for step in steps:
		name = step.run.__name__
		if name not in LEFT_OUT:
			arranged.append(step._replace(run=REPLACED.get(name, step.run)))
		arranged += [
			step._replace(run=run, on_install=on_install, on_migrate=on_migrate)
			for run, on_install, on_migrate in ADDED.get(name, ())
		]
	return tuple(arranged)


def is_asleep() -> bool:
	"""Asked by every migrate. The desk space the theme's accesses name is looked after on a sleeping site too; the rest is
	for a site that runs the shop."""
	keep_the_space_of_the_shop()
	return not is_active()
