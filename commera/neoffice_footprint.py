# //// Neoffice — added file (no upstream equivalent): what the online shop owns, read by neoffice_theme's
# //// `neoffice_trade_footprint` hook so that a site without `commera_active` shows none of it (14.12.2026).
"""What the online shop owns, for neoffice_theme's trade_footprint.py. Hidden, never deleted. Plain data."""


def _own_fields():
	"""[[doctype, fieldname], …] from the very lists create_customizations installs (customizations.py)."""
	from commera.commera_ecommerce import customizations as ecommerce
	from commera.discounts import customizations as discounts
	from commera.shipping import customizations as shipping

	pairs = []
	for module in (ecommerce, shipping, discounts):
		for doctypes, fields in module.CUSTOM_FIELDS.items():
			for doctype in (doctypes,) if isinstance(doctypes, str) else doctypes:
				pairs += [[doctype, field["fieldname"]] for field in fields]
	return pairs


def footprint():
	from commera.plugin_events import PLUGINS_USER
	from commera.roles import COMMERA_ADMIN, COMMERA_USER

	return [
		{
			"name": "commera",
			"owns": {
				# The doctypes, the six reports, the analytics page, the print formats, the dashboard, its charts and
				# number cards: all in these modules
				"modules": [
					"Commera",
					"Commera Ecommerce",
					"Commera Payment Gateways",
					"Discounts",
					"Shipping",
					"Shop Themes",
				],
				"apps": ["commera"],
				# The fields the shop put on the base's forms (Item, Item Group…), by their prefix or their link to a
				# doctype of the shop
				"custom_field_prefixes": ["commera_"],
				"custom_fields": _own_fields(),
				"roles": [COMMERA_ADMIN, COMMERA_USER],
				# the account the shop's plugins act through
				"users": [PLUGINS_USER],
			},
		}
	]
