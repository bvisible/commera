# //// Neoffice — added file (no upstream equivalent)
"""The custom fields each part of the webshop migration needs, all installed on every site where Commera is awake."""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields, delete_custom_fields

from commera import (
	guest_gates,
	merchant_feed_rules,
	shop,
)  # //// Neoffice — the words of « Who Sees The Prices », the feed, how one buys
from commera.webshop_catalog import filter_layout  # //// Neoffice — the layouts a merchant can pick

# The mark of the fields Commera makes. A field of the same name made by another app (the webshop had
# some) is read as it is: never relabelled, never removed.
MODULE = "Commera Ecommerce"
# Fields that share a place on a form, from the field they follow: each goes after the one above it.
CHAINS = {
	# The order the product page shows them.
	"Item": (
		"custom_webshop_content_section",
		"custom_short_description",
		"custom_long_description",
		"website_specifications",
		"custom_product_blocks",
	),
	# The stock choice stays with the warehouse, the promises get a section of their own after it.
	"Commera Settings": ("ecommerce_warehouse", "custom_allow_items_not_in_stock", "custom_promises_section"),
}

# //// Neoffice — the switch « on the shop » of a category, off by default as the webshop's was.
CATEGORY_SWITCH = "show_in_website"
IS_USED = 'eval:doc.item_condition && doc.item_condition != "New"'
CONTENT_SECTION = {
	"fieldname": "custom_webshop_content_section",
	"fieldtype": "Section Break",
	"label": "Product Page Content",
	"insert_after": "description",
	"collapsible": 1,
}
BLOCKS_FIELDS = [
	CONTENT_SECTION,
	{
		"fieldname": "custom_product_blocks",
		"fieldtype": "Table",
		"label": "Videos, Tabs And Offers",
		"options": "Commera Product Block",
		"insert_after": "custom_webshop_content_section",
	},
]

