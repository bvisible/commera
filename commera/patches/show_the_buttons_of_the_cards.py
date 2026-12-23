# //// Neoffice — added file (no upstream equivalent)
import frappe

SETTINGS = "Commera Standard Settings"
SWITCHES = ("show_card_cart", "show_card_wishlist", "show_card_stock", "show_card_video")


def execute():
	"""The cards hold their cart button, their heart and their state unless the shop switches them off: a site that saved
	its theme before these settings existed has no value for them, which reads as off."""
	saved = frappe.db.get_singles_dict(SETTINGS)
	for switch in SWITCHES:
		if switch not in saved:
			frappe.db.set_single_value(SETTINGS, switch, 1, update_modified=False)
