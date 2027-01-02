# //// Neoffice — added file (no upstream equivalent)
"""Neoffice's hooks. hooks.py stays upstream's; its last lines call `apply`, which sets these beside upstream's own.

A variable below is a hook, written as in any hooks.py: what it says is added after what upstream says, as Frappe adds
up the hooks of two apps. The order of upstream's handlers never changes. The four tables at the end say the rest: ours
that run before upstream's, ours that run between two of upstream's, what upstream declares and does not run here, and
the doctype that has another name. `test_neoffice_hooks` fails when upstream moves a name one of them counts on."""

from types import FunctionType, ModuleType

import frappe

# The old shop's sitemap index, while that app is installed, lists Commera's pages too.
sitemap_index_entries = ["commera.site_sitemap.index_entries"]

# neoffice_theme's Catégories screen draws the shop's category tree: Store Collections only holds
# categories, and a change (a new order writes the weight without events) is drawn on the shop's pages at once.
shop_category_holders = ["Store Collections"]

# And links to the page of a category that has no `route` (the webshop alone wrote one).
shop_category_addresses = ["commera.webshop_catalog.category_pages.get_category_addresses"]

# And says which ones are off and hide nothing below: they were so in the shop this one replaced.
shop_category_carriers = ["commera.webshop_catalog.carriers.get_carriers"]

shop_categories_changed = ["commera.storefront.cache.bump_catalog_and_shop"]

# Frappe clears a site's whole cache for a renamed customer or a changed role. These are held nowhere else: a preview
# of prices, the report and the lock of a job, the code that takes a buyer to the checkout. Each one expires.
persistent_cache_keys = [
	"commera:bulk_*",
	"commera:variant_job*",
	"commera:translation_import:*",
	"commera:erpnext_import:*",
	"commera:storefront_checkout:*",
	"commera_follow_left_to_the_takeover",
	# The numbers under which the shop keeps its answers (storefront_cache.py). Started again from 1, they are given twice, and
	# a web process that still holds in its own memory the answer of an earlier « 2 » shows it as the new one: an old price.
	"commera:sf_epochs",
]

# A rule on the whole sale never takes more off an open cart than its goods cost (our fork of ERPNext asks).
choose_transaction_pricing_rules = ["commera.orders.cart_totals.stop_at_the_goods"]

before_request = [
	# A link with ?sp= or ?coupon= keeps its code for the cart and the checkout (referral_links.py)
	"commera.referral_links.remember_link_codes",
	"commera.commera_loyalty.card_price.guard_price_lists",
]
before_job = ["commera.commera_loyalty.card_price.guard_price_lists"]
# A visitor who comes in by a link keeps the cart they filled: read at the sign-in, moved again at the end of its request.
on_session_creation = ["commera.neo_sign_in_link.remember_guest_cart"]
after_request = [
	"commera.neo_sign_in_link.keep_guest_cart_of_a_link",
	# The answer that makes a partner API key is kept by no cache (partner_api/key_response.py).
	"commera.commera_b2b.partner_api.key_response.keep_a_key_out_of_caches",
	# The old shop's /llms.txt names categories and brands at addresses Commera now redirects: this
	# follows them to where they lead (listed_addresses.py). Delete with the old shop.
	"commera.listed_addresses.follow_the_card",
	"commera.site_home.leave_out_the_shops_text",
]
website_route_rules = [
	{"from_route": "/cart/quote", "to_route": "/cart/quote"},  # asks for a quote, no cart link
]

# Pages a buyer is sent to after a payment or by an e-mail stay open while the website is in maintenance: read by our fork of
# Frappe; the old shop declared its own in webshop's hooks (neoffice-maintenance#2171).
website_maintenance_open_routes = [
	"account/orders/confirmation",
	"account/orders/detail",
	"account/orders/gift-card",  # the card to print, from its e-mail
	"account/quotes/detail",  # a quote opened by the link of its e-mail
	"thank-you",  # the old shop's, where its payments end
	"track-order",
	"twint-pay",
	"account/invoices/pay",  # a buyer comes back there from the provider (invoice_payments.py)
]

# The shop's terms of sale as the site editor and the footer name them (builder's `site_sales_terms`):
# the text the merchant keeps in Commera Settings and the page that shows it (www/terms-and-conditions).
site_sales_terms = ["commera.commera_b2b.terms.get_site_sales_terms"]

# ERPNext opens a customer's draft on its portal and its print: a quote not sent yet tells its prices to nobody
has_website_permission = {"Quotation": "commera.b2b.quote_access.is_open_on_the_portal"}

page_renderer = [
	# The Payrexx return of a payment opened here goes to the order confirmation (commera_swiss_payments)
	"commera.commera_swiss_payments.return_page.ReturnPageRenderer",
	# After the pages of this shop: once it is open, what only the old one would draw is a page nobody knows
	"commera.old_shop_pages.SilentShopPage",
]

# bwhtech/commera#837 (open upstream): Bob's tools and guide through a workspace, as Builder asks since it
# deprecated builder_agent_tools and builder_agent_context. To remove when upstream merges a workspace of its own.
builder_agent_workspace = "commera.builder_themes.agent_workspace.CommeraWorkspace"
# Fallback for Builder v1.40.x before builder_agent_workspace; drop once pyproject raises the builder floor.
builder_agent_context = ["commera.builder_themes.agent_context.get_legacy_agent_context"]

doctype_js = {
	# "Payment received" on a transfer order's request (commera_b2b)
	"Payment Request": "public/js/extends/payment_request.js",
	# Refund on an order a part of which came back (orders/refund_offer.py), called by upstream's sales_order.js
	"Sales Order": "public/js/extends/refund_offer.js",
	# The item's one button towards the shop (webshop_catalog/put_online.py)
	"Item": ["public/js/extends/item_online.js"],
}

# The texts the theme's translation cannot read from a column: the sections of the shop's theme
neoffice_translation_sources = {"Shop Theme": "commera.localization.theme_units"}

commera_hooks = {
	# A code of the old shop is still a coupon at the till: its uses are counted once.
	"validate_discount_code": ["commera.webshop_catalog.coupons.refuse_used_up_code"],
	"shipping_providers": [
		"Swiss Post Shipping Settings"
	],  # parcel labels and stamps (shipping/swiss_post.py)
	"payment_connectors": [
		# PayPal on its own line (paypal/gateway.py): its fee, its shops and its groups.
		"PayPal Gateway Settings",
		# The Swiss gateways of the payments app (commera_swiss_payments)
		"Payrexx Gateway Settings",
		"Wallee Gateway Settings",
		"Twint Gateway Settings",
		# Paying without a gateway (commera_b2b)
		"Transfer Before Shipping Payment Settings",
		"On Account Payment Settings",
		"Pay at Pickup Payment Settings",
	],
	# A method limited to a customer group is offered to it only (commera_b2b)
	"payment_methods": ["commera.commera_b2b.audience.filter_methods_by_audience"],
}

# The emails after an order (automation/follow_ups.py)
automation_actions = [
	"commera.automation.follow_up_steps.ChooseOrders",
	"commera.automation.follow_up_steps.SendFollowUpEmail",
]

# Quest runs the shop's automations (automation/engine.py): it offers Commera's steps to its flows.
quest_automation_extensions = ["commera.automation.quest_nodes"]