FIELDS = {
	# //// Neoffice — several shops (shop.py): which shops sell a page, and whether a shop sells only its own.
	"shops": {
		"Style Attribute Variant": [
			{
				"fieldname": "custom_shops",
				"fieldtype": "Table",
				"label": "Shops",
				"options": "Commera Shop Listing",
				"insert_after": "display_name",
				"description": "Empty: the product is sold in every shop.",
			}
		],
		"Website Profile": [
			{
				"fieldname": "custom_only_listed_products",
				"fieldtype": "Check",
				"label": "Only the Products Chosen for It",
				"insert_after": "price_list",
				"description": "Off: the shop sells every product but those reserved for other shops.",
			},
			{
				"fieldname": shop.NEW_ACCOUNT_FIELD,
				"fieldtype": "Link",
				"options": "Customer Group",
				"label": "Group of a New Account",
				"insert_after": "default_customer_group",
				"depends_on": "eval:!doc.b2b_only",
				"description": "Whoever signs up or orders in this shop joins it. Empty: the group of the whole store.",
			},
			{
				"fieldname": shop.LOGIN_FIELD,
				"fieldtype": "Check",
				"label": "Signed-In Customers Only",
				"insert_after": shop.NEW_ACCOUNT_FIELD,
				"description": "A visitor who is not signed in meets a page that asks them to sign in, not the shop.",
			},
			{
				"fieldname": shop.BUYING_FIELD,
				"fieldtype": "Select",
				"label": "How One Buys Here",
				"options": "\n".join(shop.BUYING_OPTIONS),
				"default": "Online",
				"insert_after": "custom_only_listed_products",
				"description": "Quote requests: the cart becomes a request, nobody pays online. "
				"Catalogue only: the products are shown, without a cart.",
			},
		],
	},
	# The webshop's own names for these fields, so a migrated site keeps what it wrote (condition.py, used_units.py).
	"second_hand": {
		"Item": [
			{
				"fieldname": "item_condition",
				"fieldtype": "Select",
				"label": "Item Condition",
				"options": "New\nRefurbished\nSecond-hand",
				"default": "New",
				"insert_after": "description",
			},
			{
				"fieldname": "condition_grade",
				"fieldtype": "Select",
				"label": "Condition Grade",
				"options": "\nLike New\nVery Good\nGood\nFair",
				"insert_after": "item_condition",
				"depends_on": IS_USED,
			},
			{
				"fieldname": "condition_of_item",
				"fieldtype": "Link",
				"label": "Used Unit Of",
				"options": "Item",
				"description": "The new item this unit is a used or refurbished copy of",
				"insert_after": "condition_grade",
				"depends_on": IS_USED,
			},
			{
				"fieldname": "condition_details",
				"fieldtype": "Small Text",
				"label": "Condition Details",
				"description": "Signs of use, missing accessories, replaced parts. Shown to the customer.",
				"insert_after": "condition_of_item",
				"depends_on": IS_USED,
			},
			# Ours: the webshop had one text, without photos. It comes last in the webshop's section when there is one.
			{
				"fieldname": "custom_condition_points",
				"fieldtype": "Table",
				"label": "Checks And Defects",
				"options": "Commera Condition Point",
				"insert_after": "condition_details",
				"depends_on": IS_USED,
			},
		]
	},
	"migration": {
		"Commera Settings": [
			{
				"fieldname": "custom_webshop_migration_journal",
				"fieldtype": "Long Text",
				"label": "Webshop Migration Journal",
				"insert_after": "ecommerce_warehouse",
				"hidden": 1,
				"read_only": 1,
			}
		]
	},
	"price_on_request": {
		"Item": [
			{
				"fieldname": "custom_price_on_request",
				"fieldtype": "Check",
				"label": "Price On Request",
				"insert_after": "is_stock_item",
				"description": 'No price and no cart: the shop shows "Price on request" and a way to ask.',
			}
		]
	},
	"descriptions": {
		"Item": [
			CONTENT_SECTION,
			{
				"fieldname": "custom_short_description",
				"fieldtype": "Small Text",
				"label": "Short Description",
				"insert_after": "custom_webshop_content_section",
				"description": "One line under the product title.",
			},
			{
				"fieldname": "custom_long_description",
				"fieldtype": "Text Editor",
				"label": "Long Description",
				"insert_after": "custom_short_description",
				"description": "Replaces the description on the product page; ERP documents keep the description.",
			},
		]
	},
	"specifications": {
		"Item": [
			CONTENT_SECTION,
			{
				"fieldname": "website_specifications",
				"fieldtype": "Table",
				"label": "Specifications",
				"options": "Item Website Specification",
				"insert_after": "custom_webshop_content_section",
			},
		]
	},
	"image_focus": {
		"Style Attribute Variant": [
			{
				"fieldname": "custom_image_focus",
				"fieldtype": "Select",
				"label": "Image Focus",
				"options": "\nCenter\nTop\nBottom\nLeft\nRight\nTop Left\nTop Right\nBottom Left\nBottom Right",
				"insert_after": "display_name",
				"description": "The part of the picture a cropped product card keeps.",
			}
		]
	},
	"category_slideshow": {
		"Commera Collection": [
			{
				"fieldname": "custom_slideshow",
				"fieldtype": "Link",
				"label": "Slideshow",
				"options": "Website Slideshow",
				"insert_after": "route_slug",
				"description": "Shown at the top of the collection page.",
			}
		]
	},
	# //// Neoffice — the text and the Google texts of a category's page (category_texts.py): the old shop's own field names, so
	# //// a migrated site keeps what it wrote. The picture is ERPNext's `image`.
	"category_page": {
		"Item Group": [
			{
				"fieldname": "description",
				"fieldtype": "Text Editor",
				"label": "Description",
				"insert_after": "image",
				"description": "Shown at the top of the category's page.",
			},
			{
				"fieldname": "seo_title",
				"fieldtype": "Data",
				"label": "Title for search engines",
				"insert_after": "description",
			},
			{
				"fieldname": "seo_description",
				"fieldtype": "Small Text",
				"label": "Description for search engines",
				"insert_after": "seo_title",
			},
		]
	},
	# //// Neoffice — what the webshop's installation put on a site and is still read without it, under the same names, so a
	# //// site that had it keeps what it wrote: the switch and the place of a category (category_pages.py, and the
	# //// theme's Catégories screen, which is not offered without the switch).
	"category_switch": {
		"Item Group": [
			{
				"fieldname": CATEGORY_SWITCH,
				"fieldtype": "Check",
				"label": "Show in Website",
				"default": "0",
				"insert_after": "is_group",
				"description": "The shop shows this category and gives it a page.",
			},
			{
				"fieldname": "weightage",
				"fieldtype": "Int",
				"label": "Weightage",
				"insert_after": CATEGORY_SWITCH,
				"depends_on": CATEGORY_SWITCH,
				"description": "Its place among its siblings on the shop: the higher first.",
			},
		]
	},
	# //// Neoffice — the Google texts of a brand's page (listing.get_brand_page), the webshop's names too.
	"brand_page": {
		"Brand": [
			{
				"fieldname": "seo_title",
				"fieldtype": "Data",
				"label": "Title for search engines",
				"insert_after": "description",
			},
			{
				"fieldname": "seo_description",
				"fieldtype": "Small Text",
				"label": "Description for search engines",
				"insert_after": "seo_title",
			},
		]
	},
	# //// Neoffice — how a way to pay is shown where one pays a booking (neoffice_theme booking/payment_tiles.py): without
	# //// these fields every tile fails, and the visitor has no way to pay.
	"payment_tiles": {
		"Payment Gateway Account": [
			{
				"fieldname": "checkout_display_section",
				"fieldtype": "Section Break",
				"label": "Display in Checkout",
				"insert_after": "message_examples",
			},
			{
				"fieldname": "checkout_title",
				"fieldtype": "Data",
				"label": "Checkout Title",
				"insert_after": "checkout_display_section",
				"translatable": 1,
				"description": "What the customer reads. Empty: the name of the payment gateway.",
			},
			{
				"fieldname": "checkout_description",
				"fieldtype": "Small Text",
				"label": "Checkout Description",
				"insert_after": "checkout_title",
				"translatable": 1,
			},
			{
				"fieldname": "logo",
				"fieldtype": "Attach Image",
				"label": "Logo",
				"insert_after": "checkout_description",
			},
		]
	},
	"categories_page": {
		"Commera Collection": [
			{
				"fieldname": "custom_listing_group",
				"fieldtype": "Select",
				"label": "On The Categories Page",
				"options": "\nCategory\nCollection",
				"insert_after": "enabled",
				"description": "Lists this collection on the shop's categories page, under this heading.",
			}
		],
		"Commera Settings": [
			{
				"fieldname": "custom_categories_slideshow",
				"fieldtype": "Link",
				"label": "Categories Page Slideshow",
				"options": "Website Slideshow",
				"insert_after": "ecommerce_warehouse",
			}
		],
	},
	"ranking": {
		"Style Attribute Variant": [
			{
				"fieldname": "custom_ranking",
				"fieldtype": "Int",
				"label": "Ranking",
				"insert_after": "display_name",
				"description": "A higher number lists the page first wherever products come in the default order.",
			}
		]
	},
	# //// Neoffice — the merchant's own picks alone under a product, or completed by what sells with it.
	"recommendations": {
		"Style Attribute Configurator": [
			{
				"fieldname": "custom_only_picked_products",
				"fieldtype": "Check",
				"label": "Only The Picked Products",
				"insert_after": "recommended_items",
				"description": "Off: what is bought with the product, then its category, completes the picks.",
			}
		]
	},
	"image_alt": {
		"Website Slideshow Item": [
			{
				"fieldname": "image_alt",
				"fieldtype": "Small Text",
				"label": "Image Alt Text",
				"insert_after": "image",
				"description": "What the picture shows, for people who cannot see it.",
			}
		]
	},
	"trust_items": {
		"Commera Settings": [
			{
				"fieldname": "custom_promises_section",
				"fieldtype": "Section Break",
				"label": "Product Page Promises",
				"insert_after": "ecommerce_warehouse",
				"collapsible": 1,
			},
			{
				"fieldname": "custom_delivery_delay",
				"fieldtype": "Data",
				"label": "Delivery Time",
				"insert_after": "custom_promises_section",
			},
			{
				"fieldname": "custom_return_days",
				"fieldtype": "Int",
				"label": "Return Days",
				"insert_after": "custom_delivery_delay",
				"non_negative": 1,
			},
			{
				"fieldname": "custom_online_returns_off",
				"fieldtype": "Check",
				"label": "No Return Request Online",
				"insert_after": "custom_return_days",
				"description": "The order's page of the account does not offer to send an item back.",
			},
			{
				"fieldname": "custom_promise_note",
				"fieldtype": "Small Text",
				"label": "Promise Note",
				"insert_after": "custom_online_returns_off",
			},
			{
				"fieldname": "custom_trust_items",
				"fieldtype": "Table",
				"label": "Trust Items",
				"options": "Commera Trust Item",
				"insert_after": "custom_promise_note",
			},
		]
	},
	"listing": {
		"Commera Settings": [
			{
				"fieldname": "custom_in_stock_by_default",
				"fieldtype": "Check",
				"label": "Open Lists On Items In Stock",
				"insert_after": "products_per_page",
				"description": "The shop's lists open on what is in stock; a shopper can untick the box to see the rest.",
			},
			{
				"fieldname": "custom_infinite_scroll",
				"fieldtype": "Check",
				"label": "Infinite Scroll",
				"insert_after": "custom_in_stock_by_default",
				"description": "The next products of a list load as the shopper scrolls down.",
			},
			{
				"fieldname": "custom_filters_layout",
				"fieldtype": "Select",
				"label": "Filters Layout",
				"options": "\n".join(filter_layout.LAYOUT_OPTIONS),
				"default": filter_layout.DEFAULT_OPTION,
				"insert_after": "custom_infinite_scroll",
				"description": "Where the shop's product lists show their filters: as pills above the products, in a column beside them, or in a drawer a button opens.",
			},
			{
				"fieldname": "custom_shown_filters",
				"fieldtype": "Small Text",
				"label": "Filters Shown",
				"insert_after": "custom_filters_layout",
				"description": "The filters the lists show, one per line and in this order: categories, size, colour, brand, tags, discount, in stock, second-hand, price, on sale. Write the name of a product field (gender, material…) or of an attribute to filter on it too. Leave it empty to show them all.",
			},
		]
	},
	# //// Neoffice — what the old shop kept in Webshop Settings for a visitor and for a list, now read here
	# //// (guest_gates.py, utils.py, shop_themes/listing.py, core.py): one place, the shop's own.
	"shop_rules": {
		"Commera Settings": [
			{
				"fieldname": "custom_shop_rules_section",
				"fieldtype": "Section Break",
				"label": "Visitors, Prices And Maintenance",
				"insert_after": "custom_trust_items",
				"collapsible": 1,
			},
			{
				"fieldname": "custom_login_required",
				"fieldtype": "Check",
				"label": "Signed-In Customers Only",
				"insert_after": "custom_shop_rules_section",
				"description": "A visitor who is not signed in meets a page that asks them to sign in, not the shop.",
			},
			{
				"fieldname": "custom_prices_shown",
				"fieldtype": "Select",
				"label": "Who Sees The Prices",
				"options": "\n".join(guest_gates.PRICES_OPTIONS),
				"default": guest_gates.PRICES_EVERYONE,
				"insert_after": "custom_login_required",
				"description": "Without a price nobody can order: the cart closes for whoever may not see them. "
				"Nobody hides them from signed-in customers too.",
			},
			{
				"fieldname": "custom_quote_mode",
				"fieldtype": "Check",
				"label": "Orders Are Quote Requests",
				"insert_after": "custom_prices_shown",
				"description": "The cart and the checkout give way to a request that the shop answers with a price.",
			},
			{
				"fieldname": "custom_maintenance",
				"fieldtype": "Check",
				"label": "Shop In Maintenance",
				"insert_after": "custom_quote_mode",
				"description": "Visitors and customers meet the maintenance page; the return from a payment and an order link stay open.",
			},
			{
				"fieldname": "custom_maintenance_message",
				"fieldtype": "Small Text",
				"label": "Maintenance Message",
				"insert_after": "custom_maintenance",
				"depends_on": "custom_maintenance",
			},
			{
				"fieldname": "custom_maintenance_ends",
				"fieldtype": "Datetime",
				"label": "Expected End Of Maintenance",
				"insert_after": "custom_maintenance_message",
				"depends_on": "custom_maintenance",
			},
			{
				"fieldname": "custom_maintenance_staff_kept_out",
				"fieldtype": "Check",
				"label": "Keep The Staff Out Too",
				"insert_after": "custom_maintenance_ends",
				"depends_on": "custom_maintenance",
			},
			{
				"fieldname": "custom_maintenance_to_login",
				"fieldtype": "Check",
				"label": "Send Visitors To The Sign-In Page",
				"insert_after": "custom_maintenance_staff_kept_out",
				"depends_on": "custom_maintenance",
			},
			{
				"fieldname": "custom_default_sort",
				"fieldtype": "Select",
				"label": "Lists Open On",
				"options": "\nNew arrivals\nPrice, low to high\nPrice, high to low",
				"insert_after": "custom_maintenance_to_login",
				"description": "The order a product list opens in; empty keeps the shop's own.",
			},
			{
				"fieldname": "custom_hide_currency_symbol",
				"fieldtype": "Select",
				"label": "Hide The Currency Symbol",
				"options": "\nYes\nNo",
				"insert_after": "custom_default_sort",
				"description": "Empty follows the Global Defaults.",
			},
			{
				"fieldname": "custom_default_customer_group",
				"fieldtype": "Link",
				"label": "Customer Group Of A New Customer",
				"options": "Customer Group",
				"insert_after": "custom_hide_currency_symbol",
				"description": "Empty takes the group of the Selling Settings.",
			},
		]
	},
	"videos": {"Item": BLOCKS_FIELDS},
	"tabs": {"Item": BLOCKS_FIELDS},
	"offers": {"Item": BLOCKS_FIELDS},
	"backorder": {
		"Item": [
			{
				"fieldname": "custom_on_backorder",
				"fieldtype": "Check",
				"label": "Sell When Out Of Stock",
				"insert_after": "is_stock_item",
				"description": "Sold on the shop even when out of stock, shown as on backorder.",
			}
		],
		"Commera Settings": [
			{
				"fieldname": "custom_allow_items_not_in_stock",
				"fieldtype": "Check",
				"label": "Allow Items Not In Stock",
				"insert_after": "ecommerce_warehouse",
				"description": "Every item can be ordered out of stock, shown as on backorder.",
			}
		],
	},
	# //// Neoffice — what the webshop's Google Shopping tab decided: the feed's own settings, the items kept out of it, and the
	# //// groups' (the webshop's own field names, so a migrated site keeps what it wrote). They stay when the webshop goes.
	"google_feed": {
		"Commera Settings": [
			{
				"fieldname": "custom_google_feed_section",
				"fieldtype": "Section Break",
				"label": "Google Shopping Feed",
				"insert_after": "twitter_handle",
				"collapsible": 1,
			},
			{
				"fieldname": "custom_google_feed_on",
				"fieldtype": "Check",
				"label": "Enable the Google Shopping Feed",
				"insert_after": "custom_google_feed_section",
				"description": "Off until the merchant turns it on: a new shop gives Google nothing.",
			},
			{
				"fieldname": "custom_google_feed_token",
				"fieldtype": "Password",
				"label": "Feed Token",
				"insert_after": "custom_google_feed_on",
				"description": "When set, the feed answers only the address that carries it.",
			},
			{
				"fieldname": "custom_google_feed_second_hand",
				"fieldtype": "Check",
				"label": "Send Second-hand Units",
				"default": "1",
				"insert_after": "custom_google_feed_token",
			},
			{
				"fieldname": "custom_google_feed_weight",
				"fieldtype": "Check",
				"label": "Send Weights",
				"default": "1",
				"insert_after": "custom_google_feed_second_hand",
			},
			{
				"fieldname": "custom_google_feed_last_read",
				"fieldtype": "Datetime",
				"label": "Last Read by Google",
				"read_only": 1,
				"insert_after": "custom_google_feed_weight",
			},
			# //// Neoffice — telling the search engines of a change (indexnow.py), off until the merchant turns it on
			{
				"fieldname": "custom_indexnow_on",
				"fieldtype": "Check",
				"label": "Tell the Search Engines of Changes",
				"insert_after": "custom_google_feed_last_read",
				"description": "Pages that are new, changed or gone are announced through IndexNow.",
			},
			{
				"fieldname": "custom_indexnow_key",
				"fieldtype": "Data",
				"label": "IndexNow Key",
				"read_only": 1,
				"insert_after": "custom_indexnow_on",
			},
		],
		"Item": [
			{
				"fieldname": "custom_exclude_from_google_shopping",
				"fieldtype": "Check",
				"label": "Exclude from Google Shopping",
				"insert_after": "is_stock_item",
				"description": "The item is left out of the Google Shopping feed.",
			},
			{
				"fieldname": "custom_google_product_category",
				"fieldtype": "Data",
				"label": "Google Product Category",
				"insert_after": "custom_exclude_from_google_shopping",
				"description": "Google's name or number for it. Empty: the one of the item's category.",
			},
		],
		"Item Group": [
			{
				"fieldname": "exclude_from_google_shopping",
				"fieldtype": "Check",
				"label": "Exclude from Google Shopping",
				"insert_after": "is_group",
				"description": "The products of this category, and of the categories below it, are left out of the feed.",
			},
			{
				"fieldname": "google_product_category",
				"fieldtype": "Data",
				"label": "Google Product Category",
				"insert_after": "exclude_from_google_shopping",
				"description": "Google's name or number for it. A category below without its own takes this one.",
			},
		],
	},
}


