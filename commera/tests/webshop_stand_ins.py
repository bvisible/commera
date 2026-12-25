# //// Neoffice — added file (no upstream equivalent)
"""The types that leave with the webshop, as minimal stand-ins, for a bench without the app. One that exists is left alone
(a real webshop), and only the stand-ins made here are dropped again. Those of the shop itself are Commera's own."""

import frappe

from commera import guest_gates

MODULE = "Commera Ecommerce"
AUTONAMES = {
	"Item Collection": "field:collection_name",
	"Wishlist": "field:user",
	"Stripe Settings": "field:gateway_name",
}
NAMING_RULES = {
	"Item Collection": "By fieldname",
	"Wishlist": "By fieldname",
	"Stripe Settings": "By fieldname",
}

# name -> (is_child, is_single, fields). Children come before their parents.
STAND_INS = {
	"Website Item Group": (True, False, [("item_group", "Link", "Item Group")]),
	"Cross Sell Offer": (
		False,
		False,
		[
			("enabled", "Check", None),
			("priority", "Int", None),
			("trigger_type", "Select", "Item\nItem Group\nBrand"),
			("trigger_item", "Link", "Item"),
			("trigger_item_group", "Link", "Item Group"),
			("trigger_brand", "Link", "Brand"),
			("offer_item", "Link", "Item"),
			("show_on_product_page", "Check", None),
			("only_customer_group", "Link", "Customer Group"),
			("valid_from", "Date", None),
			("valid_upto", "Date", None),
		],
	),
	"Wishlist Item": (True, False, [("item_code", "Link", "Item")]),
	"Wishlist": (False, False, [("user", "Link", "User"), ("items", "Table", "Wishlist Item")]),
	"Item Review": (
		False,
		False,
		[
			("item", "Link", "Item"),
			("user", "Link", "User"),
			("rating", "Rating", None),
			("review_title", "Data", None),
			("comment", "Small Text", None),
			("verified_purchase", "Check", None),
		],
	),
	# neoffice_theme's doctype: the shop's own collections (a season, a range).
	"Item Collection": (False, False, [("collection_name", "Data", None)]),
	# The ways to pay the old shop knew: its gateways, the Stripe account and the pay-on-invoice settings.
	"Payment Gateway": (
		False,
		False,
		[("gateway_settings", "Data", None), ("gateway_controller", "Data", None)],
	),
	"Stripe Settings": (
		False,
		False,
		[("gateway_name", "Data", None), ("publishable_key", "Data", None), ("secret_key", "Password", None)],
	),
	"WebshopSI Invoice Installments": (
		True,
		False,
		[
			("title", "Data", None),
			("payment_terms_template", "Link", "Payment Terms Template"),
			("minimum_amount", "Currency", None),
			("maximum_amount", "Currency", None),
			("fee_percentage", "Percent", None),
			("description", "Small Text", None),
		],
	),
	"WebshopSI Country": (True, False, [("country", "Link", "Country")]),
	"WebshopSI Settings": (
		False,
		True,
		[
			("installment_plans", "Table", "WebshopSI Invoice Installments"),
			("restricted_countries", "Table", "WebshopSI Country"),
			("display_specific_conditions", "Check", None),
			("terms_and_conditions", "Link", "Terms and Conditions"),
			("introduction_text", "Small Text", None),
			("age_control", "Check", None),
			("min_age", "Int", None),
		],
	),
}
THEME_FIELDS = {"neo_collection": ("Link", "Item Collection"), "neoffice_video_url": ("Data", None)}


def ensure(names=None) -> list[str]:
	"""Create the stand-ins that are missing; return the names created, for `drop`."""
	created = []
	for name, (is_child, is_single, fields) in STAND_INS.items():
		if names is not None and name not in names:
			continue
		if frappe.db.exists("DocType", name):
			continue
		doc = frappe.get_doc(
			{
				"doctype": "DocType",
				"name": name,
				"module": MODULE,
				"custom": 1,
				"istable": int(is_child),
				"issingle": int(is_single),
				"autoname": AUTONAMES.get(name, "hash") if not (is_child or is_single) else None,
				"naming_rule": NAMING_RULES.get(name, "Random") if not (is_child or is_single) else None,
				"track_changes": 0,
				"fields": [
					{
						"fieldname": fieldname,
						"fieldtype": fieldtype,
						"label": fieldname.replace("_", " ").title(),
					}
					| ({"options": options} if options else {})
					for fieldname, fieldtype, options in fields
				],
				"permissions": [{"role": "System Manager", "read": 1, "write": 1, "create": 1, "delete": 1}],
			}
		)
		doc.insert(ignore_permissions=True)
		created.append(name)
	created += ensure_theme_fields()
	forget_what_was_read()
	return created


def ensure_theme_fields() -> list[str]:
	"""What neoffice_theme puts on the Website Item, on a bench without the theme."""
	meta, made = frappe.get_meta("Website Item"), []
	for fieldname, (fieldtype, options) in THEME_FIELDS.items():
		if meta.has_field(fieldname) or (options and not frappe.db.exists("DocType", options)):
			continue
		field = {"dt": "Website Item", "fieldname": fieldname, "fieldtype": fieldtype, "options": options}
		field["label"] = fieldname.replace("_", " ").title()
		made.append(frappe.get_doc({"doctype": "Custom Field", **field}).insert(ignore_permissions=True).name)
	return made


def drop(created: list[str]):
	"""Remove what `ensure` made, parents before children."""
	frappe.db.rollback()
	for name in frappe.get_all("Custom Field", {"name": ("in", created or [""])}, pluck="name"):
		frappe.delete_doc("Custom Field", name, force=True, ignore_permissions=True)
	for name in reversed(list(STAND_INS)):
		if name in created and frappe.db.exists("DocType", name):
			frappe.delete_doc("DocType", name, force=True, ignore_permissions=True)
			frappe.db.delete("Custom DocPerm", {"parent": name})
	frappe.db.commit()
	forget_what_was_read()


def forget_what_was_read():
	"""A suite is one request: what it read of a settings doctype, and which doctypes were there, changes here."""
	guest_gates.reset()
	frappe.db.value_cache.clear()
