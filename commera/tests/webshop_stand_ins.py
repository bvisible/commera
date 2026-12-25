# //// Neoffice — added file (no upstream equivalent)
"""The webshop's doctypes as minimal stand-ins, for a bench without the webshop app. A doctype that exists
is left alone (a real webshop), and only the stand-ins made here are dropped again."""

import frappe

from commera import guest_gates
from commera.roles import add_commera_roles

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
	"Website Item Video": (
		True,
		False,
		[
			("source", "Select", "YouTube\nVimeo\nHosted file"),
			("url", "Data", None),
			("file", "Attach", None),
			("title", "Data", None),
			("poster", "Attach Image", None),
		],
	),
	"Website Item Tabbed Section": (True, False, [("label", "Data", None), ("content", "Text Editor", None)]),
	"Website Offer": (
		True,
		False,
		[("offer_title", "Data", None), ("offer_subtitle", "Data", None), ("offer_details", "Text", None)],
	),
	"Website Item Group": (True, False, [("item_group", "Link", "Item Group")]),
	"Recommended Items": (True, False, [("website_item", "Data", None)]),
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
	"Webshop Trust Item": (True, False, [("label", "Data", None), ("icon", "Data", None)]),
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
	"Website Item": (
		False,
		False,
		[
			("web_item_name", "Data", None),
			("item_name", "Data", None),
			("route", "Data", None),
			("published", "Check", None),
			("sold", "Check", None),
			("item_code", "Link", "Item"),
			("variant_of", "Link", "Item"),
			("item_group", "Link", "Item Group"),
			("brand", "Link", "Brand"),
			("website_warehouse", "Link", "Warehouse"),
			("description", "Text Editor", None),
			("short_description", "Small Text", None),
			("web_long_description", "Text Editor", None),
			("website_content", "Text Editor", None),
			("website_image", "Attach Image", None),
			("thumbnail", "Data", None),
			("website_image_alt", "Data", None),
			("image_focus", "Data", None),
			("neo_collection", "Link", "Item Collection"),
			("slideshow", "Link", "Website Slideshow"),
			("neoffice_video_url", "Data", None),
			("item_condition", "Data", None),
			("condition_grade", "Data", None),
			("condition_of_item", "Link", "Item"),
			("condition_details", "Small Text", None),
			("is_gift_card", "Check", None),
			("exclude_from_google_shopping", "Check", None),
			("ranking", "Int", None),
			("seo_title", "Data", None),
			("seo_description", "Small Text", None),
			("show_tabbed_section", "Check", None),
			("on_backorder", "Check", None),
			("videos", "Table", "Website Item Video"),
			("tabs", "Table", "Website Item Tabbed Section"),
			("offers", "Table", "Website Offer"),
			("website_specifications", "Table", "Item Website Specification"),
			("website_item_groups", "Table", "Website Item Group"),
			("recommended_items", "Table", "Recommended Items"),
		],
	),
	# The amounts a gift card is sold for: a child table of the settings, as in the real webshop.
	"Gift Card Amount": (True, False, [("amount", "Currency", None)]),
	"Webshop Payment Method": (
		True,
		False,
		[
			("payment_gateway_account", "Link", "Payment Gateway Account"),
			("only_customer_group", "Link", "Customer Group"),
			("settlement", "Select", "Online\nTransfer before shipping\nOn account"),
			("payment_terms_template", "Link", "Payment Terms Template"),
			("mode_of_payment", "Link", "Mode of Payment"),
			("restrict_payment_methods", "Data", None),
		],
	),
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
	"Webshop Settings": (
		False,
		True,
		[
			("company", "Link", "Company"),
			("price_list", "Link", "Price List"),
			("compare_at_price_list", "Link", "Price List"),
			("default_warehouse", "Link", "Warehouse"),
			("enabled", "Check", None),
			("show_price", "Check", None),
			("hide_price_for_guest", "Check", None),
			("login_required_to_view_products", "Check", None),
			("maintenance_webshop", "Check", None),
			("maintenance_website", "Check", None),
			("maintenance_message", "Small Text", None),
			("maintenance_end_time", "Datetime", None),
			("redirect_to_login", "Check", None),
			("allow_system_users_during_maintenance", "Check", None),
			("enable_checkout", "Check", None),
			("allow_items_not_in_stock", "Check", None),
			("search_supplier_references", "Check", None),
			("trust_items", "Table", "Webshop Trust Item"),
			("free_shipping_from", "Currency", None),
			("delivery_delay", "Data", None),
			("return_days", "Int", None),
			("promise_note", "Small Text", None),
			("slideshow", "Link", "Website Slideshow"),
			("product_image_fit", "Data", None),
			("product_image_aspect_ratio", "Data", None),
			("enable_reviews", "Check", None),
			("enable_wishlist", "Check", None),
			("enable_infinite_scroll", "Check", None),
			("enable_stock_filter", "Check", None),
			("stock_filter_default_checked", "Check", None),
			("products_per_page", "Int", None),
			("enable_custom_amount", "Check", None),
			("enable_loyalty_points", "Check", None),
			("loyalty_program", "Link", "Loyalty Program"),
			("show_loyalty_points_for_guests", "Check", None),
			("number_of_valid_months", "Int", None),
			("gift_card_notification", "Link", "Notification"),
			("gift_card_amounts", "Table", "Gift Card Amount"),
			("enable_google_feed", "Check", None),
			("google_feed_token", "Data", None),
			("google_feed_include_second_hand", "Check", None),
			("payment_methods", "Table", "Webshop Payment Method"),
			# //// Neoffice — what the migration reads of the old shop's rules (migration.get_shop_rules)
			("enable_guest_cart", "Check", None),
			("guest_customer", "Data", None),
			("default_customer_group", "Link", "Customer Group"),
			("hide_currency_symbol_in_shop", "Select", "\nYes\nNo"),
			(
				"default_product_sort",
				"Select",
				"\nrelevance\nprice_low_to_high\nprice_high_to_low\nnew_arrivals\nrating",
			),
			("enable_field_filters", "Check", None),
			("enable_attribute_filters", "Check", None),
			("enable_tag_filters", "Check", None),
			("enable_price_filter", "Check", None),
			("filters_in_drawer", "Check", None),
			("procurement_mode", "Select", "Purchase Order\nMaterial Request"),
			("delivery_holiday_list", "Link", "Holiday List"),
		],
	),
}
# The old shop's switches that start ON: a stand-in that left them empty would read as a merchant who switched them off.
STAND_IN_DEFAULTS = {
	("Website Item", "published"),
	("Webshop Settings", "show_price"),
	("Webshop Settings", "enable_field_filters"),
	("Webshop Settings", "enable_attribute_filters"),
	("Webshop Settings", "enable_tag_filters"),
	("Webshop Settings", "enable_price_filter"),
	("Webshop Settings", "enable_stock_filter"),
}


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
					| ({"default": "1"} if (name, fieldname) in STAND_IN_DEFAULTS else {})
					for fieldname, fieldtype, options in fields
				],
				"permissions": [{"role": "System Manager", "read": 1, "write": 1, "create": 1, "delete": 1}],
			}
		)
		doc.insert(ignore_permissions=True)
		created.append(name)
	if "Website Item" in created:
		# The right the shop's admin has on every Website Item is given where the type is.
		add_commera_roles()
	forget_what_was_read()
	return created


def drop(created: list[str]):
	"""Remove what `ensure` made, parents before children."""
	frappe.db.rollback()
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