def get_fields(*names) -> dict[str, list[dict]]:
	"""The named parts' fields, grouped by DocType; every part's when none is named."""
	fields_by_doctype = {}
	for name in names or FIELDS:
		if name not in FIELDS:
			raise KeyError(f"No webshop catalogue part has fields named {name}")
		for doctype, fields in FIELDS[name].items():
			known = fields_by_doctype.setdefault(doctype, [])
			known.extend(field for field in fields if field not in known)
	return fields_by_doctype


def is_ours(doctype: str, fieldname: str) -> bool:
	return bool(frappe.db.exists("Custom Field", {"dt": doctype, "fieldname": fieldname, "module": MODULE}))


def is_someone_elses(doctype: str, fieldname: str) -> bool:
	"""Whether the DocType already has this field and Commera did not make it."""
	if frappe.db.exists("DocField", {"parent": doctype, "fieldname": fieldname}):
		return True
	custom = frappe.db.exists("Custom Field", {"dt": doctype, "fieldname": fieldname})
	return bool(custom) and not is_ours(doctype, fieldname)


def place_in_chain(doctype: str, fields: list[dict]) -> list[dict]:
	"""Each chained field after the one above it, among those Commera has made or is making."""
	if doctype not in CHAINS:
		return fields
	above, *chain = CHAINS[doctype]
	coming, places = {field["fieldname"] for field in fields}, {}
	for name in chain:
		if name in coming or is_ours(doctype, name):
			places[name], above = above, name
	return [
		{**field, "insert_after": places.get(field["fieldname"], field["insert_after"])} for field in fields
	]


