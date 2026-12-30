# //// Neoffice — added file (no upstream equivalent)
"""The custom fields each part of the webshop migration needs, all installed on every site where Commera is awake."""

import frappe
from frappe.custom.doctype.custom_field.custom_field import delete_custom_fields

from commera import (
	closure,
	guest_gates,
	merchant_feed_rules,
	shop,
	site_home,
)  # //// Neoffice — a closed shop, the words of « Who Sees The Prices », the feed, how one buys, its home
from commera.webshop_catalog import carriers, filter_layout  # //// Neoffice — see their fields below
from commera.webshop_catalog.item_fields import create_custom_fields

# What the shop writes on a delivery note by itself, before it is validated or after.
KEPT_BY_THE_SHOP = {"read_only": 1, "no_copy": 1, "print_hide": 1, "allow_on_submit": 1}
# The mark of the fields Commera makes. A field of the same name made by another app (the webshop had
# some) is read as it is: never relabelled, never removed.
MODULE = "Commera Ecommerce"
# Fields that share a place on a form, from the field they follow: each goes after the one above it.
CHAINS = {
	# The stock choice stays with the warehouse, the promises get a section of their own after it.
	"Commera Settings": ("ecommerce_warehouse", "custom_allow_items_not_in_stock", "custom_promises_section"),
}

# //// Neoffice — the switch « on the shop » of a category, off by default as the webshop's was.
CATEGORY_SWITCH = carriers.SWITCH

