# //// Neoffice — added file (no upstream equivalent): what the online shop owns, read by neoffice_theme's
# //// `neoffice_trade_footprint` hook so that a site without `commera_active` shows none of it (14.12.2026).
"""What the online shop owns, for neoffice_theme's trade_footprint.py. Hidden, never deleted. Plain data."""


def footprint():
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
			},
		}
	]