# The webshop writes a used unit's `sold` without saving: it says so here.
webshop_sold_changed = ["commera.webshop_catalog.follow.on_sold_change"]

# The webshop refuses to merge two items that each have a Website Item: here the two become one.
merge_website_items = ["commera.merged_products.merge_website_items"]

# neoffice_theme sets the points of a sale aside while ERPNext books its return: a checkout holds the gift card before
# the points, so a return does too.
neoffice_locks_before_points = ["commera.commera_loyalty.returns.before_submit"]

# neoffice_theme takes back the points a sale earned in the proportion of what comes back.
neoffice_count_for_points = ["commera.commera_loyalty.earning.count_for_points"]

# neoffice_theme gives back the points that paid any sale, but those of our orders, which their credit note gives back here.
neoffice_points_given_back_elsewhere = ["commera.commera_loyalty.returns.gives_the_points_back"]

# neoffice_theme counts the surcharges and the payment fee of a document before our own before_validate: the document
# needs its share of its order's discount by then, not the whole of it.
neoffice_share_copied_discount = ["commera.discounts.document_shares.share_copied_discount"]

# The payments app's page of Stripe leads to the shop's own switch, and says how it stands.
payments_shop_screen = "commera.commera_payment_gateways.neoffice_stripe.get_shop_screen"