# What the shop says of a product goes on its Website Item (shop_sheet.py): no part has a field for the Item, and one that
# declared some would be left without them (item_fields.py).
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
			{
				"fieldname": site_home.FIELD,
				"fieldtype": "Check",
				"label": "Opens on the Home Page of the Shop",
				"insert_after": "home_page",
				"depends_on": "eval:!doc.home_page",
				"description": "Off: the website's own home page opens first, when it has one.",
			},
			{
				"fieldname": closure.OF_ONE[0],
				"fieldtype": "Check",
				"label": "Shop Closed",
				"insert_after": shop.BUYING_FIELD,
				"no_copy": 1,
				"description": "Visitors of this site read the message in place of the products and the cart. The rest of the site stays "
				"open.",
			},
			{
				"fieldname": closure.OF_ONE[1],
				"fieldtype": "Small Text",
				"label": "What Visitors Read",
				"insert_after": closure.OF_ONE[0],
				"depends_on": closure.OF_ONE[0],
				"no_copy": 1,
			},
			{
				"fieldname": closure.OF_ONE[2],
				"fieldtype": "Datetime",
				"label": "Opens Again On",
				"insert_after": closure.OF_ONE[1],
				"depends_on": closure.OF_ONE[0],
				"no_copy": 1,
			},
		],
	},
	# //// Neoffice — a demo product is marked in the shop (sample_products.py): upstream marks the ERP's Item.
	"samples": {
		"Style Attribute Configurator": [
			{
				"fieldname": "custom_is_sample_product",
				"fieldtype": "Check",
				"label": "Sample product",
				"insert_after": "recommended_items",
				"hidden": 1,
				"read_only": 1,
				"no_copy": 1,
			}
		]
	},
	# //// Neoffice — what the Website Item of the webshop has no field for (shop_sheet.py).
	"shop_sheet": {
		"Website Item": [
			{
				"fieldname": "price_on_request",
				"fieldtype": "Check",
				"label": "Price On Request",
				"insert_after": "on_backorder",
				"description": 'No price and no cart: the shop shows "Price on request" and a way to ask.',
			},
			{
				"fieldname": "google_product_category",
				"fieldtype": "Data",
				"label": "Google Product Category",
				"insert_after": "exclude_from_google_shopping",
				"description": "Google's name or number for it. Empty: the one of the item's category.",
			},
			# What the page says of a used unit: the webshop had one text, without photos.
			{
				"fieldname": "condition_points",
				"fieldtype": "Table",
				"label": "Checks And Defects",
				"options": "Commera Condition Point",
				"insert_after": "website_specifications",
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
	"category_carriers": {  # //// Neoffice — one the former shop did not show, above others it did (carriers.py)
		"Item Group": [
			{
				"fieldname": carriers.FIELD,
				"fieldtype": "Check",
				"label": "Only Carries Other Categories",
				"insert_after": CATEGORY_SWITCH,
				"hidden": 1,
				"read_only": 1,
				"no_copy": 1,
				"description": "Not shown itself, it hides nothing below it. Its own switch, once used, ends that.",
			}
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
				"fieldname": "custom_return_label",
				"fieldtype": "Select",
				"options": "None\nSwiss Post\nOwn label",
				"default": "None",
				"label": "Return Label",
				"insert_after": "custom_online_returns_off",
				"description": "The label a buyer prints when the shop pays the way back.",
			},
			{
				"fieldname": "custom_return_label_file",
				"fieldtype": "Attach",
				"label": "Own Return Label",
				"insert_after": "custom_return_label",
				"depends_on": "eval:doc.custom_return_label == 'Own label'",
			},
			{
				"fieldname": "custom_buyer_return_label",
				"fieldtype": "Select",
				"options": "None\nSwiss Post",
				"default": "None",
				"label": "Return Label When The Buyer Pays",
				"insert_after": "custom_return_label_file",
				"description": "Swiss Post: the label is ready, and the buyer pays at the counter.",
			},
			{
				"fieldname": "custom_exchange_leaves",
				"fieldtype": "Select",
				"options": "When the first is back\nAt once",
				"default": "When the first is back",
				"label": "An Exchanged Item Leaves",
				"insert_after": "custom_buyer_return_label",
			},
			{
				"fieldname": "custom_no_return_in_store",
				"fieldtype": "Check",
				"label": "Nothing Is Brought Back To The Shop",
				"insert_after": "custom_exchange_leaves",
			},
			{
				"fieldname": "custom_return_sheet",
				"fieldtype": "Check",
				"label": "A Return Sheet In Each Parcel",
				"insert_after": "custom_no_return_in_store",
				"description": "Printed with the packing slip: how to try, how to send back, and the return label.",
			},
			{
				"fieldname": "custom_return_sheet_label",
				"fieldtype": "Select",
				"options": "None\nCustomer\nShop",
				"default": "None",
				"label": "Label On The Sheet Paid By",
				"insert_after": "custom_return_sheet",
				"depends_on": "custom_return_sheet",
			},
			{
				"fieldname": "custom_return_sheet_paper",
				"fieldtype": "Select",
				"options": "Plain paper\nPeel-off label",
				"default": "Plain paper",
				"label": "Paper Of The Sheet",
				"insert_after": "custom_return_sheet_label",
				"depends_on": "custom_return_sheet",
			},
			{
				"fieldname": "custom_return_sheet_tips",
				"fieldtype": "Small Text",
				"label": "Tips On The Sheet",
				"insert_after": "custom_return_sheet_paper",
				"hidden": 1,
				"description": "Written in the return settings of the shop: a list of three, empty for one left as it was given.",
			},
			{
				"fieldname": "custom_promise_note",
				"fieldtype": "Small Text",
				"label": "Promise Note",
				"insert_after": "custom_return_sheet_tips",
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
	# What each reason offers and who pays the way back (orders/return_requests.py); the order of an exchanged item.
	"returns": {
		"Return Reason": [
			{
				"fieldname": "custom_offers",
				"fieldtype": "Select",
				"options": "Exchange or refund\nExchange\nRefund",
				"default": "Refund",
				"label": "The Shop Offers",
				"insert_after": "display_name",
				"in_list_view": 1,
			},
			{
				"fieldname": "custom_paid_by",
				"fieldtype": "Select",
				"options": "Shop\nCustomer",
				"default": "Customer",
				"label": "Way Back Paid By",
				"insert_after": "custom_offers",
				"in_list_view": 1,
			},
		],
		"Sales Order": [
			{
				"fieldname": "commera_exchange_of",  # neo_order_access.EXCHANGE_FIELD
				"fieldtype": "Link",
				"options": "Commera Return Request",
				"label": "Exchange For Return",
				"insert_after": "po_no",
				"read_only": 1,
				"no_copy": 1,
				"print_hide": 1,
				"search_index": 1,
			}
		],
		# The return label printed on the sheet of a parcel (orders/return_sheet.py).
		"Delivery Note": [
			{
				"fieldname": "custom_return_label_number",
				"fieldtype": "Data",
				"label": "Return Label Number",
				"insert_after": "custom_label_printed_at",
				"search_index": 1,
				**KEPT_BY_THE_SHOP,
			},
			{
				"fieldname": "custom_return_label_paid_by",
				"fieldtype": "Select",
				"options": "\nShop\nCustomer",
				"label": "Return Label Paid By",
				"insert_after": "custom_return_label_number",
				**KEPT_BY_THE_SHOP,
			},
			{
				"fieldname": "custom_return_label_made_at",
				"fieldtype": "Datetime",
				"label": "Return Label Made At",
				"insert_after": "custom_return_label_paid_by",
				**KEPT_BY_THE_SHOP,
			},
			{
				"fieldname": "custom_return_back_at",
				"fieldtype": "Datetime",
				"label": "Parcel Back At",
				"insert_after": "custom_return_label_made_at",
				"description": "The parcel came back by its return label, before anybody received it.",
				**KEPT_BY_THE_SHOP,
			},
		],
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
				"label": "Every Shop Is Closed",
				"insert_after": "custom_quote_mode",
				"description": "Visitors read the message in place of the products and the cart. The website, the accounts, the payments begun "
				"and the quotes sent stay open.",
			},
			{
				"fieldname": "custom_maintenance_message",
				"fieldtype": "Small Text",
				"label": "What Visitors Read",
				"insert_after": "custom_maintenance",
				"depends_on": "custom_maintenance",
			},
			{
				"fieldname": "custom_maintenance_ends",
				"fieldtype": "Datetime",
				"label": "Opens Again On",
				"insert_after": "custom_maintenance_message",
				"depends_on": "custom_maintenance",
			},
			{
				"fieldname": "custom_default_sort",
				"fieldtype": "Select",
				"label": "Lists Open On",
				"options": "\nNew arrivals\nPrice, low to high\nPrice, high to low",
				"insert_after": "custom_maintenance_ends",
				"description": "The order a product list opens in; empty keeps the shop's own.",
			},
			{
				"fieldname": "custom_hide_currency_symbol",
				"fieldtype": "Select",
				"label": "Hide The Currency Symbol",
				"options": "\nYes\nNo",
				"insert_after": "custom_default_sort",
				"description": "The shop shows its currency unless this says Yes, whatever the ERP does on its own documents.",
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
	"backorder": {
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


def takes_fields(doctype: str) -> bool:
	"""//// Neoffice — whether the site has this DocType and all it links to: without them Frappe refuses any new field."""
	if not frappe.db.exists("DocType", doctype):
		return False
	links = frappe.get_all("DocField", {"parent": doctype, "fieldtype": "Link"}, pluck="options")
	return all(frappe.db.exists("DocType", target) for target in set(links) if target)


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
		if takes_fields(doctype)
	}
	# //// Neoffice — read before the field is made: a column already there holds the merchant's own choices.
	switch_comes = any(
		field["fieldname"] == CATEGORY_SWITCH for field in fields_by_doctype.get("Item Group", [])
	) and not frappe.db.has_column("Item Group", CATEGORY_SWITCH)
	if any(fields_by_doctype.values()):
		create_custom_fields(fields_by_doctype, update=True)
	if switch_comes:
		show_every_category()
	if "Website Item" in fields_by_doctype:
		index_the_sheets()
	if not names or "google_feed" in names:
		merchant_feed_rules.write_default_choice()


def index_the_sheets():
	"""//// Neoffice — the shop looks for a Website Item by its item, at every list and every price: that column had no index."""
	from commera.customizations import create_property_setter

	create_property_setter(
		{
			"doctype": "Website Item",
			"fieldname": "item_code",
			"property": "search_index",
			"value": "1",
			"property_type": "Check",
		}
	)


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