def install_fields(*names):
	"""Create or update the named parts' fields (every part's when none is named); safe to run again."""
	fields_by_doctype = {
		doctype: place_in_chain(
			doctype,
			[
				{**field, "module": MODULE}
				for field in fields
				if not is_someone_elses(doctype, field["fieldname"])
			],
		)
		for doctype, fields in get_fields(*names).items()
		# //// Neoffice — Website Profile is the theme's: a site without it gets no field, and no crash.
		if frappe.db.exists("DocType", doctype)
	}
	# //// Neoffice — read before the field is made: a column already there holds the merchant's own choices.
	switch_comes = any(
		field["fieldname"] == CATEGORY_SWITCH for field in fields_by_doctype.get("Item Group", [])
	) and not frappe.db.has_column("Item Group", CATEGORY_SWITCH)
	if any(fields_by_doctype.values()):
		create_custom_fields(fields_by_doctype, update=True)
	if switch_comes:
		show_every_category()
	if not names or "google_feed" in names:
		merchant_feed_rules.write_default_choice()


def show_every_category():
	"""//// Neoffice — the switch is off by default and just came: without this it would hide every category of a shop that
	shows them all."""
	frappe.db.set_value("Item Group", {"name": ("is", "set")}, CATEGORY_SWITCH, 1, update_modified=False)


def remove_fields(*names):
	"""Take away the fields Commera made for the named parts (every part's when none is named), and no other."""
	fields_by_doctype = {
		doctype: [field for field in fields if is_ours(doctype, field["fieldname"])]
		for doctype, fields in get_fields(*names).items()
	}
	if any(fields_by_doctype.values()):
		delete_custom_fields(fields_by_doctype)


def install_active_fields():
	"""Called by `after_migrate`: every part gets its fields."""
	install_fields()