doc_events = {
	# Stripe says a payment came: the shop's own is read at once (payments app, neoffice_stripe).
	"Webhook Event Log": {
		"after_insert": "commera.commera_payment_gateways.neoffice_stripe.on_stripe_event",
	},
	# A method's surcharge needs a percentage that makes sense and an account (method_rules).
	(
		"Stripe Gateway Settings",
		"PayPal Gateway Settings",
		"Payrexx Gateway Settings",
		"Wallee Gateway Settings",
		"Twint Gateway Settings",
		"Transfer Before Shipping Payment Settings",
		"On Account Payment Settings",
		"Pay at Pickup Payment Settings",
	): {"validate": "commera.commera_b2b.method_rules.validate_method_rules"},
	# Its page is the shop's last contact (shop_contact.py): switched off, no kept page links it any more.
	"Contact Us Settings": {"on_update": "commera.storefront.cache.bump_shop"},
	"User": {
		"on_trash": "commera.analytics.carts.forget_user",  # see ignore_links_on_delete
		"after_delete": "commera.commera_b2b.partner_api.merged_customers.forget_buyer",
	},
	# The Website Item is the source of the catalogue: its product follows it, and `published` ticked there puts the
	# pages of its product online (follow.py).
	"Website Item": {
		# Several shops: a new item is sold where the pages of its product are (shop_listing.py)
		"before_insert": [
			"commera.webshop_catalog.shop_listing.follow_the_pages",
			"commera.webshop_catalog.shop_sheet.take_from_model",
		],
		"validate": "commera.webshop_catalog.website_items.keep_store_address",
		"on_update": "commera.webshop_catalog.follow.on_website_item_change",
		"on_trash": "commera.webshop_catalog.follow.on_website_item_change",
	},
	"Item Group": {
		# A category made from the dashboard is on the shop (webshop_catalog/category_pages.py).
		"before_insert": "commera.webshop_catalog.category_pages.show_new_category",
		# One that only carried others closes its branch once somebody uses its switch (webshop_catalog/carriers.py).
		"validate": "commera.webshop_catalog.carriers.follow_the_switch",
		# The pages drawn with a site menu that shows the categories are drawn again
		"on_update": [
			"commera.site_menu_links.forget_the_pages",
			"commera.webshop_catalog.category_pages.forget_the_sitemaps",
		],
		"on_trash": [
			"commera.site_menu_links.forget_the_pages",
			"commera.webshop_catalog.category_pages.forget_the_sitemaps",
		],
		"after_rename": [
			"commera.site_menu_links.forget_the_pages",
			"commera.webshop_catalog.category_pages.forget_the_sitemaps",
		],
		# The page of a category deleted in the ERP goes with it, its old addresses lead above.
		"after_delete": "commera.webshop_catalog.category_pages.follow_deleted_group",
	},
	# A menu links the terms of sale only while a page answers there: its pages are drawn again with it.
	"Terms and Conditions": {
		"on_update": "commera.commera_b2b.terms.forget_the_pages",
		"on_trash": "commera.commera_b2b.terms.forget_the_pages",
	},
	"Web Page": {
		"on_update": "commera.commera_b2b.terms.forget_the_pages",
		"on_trash": "commera.commera_b2b.terms.forget_the_pages",
	},
	"Builder Page": {
		"on_update": "commera.commera_b2b.terms.forget_the_pages",
		"on_trash": "commera.commera_b2b.terms.forget_the_pages",
	},
	"Commera Settings": {
		# The return period the product page promises is the one a request is held to.
		"validate": [
			"commera.webshop_catalog.trust.keep_return_period",
			"commera.orders.return_requests.keep_reasons_with_the_delay",  # after the delay above
		],
	},
	"Coupon Code": {"validate": "commera.discounts.neo_codes.keep_shop_coupon"},
	# A shop discount is a Pricing Rule (discounts/records.py), no longer upstream's "Commera Discount": it stays out of
	# the ERP's engine, it is kept once orders used it, and its changes clear the cache.
	"Pricing Rule": {
		"validate": "commera.discounts.records.keep_out_of_the_erp_engine",
		"on_update": [
			"commera.discounts.selection.clear_automatic_discounts_cache",
			"commera.storefront.cache.bump_discounts",
			"commera.discounts.records.mirror_codes",  # its codes follow its dates
			"commera.discounts.neo_activity.keep_history",
		],
		"on_trash": [
			"commera.discounts.selection.clear_automatic_discounts_cache",
			"commera.storefront.cache.bump_discounts",
		],
	},
	# What a reseller made goes with them, and two records merged keep one brand (reseller_catalogues/access.py)
	"Customer": {
		"before_rename": [
			"commera.commera_b2b.partner_api.merged_customers.set_access_aside",  # first: it may refuse the merge
			"commera.commera_b2b.reseller_catalogues.access.keep_one_of_each",
		],
		"after_rename": "commera.commera_b2b.partner_api.merged_customers.join_accesses",
		"on_trash": "commera.commera_b2b.reseller_catalogues.access.forget_customer",
	},
	# A selling rule is a delivery option of the shop (shipping/rule_services.py).
	"Shipping Rule": {
		"on_update": "commera.shipping.rule_services.sync_rule_service",
		"on_trash": "commera.shipping.rule_services.release_rule_service",
		"after_rename": "commera.shipping.rule_services.follow_renamed_rule",
	},
	# An option whose buyers come to the shop is never offered as a delivery (shipping/collected.py).
	"Shipping Service": {"before_validate": "commera.shipping.collected.keep_it_off"},
	# A refund the provider confirms or gives up later is told to the shop (commera/refunds.py)
	"Gateway Refund": {
		"before_validate": "commera.side_jobs.keep_a_place",
		"on_update": "commera.refunds.on_gateway_refund_update",
	},
	# What an order, a payment, an invoice or a refund queues finds a place, however full the queue is (side_jobs.py).
	"Gateway Payment Request": {"before_validate": "commera.side_jobs.keep_a_place"},
	# A payment the payments app confirms places the order here (commera_swiss_payments)
	"Payment Intent": {
		"before_validate": "commera.side_jobs.keep_a_place",
		"on_update": "commera.commera_swiss_payments.bridge.on_payment_intent_update",
	},
	# The shops a payment method, a delivery option, a product listing or a cart names are kept as text:
	# a renamed shop is followed, and a shop a method or an option names cannot be deleted (commera/shop_names.py).
	"Website Profile": {
		"validate": "commera.api.admin.shops.forget_the_check",
		"on_update": "commera.storefront.cache.bump_catalog_and_shop",
		"after_rename": "commera.shop_names.follow_the_rename",
		"on_trash": "commera.shop_names.refuse_while_cited",
	},
	"Quotation": {
		"on_discard": "commera.b2b.quote_access.keep_untold",  # Frappe 16 only
		"before_submit": "commera.b2b.quote_destination.keep_priced_country",
		"before_validate": [
			"commera.side_jobs.keep_a_place",
			"commera.webshop_catalog.way_back.free_the_cart",
		],
		"on_trash": "commera.webshop_catalog.way_back.free_the_cart",
	},
	"Sales Order": {
		"before_insert": [
			"commera.commera_loyalty.orders.prepare_order",  # the gift card (commera_loyalty)
			"commera.commera_loyalty.points_orders.prepare_order",
			"commera.orders.neo_pickup.hold_goods_at_the_place",  # reserved where it is collected
			"commera.orders.erp_delivery.say_it_is_collected",  # on no driver's round
			# A shop that sells from a group: a line of the ERP names one warehouse (webshop_catalog/order_warehouses.py).
			"commera.webshop_catalog.order_warehouses.leave_the_group",
			"commera.orders.kept_number.leave_the_deleted_amendments_theirs",
		],
		"before_validate": [
			"commera.side_jobs.keep_a_place",
			"commera.webshop_catalog.former_notices.leave_it_to_ours",
		],
		"before_cancel": "commera.side_jobs.keep_a_place",
		"before_change": [
			"commera.commera_loyalty.orders.stay_closed",
			"commera.commera_loyalty.points_orders.follow_closing",  # points
		],
		"after_insert": [
			"commera.discounts.neo_usage.record_uses_on_placement",
			"commera.webshop_catalog.former_notices.confirm_what_it_began",
		],
		"on_submit": [
			# The merchant's submit of a draft the partner API sent asks for the money, as the cart does.
			"commera.commera_b2b.partner_api.orders.settle_a_confirmed_draft",
			"commera.webshop_catalog.former_notices.confirm_what_it_began",
			"commera.multi_warehouse.events.on_order_submit",  # what a supplier holds is ordered from them
		],
		"on_cancel": [
			"commera.commera_loyalty.orders.give_card_back",
			"commera.commera_loyalty.points_orders.release_on_cancel",
			"commera.refunds.void_requests_on_cancel",
			"commera.discounts.neo_usage.release_discount_uses",  # the codes come back
		],
		"on_trash": [
			"commera.orders.deleted_order.forget_the_order",  # its number can come back
			"commera.discounts.neo_usage.release_discount_uses",  # a placed draft is deleted
			"commera.orders.kept_number.put_the_series_aside",  # and no order of the shop gives its own back
		],
		"after_delete": "commera.orders.kept_number.give_the_series_back",
	},
	# A cancelled journal of a gift card gives the card its balance back, and the one of a credit note
	# takes again what it gave (commera_loyalty)
	"Journal Entry": {
		"before_submit": "commera.refunds.leave_the_credit_limit",  # a credit note set against an invoice
		"on_cancel": [
			"commera.commera_loyalty.orders.give_back_for_journal",
			"commera.commera_loyalty.returns.on_journal_cancel",
		],
	},
	# The points credited are the points announced (commera_loyalty)
	"Loyalty Point Entry": {"before_insert": "commera.commera_loyalty.earning.settle_entry"},
	"Loyalty Program": {"on_update": "commera.storefront.cache.bump_shop"},
	# The page of a bundle shows its parts and has the stock of the scarcest (webshop_catalog/product_bundle.py).
	"Product Bundle": {
		"on_update": "commera.storefront.cache.bump_catalog",
		"on_trash": "commera.storefront.cache.bump_catalog",
	},
	"Item": {
		# The form offers to put the item online, or to go and see it there
		"onload": "commera.webshop_catalog.put_online.tell_the_form",
		# Its Website Item takes its name, its group… once the webshop is gone
		"on_update": "commera.webshop_catalog.item_sync.on_item_update",
		# An item merged into another: its page and all that leads to it follow the product kept
		"before_rename": "commera.merged_products.note_pages_before_merge",
		"after_rename": "commera.merged_products.follow_merged_item",
		# An item deleted by force goes off sale once the webshop is gone
		"after_delete": "commera.webshop_catalog.item_sync.on_item_deleted",
	},
	# An item on request for want of a price shows the first one it gets.
	"Item Price": {"after_insert": "commera.webshop_catalog.storefront.show_first_price"},
	"Style Attribute Variant": {
		# Several shops: a new colour is sold where its product is (shop_catalogue.py)
		"before_insert": "commera.shop_catalogue.follow_the_product",
		# The addresses that led to the page lead to another of the product, or leave with it
		"after_delete": "commera.old_addresses.follow_deleted_page",
	},
	# The shop reads the site's menus too (commera.site_menu_links).
	"Site Menu": {
		"on_update": "commera.commera.doctype.commera_menu.menu_links.clear_menu_tree_cache",
		"on_trash": "commera.commera.doctype.commera_menu.menu_links.clear_menu_tree_cache",
	},
	# A question shown on a product's page, changed or taken off it (product_questions.py).
	"Website Message": {
		"on_change": "commera.product_questions.refresh_pages",
		"on_trash": "commera.product_questions.refresh_pages",
	},
	# The theme translates the section texts: a change of the theme, of its settings or of a layout asks it to read them again
	"Shop Theme": {"on_update": "commera.localization.theme_units.mark_theme_texts"},
	"Shop Theme Settings": {"on_update": "commera.localization.theme_units.mark_theme_texts"},
	"Theme Layout": {
		"on_update": "commera.localization.theme_units.mark_theme_texts",
		"on_trash": "commera.localization.theme_units.mark_theme_texts",
	},
	# The theme's own doctype, see OTHER_NAMES: a translation written in the theme's store (its Translations screen, the
	# automatic translation or the shop's page) refreshes what shows the text
	"Content Translation": {
		"on_update": "commera.localization.theme_store.translation_changed",
		"on_trash": "commera.localization.theme_store.translation_changed",
	},
	# A category page and the categories page show a slideshow (webshop_catalog/listing.py).
	"Website Slideshow": {
		"on_update": "commera.storefront.cache.bump_catalog",
		"on_trash": "commera.storefront.cache.bump_catalog",
	},
	"Sales Invoice": {
		# ERPNext gives the whole discount of the sale to one article that comes back
		"before_insert": "commera.orders.copied_discount.share_the_copied_discount",
		"before_validate": [
			"commera.side_jobs.keep_a_place",
			"commera.orders.copied_discount.share_the_copied_discount",
			"commera.orders.refund_offer.name_the_order",  # a line written by hand is the order's
		],
		# An invoice paid from the account (invoice_payments.py).
		"on_late_payment": "commera.invoice_payments.book_late_payment",
		"on_submit": [
			"commera.commera_loyalty.sales.on_invoice_submit",  # the gift cards of the sale
			"commera.commera_loyalty.points_orders.hold_again",  # what is left to bill
			"commera.commera_loyalty.returns.on_submit",  # a return gives back points and card
			"commera.multi_warehouse.events.on_invoice_submit",  # billed without an order
		],
		"before_submit": [
			"commera.commera_loyalty.returns.before_submit",
			"commera.orders.exchanges.refuse_to_send_too_early",  # an invoice that moves the stock sends the goods
			"commera.orders.exchanges.refuse_to_credit_the_new_item",  # the note of the first item pays its invoice
		],
		"before_cancel": [
			"commera.side_jobs.keep_a_place",
			"commera.commera_loyalty.returns.before_cancel",
			"commera.orders.exchanges.before_cancel",  # the credit note paid the new item
		],
		"on_update": "commera.commera_loyalty.points_orders.hold_again_for_draft",
		"on_cancel": [
			"commera.commera_loyalty.sales.on_invoice_cancel",
			"commera.commera_loyalty.points_orders.hold_again",
			"commera.commera_loyalty.returns.on_cancel",
			"commera.discounts.neo_usage.release_discount_uses",  # a sale billed at the desk
		],
	},
	"Payment Entry": {
		"before_validate": "commera.side_jobs.keep_a_place",
		"before_cancel": "commera.side_jobs.keep_a_place",
		# A transfer order's money closes its Payment Request the ERPNext way (commera_b2b), and a
		# refund is asked of the provider before the entry is submitted.
		"before_submit": [
			"commera.commera_b2b.offline.link_transfer_request",
			"commera.commera_payment_gateways.payment_entry.before_submit",
		],
		"on_submit": [
			"commera.commera_b2b.offline.release_orders_paid_by",  # money booked for a transfer order releases it
			"commera.commera_loyalty.sales.mint_paid_by",  # the gift cards of a paid sale
		],
		"on_cancel": [
			"commera.commera_b2b.offline.hold_orders_unpaid_by",  # a transfer order owes its money again: held again
			"commera.commera_loyalty.sales.void_unpaid",  # the sale is unpaid again
		],
	},
	"Purchase Receipt": {"on_submit": "commera.multi_warehouse.events.on_receipt_submit"},
	# The record of the desk's returns window (the theme's): it names the credit note of the return
	"Customer Return": {"on_change": "commera.orders.return_requests.follow_customer_return"},
	"Delivery Note": {
		# ERPNext gives the whole discount of the sale to one article that comes back
		"before_insert": "commera.orders.copied_discount.share_the_copied_discount",
		"before_validate": [
			"commera.side_jobs.keep_a_place",
			"commera.orders.copied_discount.share_the_copied_discount",
		],
		# Goods whose money went back in full do not leave.
		"before_submit": [
			"commera.refunds.refuse_shipping_a_refunded_order",
			"commera.orders.exchanges.refuse_to_send_too_early",  # the first item comes back before the new one leaves
			"commera.orders.exchanges.require_a_whole_exchange",  # and it comes back whole, or as a refund
			"commera.orders.neo_delivery_note.before_submit",  # one credit note per return
		],
		"on_submit": "commera.orders.neo_delivery_note.on_submit",  # the buyer's request, the Swiss Post label
		"before_cancel": [
			"commera.side_jobs.keep_a_place",
			"commera.orders.neo_delivery_note.before_cancel",  # its credit note first
		],
		"on_cancel": "commera.orders.neo_delivery_note.on_cancel",  # the buyer's return request
	},
}

jinja = {
	"methods": [
		"commera.account_menu.get_account_menu",  # the shop account's menu
		"commera.shop_name.get_shop_details",  # a shop its merchant has not named has a name too
		"commera.neo_sign_in.opens_accounts",  # whether every address gets a code (auth_form.html)
		# The gift card's page and the account's list of cards (commera_loyalty).
		"commera.commera_loyalty.product.get_gift_card_offer_of",
		"commera.commera_loyalty.card_page.describe_gift_card_page",
		"commera.commera_loyalty.card_page.draw_card_tile",
		"commera.commera_loyalty.cart.takes_gift_cards",
		"commera.commera_loyalty.product.get_gift_card_url",
		"commera.commera_loyalty.account.get_my_gift_cards",
		"commera.commera_loyalty.buyer.get_points_line",  # "Earn 24 points", on a card
		"commera.commera_loyalty.buyer.get_points_lines",  # the same on a page, size by size
		"commera.commera_loyalty.buyer.get_points_page",  # the account's page
		# A line that takes a choice which prices it, a course's duration.
		"commera.line_choices.get_line_choice_of",
		# The terms of sale the checkout makes a buyer accept.
		"commera.commera_b2b.terms.get_checkout_terms_text",
		# A reseller's catalogues: the fonts of their pages, and the sheets of a product.
		"commera.commera_b2b.reseller_catalogues.pages.get_catalogue_fonts",
		"commera.commera_b2b.reseller_catalogues.sheet.get_product_sheets",
		# The most units a line of the cart takes: the pages say it before the cart refuses (base.html).
		"commera.commera.doctype.commera_cart.commera_cart.get_max_line_quantity",
		# The language a page tells its calls, when the website profile adds it (frappe-call-script.html).
		"commera.localization.theme_content.get_profile_page_language",
		# Why the shop refused the code of a link, on the cart and the checkout.
		"commera.referral_links.get_link_code_refusal",
		# The pictures, references, stock and free delivery of the product page.
		"commera.webshop_catalog.product_page.describe_product_page",
		"commera.webshop_catalog.product_page.shows_free_delivery",
		"commera.webshop_catalog.card_marks.get_card_reader",  # the hearts and the bells of the cards
		# "per box", "2 boxes": the unit of what is not sold by the piece.
		"commera.webshop_catalog.quantities.describe_unit",
		"commera.webshop_catalog.quantities.write_price_unit",
		# The question a visitor may ask on the page, and those the merchant shows there.
		"commera.product_questions.get_product_questions",
		# The shop's header section asks whether the Builder's header takes its place.
		"commera.shop_chrome.builder_header_on",
		# The shop's header drops its cart where the shop takes no order.
		"commera.guest_gates.takes_no_order",
		"commera.guest_gates.is_cart_closed",
		"commera.guest_gates.asks_to_sign_in",
		"commera.guest_gates.has_request_cart",
		"commera.guest_gates.is_quote_mode",
		"commera.guest_gates.hides_prices",
		"commera.guest_gates.shows_no_price",
		# Whether the reader may ask for a quote, and what the shop announces.
		"commera.b2b.quote_requests.get_quote_offer",
		# A visitor of a shop for businesses gets no cart in its pages, and its wall offers the request of an account
		# only where it can be filed.
		"commera.shop.refuses_visitor_orders",
		"commera.b2b.visitor_request.can_request_account",
		# The pages a closed shop keeps open show no way to its catalogue (base.html, header.html).
		"commera.storefront.access.is_storefront_hidden",
		# The product and brand carousels a Builder page includes.
		"commera.builder_blocks.commera_carousel_products",
		"commera.builder_blocks.commera_carousel_brands",
		"commera.builder_blocks.commera_carousel_link",
		"commera.builder_blocks.commera_carousel_first_print",
		"commera.builder_blocks.commera_carousel_id",
	],
}
update_website_context = [
	# The portal's pages draw the shop account's menu (account_menu.py)
	"commera.account_menu.update_website_context",
	# The site's own sign-in page leads a professional to the shop's form (b2b/account_request.py)
	"commera.b2b.account_request.name_the_page",
]

user_data_fields = [
	{"doctype": "Commera Cart Record", "filter_by": "user", "redact_fields": ["user"]}
]  # analytics/carts.py
ignore_links_on_delete = [
	"Commera Return Request",  # it says what a buyer asked; it must never hold an order back
	# What a reseller put in a catalogue must never hold back a product, a category, a brand or a customer.
	"Commera Catalogue Access",
	"Commera Catalogue Choice",
	"Commera Reseller Catalogue",
	"Commera Reseller Feed",
	"Commera Reseller Markup",
	"Commera Reseller Profile",
	# A cart that is counted (analytics/carts.py) must never hold a customer's account or a quotation.
	"Commera Cart Record",
]

# Frappe 15 puts "/assets/" before these paths itself; Frappe 16 takes them whole, as upstream writes them.
if int(frappe.__version__.split(".")[0]) < 16:
	app_include_icons = ["commera/icons/module-icons.svg"]

# The shop's administrator reaches the shop's rules and codes, not the ERP's others nor gift cards.
permission_query_conditions = {
	"Pricing Rule": "commera.discounts.permissions.get_rule_conditions",
	"Coupon Code": "commera.discounts.permissions.get_code_conditions",
}

has_permission = {
	"Pricing Rule": "commera.discounts.permissions.has_rule_permission",
	"Coupon Code": "commera.discounts.permissions.has_code_permission",
}

extend_doctype_class = {
	"Pricing Rule": [
		"commera.discounts.neo_activity.ShopRuleHistory"
	],  # the history the discount's page shows
	"Shipment": ["commera.shipping.labelled_shipment.LabelledShipment"],  # Swiss Post labels
	# One price from the page to the invoice, whatever a rule of the ERP reads on the way (web_cart.py)
	"Quotation": ["commera.orders.web_cart.WebCart"],
	"Sales Order": ["commera.orders.web_cart.PaidOrder"],
	"Delivery Note": ["commera.orders.web_cart.PaidPrices"],
	"Sales Invoice": ["commera.orders.web_cart.PaidPrices"],
}
override_whitelisted_methods = {
	# The old shop's quick order fills the shop's cart, not the old one (old_shop_quick_order.py), and its grid shows a
	# wholesale buyer the prices that cart charges.
	"webshop.webshop.quick_order.api.add_lines": "commera.old_shop_quick_order.add_lines",
	"webshop.webshop.quick_order.api.get_matrix": "commera.old_shop_quick_order.get_matrix",
	# « Payment received », which the old shop also draws on a request and on an order: one rule for the money, and
	# ERPNext's own takes a discount off whatever arrived.
	"webshop.webshop.shopping_cart.offline_payment.settle": "commera.commera_b2b.offline.settle",
	# The dashboard's lists that upstream compares letter for letter find a name in every way it is written.
	**{
		f"commera.api.admin.{theirs}": f"commera.api.admin.neo_searches.{ours}"
		for theirs, ours in (
			("customer_emails.get_email_template_options", "get_email_template_options"),
			("discounts.search_targets", "search_targets"),
			("files.get_image_files", "get_image_files"),
			("integrations.get_link_options", "get_provider_options"),
			("navigation.get_link_options", "get_menu_options"),
			("pages.get_pages", "get_pages"),
			("reviews.get_reviews", "get_reviews"),
			("settings.get_link_options", "get_setting_options"),
			("theme_layout.get_preview_entries", "get_preview_entries"),
		)
	},
}

# The journal of the partner API's calls is kept 30 days (commera_b2b/partner_api/journal.py)
default_log_clearing_doctypes = {"Commera Partner Call": 30}

scheduler_events = {
	"cron": {
		"*/5 * * * *": [
			"commera.indexnow_sending.send_changes",
			"commera.closure.open_due_shops",  # a shop closed until an hour opens by itself
			"commera.abandoned_checkout.neo_closed_shop.start_again",  # what was left in it is then reminded
		]
	},
	"hourly": [
		# A sold-out product also comes back by ways no voucher tells (restock.py).
		"commera.webshop_catalog.restock.notify_waiting_shoppers",
	],
	"hourly_long": [
		# A refund the provider never answered is looked up there (lost_refunds.py).
		"commera.commera_payment_gateways.lost_refunds.look_up_all",
		"commera.unplaced_payments.look_after_all",  # money received without an order: placed, or told to the shop
		"commera.commera_loyalty.emails.send_codes_left",  # the code of a gift card sold, whose job was lost
		"commera.webshop_catalog.way_back.go_on",  # the end of a way back to the former shop, held by a payment or stopped
	],
	"daily_long": [
		"commera.checkout.jobs.sync_late_gateway_payments",  # payments confirmed after the hourly run gave up
		"commera.api.admin.shops.check_shop_domains",  # whether the domain of each shop leads here, with its certificate
	],
	"daily": [
		# A cart keeps counting and forgets whose it was, as the abandoned checkouts of upstream.
		"commera.analytics.carts.forget_old_buyers",
		# The partner API's idempotency keys are forgotten 90 days after their order, never while it waits.
		"commera.commera_b2b.partner_api.orders.purge_old_keys",
		# A reseller's catalogues are kept thirty days, and their feeds take the prices of the day.
		"commera.commera_b2b.reseller_catalogues.making.clean_up",
		"commera.commera_b2b.reseller_catalogues.feeds.refresh_all",
		# The codes of an import of gift cards left by a reload do not stay on the server.
		"commera.commera_loyalty.card_import.forget_old_files",
	],
}

# `.TFY.` in the naming series is an ERPNext 16 variable; ERPNext 16 keeps answering it first.
# To remove when the fleet runs Frappe 16.
naming_series_variables = {"TFY": "commera.frappe15.parse_truncated_fiscal_year"}

# The carousels the Builder offers on a page, with the webshop's parameter names so a stored page
# keeps working. The Builder reads this hook (site_ai/components.py); upstream has no such hook.
website_components = [
	{
		"path": "commera/templates/includes/product_carousel.html",
		"replaces": "webshop/templates/includes/product_carousel.html",
		"replaces_when": "commera.builder_blocks.takes_over_webshop_blocks",
		"label": "Products carousel",
		"shows": "a scrollable row of the shop's REAL products, with their pictures, prices and links — never a product drawn by hand",
		"pages": ["accueil", "shop", "one_page"],
		"app": "commera",
		"data_check": "commera.builder_blocks.has_pictured_products",
		"params": [
			{
				"name": "carousel_title",
				"label": "Title",
				"type": "str",
				"default": "",
				"about": "the heading over the row, in the site's language",
			},
			{
				"name": "carousel_limit",
				"label": "How many products",
				"min": 1,
				"type": "int",
				"default": 8,
				"about": "how many products",
			},
			{
				"name": "carousel_sort_by",
				"label": "Sorted by",
				"choices": [
					{"value": "creation", "label": "Newest first"},
					{"value": "modified", "label": "Last updated"},
					{"value": "item_name", "label": "Name"},
					{"value": "standard_rate", "label": "Price"},
				],
				"type": "str",
				"default": "creation",
				"about": "creation, modified, item_name or standard_rate",
			},
			{
				"name": "carousel_sort_order",
				"label": "Order",
				"choices": [{"value": "desc", "label": "Descending"}, {"value": "asc", "label": "Ascending"}],
				"type": "str",
				"default": "desc",
				"about": "desc or asc",
			},
			{
				"name": "carousel_brand",
				"label": "Only this brand",
				"type": "str",
				"default": "",
				"about": "only the products of that brand, by its exact name",
			},
			{
				"name": "carousel_item_group",
				"label": "Only this category",
				"type": "str",
				"default": "",
				"about": "only the products of that category, by its exact name",
				# The box lists the shop's categories (collections, then item groups) instead of a free text.
				"choices_from": "commera.builder_blocks.get_category_choices",
			},
			{
				"name": "show_discounted_only",
				"label": "Discounted products only",
				"type": "bool",
				"default": False,
				"about": "only the products on sale",
			},
			{
				"name": "hide_without_image",
				"label": "Hide products without a photo",
				"type": "bool",
				"default": False,
				"about": "leave out a product with no photograph",
			},
			{
				"name": "view_more_link",
				"label": "'View more' link",
				"type": "str",
				"default": "",
				# Word for word the Builder's: no address of the old shop
				"about": "where the 'View more' button goes, e.g. the address of the shop's products list",
			},
			{
				"name": "view_more_text",
				"label": "'View more' text",
				"type": "str",
				"default": "View More",
				"about": "what that button reads, in the site's language",
			},
		],
		"needs_shop": True,
		"category": "E-commerce",
		"help": "Two of them on one page show the same products twice: give the second one another order, or only the discounted products.",
		"note": "Two of them on one page is two rows of the same shop: give the second a different sort or show_discounted_only.",
	},
	{
		"path": "commera/templates/includes/brand_carousel.html",
		"replaces": "webshop/templates/includes/brand_carousel.html",
		"replaces_when": "commera.builder_blocks.takes_over_webshop_blocks",
		"label": "Brands carousel",
		"shows": "the brands the shop carries, with their logos",
		"pages": ["accueil", "brands", "shop", "one_page"],
		"app": "commera",
		"data_check": "commera.builder_blocks.has_pictured_brands",
		"params": [
			{
				"name": "carousel_title",
				"label": "Title",
				"type": "str",
				"default": "",
				"about": "the heading over the row",
			},
			{
				"name": "carousel_limit",
				"label": "How many brands",
				"min": 1,
				"type": "int",
				"default": 20,
				"about": "how many brands at most; leave it out for the default, never 0 — 0 draws none",
			},
			{
				"name": "carousel_sort_by",
				"label": "Sorted by",
				"choices": [
					{"value": "brand_name", "label": "Name"},
					{"value": "product_count", "label": "Number of products"},
				],
				"type": "str",
				"default": "brand_name",
				"about": "brand_name or product_count",
			},
			{
				"name": "show_product_count",
				"label": "Show the number of products",
				"type": "bool",
				"default": False,
				"about": "show how many products each brand has",
			},
			{
				"name": "hide_without_image",
				"label": "Hide brands without a logo",
				"type": "bool",
				"default": False,
				"about": "leave out a brand with no logo",
			},
			{
				"name": "view_more_link",
				"label": "'View more' link",
				"type": "str",
				"default": "",
				"about": "where the 'View more' button goes",
			},
			{
				"name": "view_more_text",
				"label": "'View more' text",
				"type": "str",
				"default": "View More",
				"about": "what that button reads, in the site's language",
			},
		],
		"needs_shop": True,
		"category": "E-commerce",
	},
]

# The Builder's site header leads its cart, search and account to the shop: the bridge the Builder reads
# (builder/shop_bridge.py).
shop_chrome_bridge = "commera.shop_chrome.get_bridge"

# The till prices a sale with the shop's own discounts: POS Next reads the functions this gives it
# (discounts/till.py), and a site that has not switched Commera on does not see the hook (dormant.py).
pos_next_shop_discounts = ["commera.discounts.till.get_provider"]

# What the online shop owns, so that a site that has not switched it on shows none of it (14.12.2026): the
# theme's `neoffice_trade_footprint` hook, which nothing reads on a site without the theme. Upstream has no such hook.
neoffice_trade_footprint = ["commera.neoffice_footprint.footprint"]

# Who refused the shop's messages, asked by the other apps before they write by themselves (neoffice_theme's
# « Bring back »). Upstream has no such hook.
neoffice_refuses_messages = ["commera.message_rules.refuses"]

# The reviews the shop asked for, so that another app does not ask again after the same delivery.
neoffice_review_asked = ["commera.automation.follow_ups.asked_for_a_review"]

# The shop's own messages on the ERP's page « Bring back », with their switch.
neoffice_comeback_rows = ["commera.neoffice_comeback.rows"]

# The gear of the website space (neoffice_theme's settings window) leads to the shop's
# product list settings.
neoffice_document_settings_sections = ["commera.neoffice_settings.document_settings_sections"]

# The sign-in code of our fork of Frappe, outside the shop's own pages: a shop for businesses offers no account to an unknown
# address there either, and the e-mail speaks for the shop. Both were the webshop's, and left with it.
passwordless_signup_closed = ["commera.shop.is_business_only"]
passwordless_brand = ["commera.storefront.access.get_store_name"]

# What an entry of the site's menus opens on this shop (builder.site_menu.link_types).
site_menu_link_types = ["commera.site_menu_links.kinds"]

# Where the shop shows a menu of the site, said in the site editor's list of menus.
site_menu_places = ["commera.site_menu_links.shop_places"]

# The products the newsletter studio of the theme offers, where the webshop's table has none here.
newsletter_product_rows = ["commera.newsletter_products.get_rows"]

# The brands a site shows, said by the shop that serves it: the Builder's brand carousel is drawn only
# over brands the storefront lists (builder.empty_includes._offered_brands). Webshop's rule reads the brand of a
# Website Item, a field the pages of this shop never read: it answered "none" where the storefront lists brands.
offered_brands_provider = ["commera.builder_blocks.get_site_brands"]

# What a website item's product card says of its stock, from this shop's own count: the desk's stock status
# (neoffice_theme.stock) reads it here, so that a site whose shop is this one no longer asks webshop. Webshop's
# answer stays for a site that does not run this shop.
shop_availability_provider = ["commera.webshop_catalog.stock.get_card_availability"]

# The shop's administrator may use the site editor (builder.site_editor.permissions): they already
# edit the shop's menus.
site_editor_roles = ["Commera Admin"]

# And where the editor opens inside the shop: a link /site-editor/… sends a shop administrator who
# builds no pages here (builder.site_editor.address).
site_editor_address = ["/commera/storefront/site"]

# A question about a product is a message of the site: its answer leaves in the shop's own email, and the
# bell opens it here for who runs the shop (neoffice_theme/website_messages.py).
product_question_mail = ["commera.product_questions.send_answer"]

product_question_page = ["commera.product_questions.get_question_page"]

# The same for a business account a visitor asked for: the bell and the e-mail of the theme open it among the
# requests, where who runs the shop answers (neoffice_theme/b2b_requests.py).
account_request_page = ["commera.commera_b2b.account_requests.get_request_page"]

# The ERP's returns window (neoffice_theme/logistics/customer_return.py) asks the shop for what is its own
# on a parcel of a web order: the invoice of the order, its credit note, the money its provider gives back.
neo_shop_return = ["commera.orders.desk_returns.get_shop_return"]

# What a return gives back as points, on a gift card or as another item, which the window does not announce as money.
neo_return_given_otherwise = [
	"commera.commera_loyalty.returns.tell_the_window",
	"commera.orders.exchanges.tell_the_window",
]

# The after-sales page of the account (neoffice_theme `my-requests`): what the shop takes back, and the returns under way.
neo_shop_returns = ["commera.orders.return_doors.get_returns"]
# Whether the account's menu offers that page for the shop alone, where nobody answers questions.
neo_shop_takes_returns = ["commera.orders.return_doors.is_offered"]

# What the test shop needs here, beside upstream's own seeds.
before_tests = ["commera.install_neoffice_test_shop.before_tests"]

# Ours that run before upstream's own.
RUN_FIRST = {
	"auth_hooks": [
		"commera.neo_plugin_events.refuse_plugin_user_request",  # nobody calls as the plugins' account
		# A closed shop, hidden prices or quote mode refuse a visitor on the API too.
		"commera.neo_storefront_access.guard_api_request",
	],
	"on_login": "commera.neo_plugin_events.refuse_plugin_user_login",  # nobody signs in as the plugins' account
	"page_renderer": [
		# An address with a ".." is no page: it let the file of a closed page be drawn
		"commera.neo_storefront_access.DotSegmentPage",
		# /PRODUCTS and /Products/x go to the address the shop serves, before the old shop answers them (guest_gates.py)
		"commera.neo_storefront_access.StorefrontCaseRedirect",
		# until the old shop is taken over, its products and its cart stay at their addresses (old_shop_pages.py)
		"commera.old_shop_pages.OldShopPage",
	],
	"doc_events": {
		"Pricing Rule": {"on_trash": "commera.discounts.records.refuse_used_or_drop_codes"},
		"Sales Order": {
			"before_insert": "commera.neo_order_access.set_default_payment_mode",
			"on_submit": [
				"commera.discounts.neo_usage.record_uses_on_submit",  # a desk order's uses
				"commera.commera_loyalty.orders.spend_card",  # the card is spent once
				"commera.commera_loyalty.earning.join_program",  # the promised points are credited
				"commera.commera_loyalty.points_orders.hold_points",  # until the invoice
			],
		},
		"Item": {
			# An item filed in another group takes its pages with it
			"on_change": "commera.webshop_catalog.page_groups.on_item_change",
		},
		"Item Group": {
			# What comes after reads the group's collection by its name
			"after_rename": "commera.webshop_catalog.category_groups.follow_the_rename",
		},
		"Style Attribute Variant": {
			"on_update": [
				# The publish switch of a page and its Website Items are one thing (website_items.py)
				"commera.webshop_catalog.website_items.on_page_update",
				# A page that changes its address keeps answering at the old one
				"commera.old_addresses.record_route_change",
				"commera.indexnow.on_page_update",
			],
		},
		"Sales Invoice": {
			"on_submit": [
				"commera.discounts.neo_usage.record_uses_on_invoice",  # a sale billed at the desk or at the till
				"commera.discounts.neo_usage.release_uses_on_full_return",  # a till sale returned in full
			],
		},
	},
}

# The payment fee is a part of the total: counted again right after `apply_code_discounts`
FEE_AFTER_THE_CODES = {
	"commera.checkout.paid_checkout.restore_accepted_addresses": "commera.discounts.neo_pricing.count_the_fee_again",
}

# Ours that run between two of upstream's: just before the one that is the key.
RUN_BEFORE = {
	"before_request": {
		"commera.localization.routing.localize_request": [
			# Which shop, and in which language: asked of the theme before any gate below needs it
			"commera.shop.read_the_address",
			# The webshop's feed renderer answers its own addresses before ours: a recorded one is answered by the feed first
			"commera.old_addresses.serve_the_old_feeds",
			# The website's own search lists the categories of a shop closed to visitors (storefront_access.py)
			"commera.neo_storefront_access.install_site_search_guard",
			# An account a shop for businesses would not sign in reads it as a visitor, whatever session it kept
			"commera.shop.close_refused_session",
		],
	},
	"page_renderer": {
		"commera.discovery.markdown_pages.renderer.MarkdownPageRenderer": [
			# The terms of sale answer before the old shop's route rule (terms-and-conditions -> cgv)
			"commera.commera_b2b.terms.SalesTermsPage",
			"commera.commera_b2b.terms.MissingSalesTermsPage",
			# /partner/v1, the partner API's door: it answers only once the merchant has ticked "Partner API"
			"commera.commera_b2b.partner_api.renderer.PartnerApiRenderer",
			# A reseller's catalogue at its link, their feeds, and a product's sheet as a PDF (reseller_catalogues/doors.py)
			"commera.commera_b2b.reseller_catalogues.doors.CatalogueDoors",
			# The cart of a shop that takes quote requests, or that hides its prices, says so (guest_gates.py)
			"commera.neo_storefront_access.ClosedBuyingPage",
			# An address the shop used to serve answers 301, before any page tries to render it
			"commera.old_addresses.OldAddressRenderer",
			# The address of a category switched off leads to the category above, not to the whole catalogue
			"commera.webshop_catalog.closed_categories.ClosedCategoryRedirect",
			# The key of IndexNow, by which an engine checks that our messages are ours (indexnow.py)
			"commera.indexnow.KeyRenderer",
			# A portal page the shop's account replaced sends a customer to the shop's page (account_menu.py)
			"commera.account_menu.OldAccountPageRenderer",
		],
	},
	"setup_wizard_complete": {
		# ERPNext's own presets are filled in as colour and size (option_kinds.py).
		"commera.cloud.link.queue_initial_link": "commera.option_kinds.designate_default_attributes",
	},
	"doc_events": {
		"Sales Order": {
			"on_submit": {"commera.storefront.cache.bump_stock": "commera.indexnow.on_sales_order"},
			"on_cancel": {"commera.storefront.cache.bump_stock": "commera.indexnow.on_sales_order"},
			"validate": FEE_AFTER_THE_CODES,
		},
		"Quotation": {"validate": FEE_AFTER_THE_CODES},
		"Stock Ledger Entry": {
			"after_insert": {"commera.storefront.cache.bump_stock": "commera.indexnow.on_stock_ledger_entry"},
		},
		"Style Attribute Variant": {
			"on_trash": {
				"commera.localization.content.delete_translations": "commera.indexnow.on_page_trash",
			},
		},
		"Sales Invoice": {
			"before_validate": {
				"commera.taxes.business.preserve_invoice_pickup_gst": [
					# The invoice of an account order takes its payment terms (commera_b2b)
					"commera.commera_b2b.offline.take_order_terms",
					"commera.commera_loyalty.points_orders.redeem_on_invoice",  # ERPNext books the points
					"commera.commera_loyalty.orders.take_card_advance",  # then the gift card's journal
				],
			},
			"validate": FEE_AFTER_THE_CODES,
		},
	},
	"update_website_context": {
		# Several shops: a shop's robots.txt names its own sitemap
		"commera.platform.roles.redirect_commera_users_from_desk": "commera.shop.rewrite_robots",
	},
}

# What upstream declares and does not run here; `None` is the whole hook.
WITHOUT = {
	# Upstream switches Webshop off on the site when Commera is installed. Every instance of the fleet carries the same
	# apps, and a client keeps Webshop until its own move to Commera is decided: installing Commera must never remove it.
	# The function stays (its tests and the migration command use it). To remove when every shop runs Commera.
	"before_install": None,
	"builder_agent_tools": None,  # see builder_agent_workspace
	# An account, its roles and its place in the client's offer are given in Neoffice's own users (api/admin/users.py).
	"user_invitation": None,
	"website_route_rules": [{"from_route": "/commera/join", "to_route": "/commera-join"}],
	"builder_agent_context": ["commera.builder_themes.agent_context.get_agent_context"],
	"jinja": {"methods": ["commera.storefront.frame.get_shop_details"]},  # see shop_name.py
	"doctype_js": {
		# The footer editor of this form (footer_manager.js) is gone: the site editor holds the footer.
		"Commera Settings": ["public/js/extends/footer_manager.js"],
		# A tab of the shop and a button for the options: the Item is the ERP's (webshop_catalog/item_fields.py).
		"Item": ["public/js/extends/item.js", "public/js/extends/ecommerce_tab.js"],
	},
	"commera_hooks": {
		# Not offered (Jérémy, 2026-12-21), their code stays. Before one comes back: Razorpay and Tabby word a silence as a
		# refusal, see lost_refunds.was_refused.
		"payment_connectors": [
			"Razorpay Gateway Settings",
			"Telr Gateway Settings",
			"Tabby Gateway Settings",
			"Mpesa Gateway Settings",
		],
	},
	"doc_events": {
		"Commera Discount": None,  # a shop discount is a Pricing Rule (discounts/records.py)
		# Upstream's gift card is off and has no table here, ours is commera_loyalty (gift_cards/settings.py).
		"Quotation": {
			"before_validate": ["commera.gift_cards.checkout.sync_gift_card_flags"],
			"validate": [
				"commera.gift_cards.recipient.validate_doc_gift_card_recipients",
				"commera.gift_cards.redemption.allocate_gift_cards_on_quotation",
			],
		},
		"Sales Order": {
			"after_insert": ["commera.discounts.usage.record_discount_uses"],
			"before_validate": ["commera.gift_cards.checkout.sync_gift_card_flags"],
			"validate": ["commera.gift_cards.recipient.validate_doc_gift_card_recipients"],
		},
		"Item Price": {"validate": ["commera.gift_cards.products.validate_gift_card_item_price"]},
		"Account": {"on_update": ["commera.gift_cards.accounting.cover_tax_account"]},
		"Sales Invoice": {
			"before_validate": ["commera.gift_cards.checkout.sync_gift_card_flags"],
			"validate": ["commera.gift_cards.gl.ensure_sales_invoice_gift_card_discount_accounts"],
			"on_submit": ["commera.gift_cards.gl.reconcile_discounted_gift_card_invoice_gl"],
			"on_cancel": ["commera.gift_cards.gl.cancel_discounted_gift_card_invoice_gl"],
		},
	},
	# The rest of upstream's gift card: its jobs, the order that issues cards, its way of paying and its automation action.
	"scheduler_events": {
		"cron": {
			"*/5 * * * *": ["commera.gift_cards.redemption.expire_overdue_holds"],
			"*/15 * * * *": ["commera.gift_cards.ledger.activate_scheduled_gift_cards"],
		},
		"daily": ["commera.gift_cards.ledger.expire_overdue_gift_cards"],
	},
	"commera_order_confirmed": ["commera.gift_cards.fulfillment.on_order_confirmed"],
	"extend_doctype_class": {
		"Mode of Payment": ["commera.gift_cards.mode_of_payment.GiftCardModeOfPayment"],
	},
	"automation_actions": ["commera.automation.actions.IssueGiftCard"],
}
if "app_include_icons" in globals():
	WITHOUT["app_include_icons"] = None  # Frappe 15 reads the path above

# The doctypes that have another name here: upstream's collides with another app's on a site (b3e6b363).
OTHER_NAMES = {"Content Translation": "Commera Content Translation"}

# The shop's texts to translate: also the two under a product's buy buttons (webshop_catalog/trust.py)
SHOP_TEXTS = ("custom_delivery_delay", "custom_promise_note")


def apply(hooks: dict) -> list[str]:
	"""Set the hooks of this module in `hooks`, the variables of hooks.py. Returns what no longer finds its place."""
	lost = []
	for old, new in OTHER_NAMES.items():
		hooks["doc_events"][new] = hooks["doc_events"].pop(old)
		hooks["ignore_links_on_delete"] = [
			new if name == old else name for name in hooks["ignore_links_on_delete"]
		]
	for resource in hooks["commera_hooks"]["translatable_resources"]:
		if resource.get("type") == "shop":
			resource["fields"] = [*resource["fields"], *SHOP_TEXTS]
	_take_out(hooks, WITHOUT, "", lost)
	_put_between(hooks, RUN_BEFORE, "", lost)
	_add(hooks, _own_hooks(), last=True)
	_add(hooks, RUN_FIRST, last=False)
	return lost


def _own_hooks() -> dict:
	"""The hooks this module declares: its variables in small letters."""
	return {
		name: value
		for name, value in globals().items()
		if name.islower() and not name.startswith("_") and not isinstance(value, ModuleType | FunctionType)
	}


def _as_list(value) -> list:
	return list(value) if isinstance(value, list | tuple) else [value]


def _add(there: dict, ours: dict, last: bool):
	for name, value in ours.items():
		if name not in there:
			there[name] = value
		elif isinstance(value, dict):
			there[name] = dict(there[name])
			_add(there[name], value, last)
		else:
			upstream, own = _as_list(there[name]), _as_list(value)
			there[name] = upstream + own if last else own + upstream


def _put_between(there: dict, ours: dict, path: str, lost: list):
	for name, value in ours.items():
		where = f"{path}{name}"
		if isinstance(there.get(name), dict):
			there[name] = dict(there[name])
			_put_between(there[name], value, f"{where}.", lost)
			continue
		handlers = _as_list(there.get(name, []))
		for neighbour, own in value.items():
			if neighbour in handlers:
				at = handlers.index(neighbour)
			else:  # upstream moved it: ours still run, after the others
				lost.append(f"{where}.{neighbour}")
				at = len(handlers)
			handlers[at:at] = _as_list(own)
		there[name] = handlers


def _take_out(there: dict, upstream: dict, path: str, lost: list):
	for name, value in upstream.items():
		where = f"{path}{name}"
		if name not in there:
			lost.append(where)
		elif value is None:
			del there[name]
		elif isinstance(value, dict):
			there[name] = dict(there[name])
			_take_out(there[name], value, f"{where}.", lost)
		else:
			lost += [f"{where}.{handler}" for handler in value if handler not in there[name]]
			there[name] = [handler for handler in _as_list(there[name]) if handler not in value]
			if not there[name]:
				del there[name]
