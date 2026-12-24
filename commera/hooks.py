import frappe  # //// Neoffice — the asset prefix below reads the Frappe version (Frappe 15 serves assets without /assets/)

from commera.automation.events import AUTOMATION_EVENTS
from commera.sdk.events import build_commera_events_hook

app_name = "commera"
app_title = "Commera"
app_publisher = "hussain@buildwithhussain.com"
app_description = "Ecommerce extension for ERPNext"
app_email = "rahul@buildwithhussain.com"
app_license = "agpl-3.0"

# frappe/payments deliberately absent: Commera ships its own Payment Gateway Profile on bwh_payments_core.
required_apps = ["frappe/erpnext", "frappe/builder"]


# Only language-independent rules: commera.localization.routing redirects /<default>/* and /account.
# //// Neoffice — the old shop's sitemap index, while that app is installed, lists Commera's pages too.
sitemap_index_entries = ["commera.site_sitemap.index_entries"]

website_redirects = [
	{"source": "/en-US/(.*)", "target": r"/en/\1"},
	{"source": "/en-GB/(.*)", "target": r"/en/\1"},
]

# //// Neoffice — neoffice_theme's Catégories screen draws the shop's category tree: Store Collections only holds
# //// categories, and a change (a new order writes the weight without events) is drawn on the shop's pages at once.
shop_category_holders = ["Store Collections"]
# //// Neoffice — and links to the page of a category that has no `route` (the webshop alone wrote one).
shop_category_addresses = ["commera.webshop_catalog.category_pages.get_category_addresses"]
shop_categories_changed = ["commera.storefront_cache.bump_catalog_and_shop"]

# localize_request strips the language prefix and redirects before any path resolver runs. No
# website_path_resolver here: Frappe keeps only the last app's, so ours would replace Builder's.
before_request = [
	"commera.item_price_guard.install_guard",
	# //// Neoffice — the webshop's feed renderer answers its own addresses before ours: a recorded one is answered by the feed first
	"commera.old_addresses.serve_the_old_feeds",
	# //// Neoffice — the website's own search lists the categories of a shop closed to visitors (storefront_access.py)
	"commera.storefront_access.install_site_search_guard",
	# //// Neoffice — an account a shop for businesses would not sign in reads it as a visitor, whatever session it kept
	"commera.shop.close_refused_session",
	"commera.localization.routing.localize_request",
	# //// Neoffice — a link with ?sp= or ?coupon= keeps its code for the cart and the checkout (referral_links.py)
	"commera.referral_links.remember_link_codes",
]
# //// Neoffice — one list: upstream assigns after_request twice, and the second assignment drops the first.
after_request = [
	"commera.search.engine_cache.close_search_engine",
	"commera.markdown_pages.negotiation.add_alternate_link",
	# //// Neoffice — the answer that makes a partner API key is kept by no cache (partner_api/key_response.py).
	"commera.commera_b2b.partner_api.key_response.keep_a_key_out_of_caches",
	# //// Neoffice — the old shop's /llms.txt names categories and brands at addresses Commera now redirects: this
	# //// follows them to where they lead (listed_addresses.py). Delete with the old shop.
	"commera.listed_addresses.follow_the_card",
]
before_job = ["commera.item_price_guard.install_guard"]
# Frappe runs auth_hooks after its API key and OAuth checks, so a storefront API call knows its user.
# //// Neoffice — the guard comes first: a closed shop, hidden prices or quote mode refuse a visitor on the API too.
auth_hooks = [
	"commera.plugin_events.refuse_plugin_user_request",  # //// Neoffice — nobody calls as the plugins' account
	"commera.storefront_access.guard_api_request",
	"commera.localization.routing.localize_api_request",
]

website_route_rules = [
	# SPA client-side routing: every /commera deep link resolves to the same shell so a reload does not 404.
	{"from_route": "/commera/<path:app_path>", "to_route": "/commera"},
	# -> Products
	{"from_route": "/products", "to_route": "/products/list.html"},
	{"from_route": "/products/<path:route>", "to_route": "/products/details.html"},
	# -> Cart / Checkout
	{"from_route": "/cart", "to_route": "/cart/cart.html"},
	{"from_route": "/cart/checkout", "to_route": "/cart/checkout.html"},
	{"from_route": "/cart/recover", "to_route": "/cart/recover"},
	{
		"from_route": "/cart/quote",
		"to_route": "/cart/quote",
	},  # //// Neoffice — asks for a quote, no cart link
	{"from_route": "/cart/<path:codes>", "to_route": "/cart/permalink.html"},
	# -> Account
	{"from_route": "/account/dashboard", "to_route": "/account/dashboard.html"},
	{"from_route": "/account/profile", "to_route": "/account/profile.html"},
	{"from_route": "/account/orders", "to_route": "/account/orders/index.html"},
	{"from_route": "/account/orders/confirmation", "to_route": "/account/orders/confirmation.html"},
	{"from_route": "/account/orders/detail", "to_route": "/account/orders/detail.html"},
	{"from_route": "/account/wishlist", "to_route": "/account/wishlist.html"},
	{"from_route": "/account/address", "to_route": "/account/address.html"},
	# ------------
	# Crawl infrastructure (language-agnostic)
	# ------------
	{"from_route": "/sitemap-<seg_type>-<page>.xml", "to_route": "sitemap_segment.xml"},
	{"from_route": "/og-image/<path:route>", "to_route": "/og_image_render"},
]

# //// Neoffice — pages a buyer is sent to after a payment or by an e-mail stay open in maintenance (is_service_route);
# //// the old shop declared its own in webshop's hooks (neoffice-maintenance#2171).
website_maintenance_open_routes = [
	"account/orders/confirmation",
	"account/orders/detail",
	"account/orders/gift-card",  # //// Neoffice — the card to print, from its e-mail
	"account/quotes/detail",  # //// Neoffice — a quote opened by the link of its e-mail
	"track-order",
	"twint-pay",
	"account/invoices/pay",  # //// Neoffice — a buyer comes back there from the provider (invoice_payments.py)
]

# //// Neoffice — the shop's terms of sale as the site editor and the footer name them (builder's `site_sales_terms`):
# //// the text the merchant keeps in Commera Settings and the page that shows it (www/terms-and-conditions).
site_sales_terms = ["commera.commera_b2b.terms.get_site_sales_terms"]

# //// Neoffice — ERPNext opens a customer's draft on its portal and its print: a quote not sent yet tells its prices to nobody
has_website_permission = {"Quotation": "commera.b2b.quote_access.is_open_on_the_portal"}

on_session_creation = "commera.commera_ecommerce.doctype.commera_cart.commera_cart.keep_guest_cart"
on_login = [
	"commera.plugin_events.refuse_plugin_user_login",  # //// Neoffice — nobody signs in as the plugins' account
	"commera.roles.save_commera_default_app",
]

# Runs before every core renderer (frappe/website/path_resolver.py); the private-store gate must stay first.
page_renderer = [
	# //// Neoffice — an address with a ".." is no page: it let the file of a closed page be drawn (storefront_access.py)
	"commera.storefront_access.DotSegmentPage",
	# //// Neoffice — /PRODUCTS and /Products/x go to the address the shop serves, before the old shop answers them (guest_gates.py)
	"commera.storefront_access.StorefrontCaseRedirect",
	# //// Neoffice — until the old shop is taken over, its products and its cart stay at their addresses (old_shop_pages.py)
	"commera.old_shop_pages.OldShopPage",
	"commera.storefront_access.PrivateStorefrontPage",
	# //// Neoffice — the terms of sale answer before the old shop's route rule (terms-and-conditions -> cgv)
	"commera.commera_b2b.terms.SalesTermsPage",
	"commera.commera_b2b.terms.MissingSalesTermsPage",
	# //// Neoffice — /partner/v1, the partner API's door: it answers only once the merchant has ticked "Partner API" (commera_b2b/partner_api)
	"commera.commera_b2b.partner_api.renderer.PartnerApiRenderer",
	# //// Neoffice — a reseller's catalogue at its link, their feeds, and a product's sheet as a PDF (reseller_catalogues/doors.py)
	"commera.commera_b2b.reseller_catalogues.doors.CatalogueDoors",
	# //// Neoffice — the cart of a shop that takes quote requests, or that hides its prices, says so (guest_gates.py)
	"commera.storefront_access.ClosedBuyingPage",
	# //// Neoffice — an address the shop used to serve answers 301, before any page tries to render it
	"commera.old_addresses.OldAddressRenderer",
	# //// Neoffice — the address of a category switched off leads to the category above, not to the whole catalogue
	"commera.webshop_catalog.closed_categories.ClosedCategoryRedirect",
	# //// Neoffice — the key of IndexNow, by which an engine checks that our messages are ours (indexnow.py)
	"commera.indexnow.KeyRenderer",
	# //// Neoffice — a portal page the shop's account replaced sends a customer to the shop's page (account_menu.py)
	"commera.account_menu.OldAccountPageRenderer",
	"commera.markdown_pages.renderer.MarkdownPageRenderer",
	"commera.builder_themes.renderer.BuilderThemePageRenderer",
	"commera.shop_themes.theme_resolver.ThemePageRenderer",
	# //// Neoffice — the Payrexx return of a payment opened here goes to the order confirmation (commera_swiss_payments)
	"commera.commera_swiss_payments.return_page.ReturnPageRenderer",
]

# Frappe Builder hooks (read only when Builder is installed): data and agent workspace for theme pages.
builder_page_data = ["commera.builder_themes.page_data.get_page_data"]
# //// Neoffice — bwhtech/commera#837 (open upstream): Bob's tools and guide through a workspace, as Builder asks since it
# //// deprecated builder_agent_tools and builder_agent_context. To remove when upstream merges a workspace of its own.
builder_agent_workspace = "commera.builder_themes.agent_workspace.CommeraWorkspace"
# Fallback for Builder v1.40.x before builder_agent_workspace; drop once pyproject raises the builder floor.
builder_agent_context = ["commera.builder_themes.agent_context.get_legacy_agent_context"]
# The theme bar in the Builder editor. `bench build` builds it into public/builder_plugins/builder_plugin.
builder_plugins = ["builder_plugin"]

# frappe.clear_cache() flushes redis but not frappe.local, where the theme engine memoises - hence these.
clear_cache = [
	"commera.shop_themes.doctype.shop_theme.shop_theme.clear_theme_cache",
	"commera.shop_themes.doctype.shop_theme_settings.shop_theme_settings.clear_settings_cache",
	"commera.plugins.registry.clear_registry_cache",
	"commera.storefront_plugins.clear_storefront_plugin_cache",
	"commera.base_prices.clear_base_prices_cache",
	"commera.storefront_cache.clear_all_storefront_caches",
	"commera.search.sqlite_product_search.clear_sqlite_meta_cache",
]

# Without this, records of a custom doctype never import on migrate (frappe/model/sync.py).
importable_doctypes = ["Shop Theme"]

doctype_js = {
	"Item": ["public/js/extends/item.js", "public/js/extends/ecommerce_tab.js"],
	"Sales Order": "public/js/extends/sales_order.js",
	"Delivery Note": "public/js/extends/delivery_note.js",
	# //// Neoffice — "Payment received" on a transfer order's request (commera_b2b)
	"Payment Request": "public/js/extends/payment_request.js",
	"Shipment": "public/js/extends/shipment.js",
	"Style Attribute Variant": "public/js/extends/seo_listing.js",
	"Commera Collection": "public/js/extends/seo_listing.js",
	# //// Neoffice — the footer editor of this form (footer_manager.js) is gone: the site editor holds the footer.
	"Commera Settings": ["public/js/extends/seo_listing.js"],
}
# //// Neoffice — the item's one button towards the shop (webshop_catalog/put_online.py)
doctype_js["Item"].append("public/js/extends/item_online.js")

# //// Neoffice — upstream switches Webshop off on the site when Commera is installed (before_install =
# //// "commera.webshop_migration.switch_off_webshop"). Every instance of the fleet carries the same apps, and a
# //// client keeps Webshop until its own move to Commera is decided: installing Commera must never remove it.
# //// The function stays (its tests and the migration command use it). To remove when every shop runs Commera.
after_install = ["commera.migrate.after_install", "commera.cloud.link.queue_initial_link"]
extend_bootinfo = "commera.cloud.link.queue_link_on_boot"

after_migrate = "commera.migrate.after_migrate"
before_uninstall = [
	"commera.customizations.delete_customizations",
	"commera.roles.remove_commera_permissions",
]
after_app_install = [
	"commera.storefront_plugins.sync_storefront_apps",
	"commera.shipping.providers.validate_providers",
	"commera.commera_payment_gateways.connectors.validate_connectors",
]
before_app_install = "commera.commera_payment_gateways.connectors.refuse_bwh_payments"
before_app_uninstall = "commera.shipping.providers.disable_app_profiles"

# //// Neoffice — the texts the theme's translation cannot read from a column: the sections of the shop's theme
neoffice_translation_sources = {"Shop Theme": "commera.localization.theme_units"}

commera_hooks = {
	# //// Neoffice — a code of the old shop is still a coupon at the till: its uses are counted once.
	"validate_discount_code": ["commera.webshop_catalog.coupons.refuse_used_up_code"],
	"shipping_providers": [
		"Offline Shipping Settings",
		"Shiprocket Shipping Settings",
		"AfterShip Shipping Settings",
		"Swiss Post Shipping Settings",  # //// Neoffice — parcel labels and stamps (shipping/swiss_post.py)
	],
	# Record fields merchants translate into Content Translation. Other apps add their own here.
	"translatable_resources": [
		{
			"type": "product",
			"doctype": "Style Attribute Variant",
			"fields": ["display_name", "description", "meta_title", "meta_description"],
			"label": "Products",
		},
		{
			"type": "collection",
			"doctype": "Commera Collection",
			"fields": ["title", "meta_title", "meta_description"],
			"label": "Collections",
		},
		{
			"type": "page",
			"doctype": "Shop Web Page",
			"fields": ["title", "content", "meta_title", "meta_description"],
			"label": "Info Pages",
		},
		{
			"type": "footer_section",
			"doctype": "Footer Section Config",
			"fields": ["section_title"],
			"label": "Footer sections",
		},
		# Keyed by the row name, so a translation follows its link through edits and reorders.
		{"type": "footer_link", "doctype": "Footer Link", "fields": ["link_label"], "label": "Footer links"},
		{"type": "menu", "doctype": "Commera Menu", "fields": ["title"], "label": "Menus"},
		# A Single: its translations name the doctype as the record.
		{
			"type": "shop",
			"doctype": "Commera Settings",
			# //// Neoffice — and the two texts under a product's buy buttons (webshop_catalog/trust.py)
			"fields": [
				"store_name",
				"default_meta_description",
				"custom_delivery_delay",
				"custom_promise_note",
			],
			"label": "Shop",
		},
		# The un-themed homepage. An image or link translation swaps the file or target per language.
		# Hero banners are not translated: each language can have its own rows, tagged with it.
		{
			"type": "landing_page",
			"doctype": "Landing Page Settings",
			"fields": [
				*(f"gif_{number}" for number in range(1, 5)),
				*(f"gif_url_{number}" for number in range(1, 5)),
				"banner_1",
				"banner_url_1",
			],
			"label": "Landing page",
		},
		{
			"type": "theme_section",
			"adapter": "commera.shop_themes.section_translations.ThemeSectionResource",
			"label": "Theme",
		},
	],
	"payment_connectors": [
		# //// Neoffice — Razorpay, Telr, Tabby and M-Pesa: not offered (Jérémy, 2026-12-21), their code stays. Before a
		# //// line comes back: Razorpay and Tabby word a silence as a refusal, see lost_refunds.was_refused.
		# "Razorpay Gateway Settings",
		"Stripe Gateway Settings",
		# //// Neoffice — PayPal on its own line (paypal/gateway.py): its fee, its shops and its groups.
		"PayPal Gateway Settings",
		# "Telr Gateway Settings",
		# "Tabby Gateway Settings",
		# "Mpesa Gateway Settings",
		# //// Neoffice — the Swiss gateways of the payments app (commera_swiss_payments)
		"Payrexx Gateway Settings",
		"Wallee Gateway Settings",
		"Twint Gateway Settings",
		# //// Neoffice — paying without a gateway (commera_b2b)
		"Transfer Before Shipping Payment Settings",
		"On Account Payment Settings",
		"Pay at Pickup Payment Settings",
	],
	# //// Neoffice — a method limited to a customer group is offered to it only (commera_b2b)
	"payment_methods": ["commera.commera_b2b.audience.filter_methods_by_audience"],
}
setup_wizard_complete = [
	"commera.swatches.drop_unused_colour_attribute",
	# //// Neoffice — ERPNext's own presets are filled in as colour and size (option_kinds.py).
	"commera.option_kinds.designate_default_attributes",
	"commera.cloud.link.queue_initial_link",
	"commera.plugin_events.add_plugin_user",
]

# Commera Webhooks: the handler counts only while an enabled webhook subscribes to the event.
commera_events = build_commera_events_hook()

# Frappe automation_engine hooks (Automation Flow actions, events, and relationships).
automation_actions = [
	"commera.automation.actions.SendAbandonedCheckoutEmail",
	"commera.automation.actions.SendStoreEmail",
	"commera.automation.actions.SendStoreEmailTemplate",
	"commera.automation.actions.SendQuoteReminder",
	"commera.automation.actions.GenerateDiscountCode",
	"commera.automation.actions.SetCustomerGroup",
	# //// Neoffice — the emails after an order (automation/follow_ups.py)
	"commera.automation.follow_up_steps.ChooseOrders",
	"commera.automation.follow_up_steps.SendFollowUpEmail",
]
automation_relationships = ["commera.automation.relationships.CommeraRelationshipProvider"]

# //// Neoffice — Frappe 15 has no automation engine: Quest Automations offers Commera's steps to its flows.
quest_automation_extensions = ["commera.automation.quest_nodes"]
automation_events = [AUTOMATION_EVENTS]


# //// Neoffice — the webshop writes a used unit's `sold` without saving: it says so here.
webshop_sold_changed = ["commera.webshop_catalog.follow.on_sold_change"]
# //// Neoffice — the webshop refuses to merge two items that each have a Website Item: here the two become one.
merge_website_items = ["commera.merged_products.merge_website_items"]

doc_events = {
	# //// Neoffice — a method's surcharge needs a percentage that makes sense and an account (method_rules).
	(
		"Stripe Gateway Settings",
		"PayPal Gateway Settings",
		"Payrexx Gateway Settings",
		"Wallee Gateway Settings",
		"Twint Gateway Settings",
		"Transfer Before Shipping Payment Settings",
		"On Account Payment Settings",
		"Pay at Pickup Payment Settings",  # //// Neoffice
	): {"validate": "commera.commera_b2b.method_rules.validate_method_rules"},
	"*": {
		# Move translations only when the rename runs, after Frappe validates the target.
		"after_rename": "commera.localization.content.rename_translations",
	},
	"Website Settings": {
		"validate": "commera.localization.redirect_rules.canonicalize_redirect_targets",
		"on_update": "commera.storefront_cache.bump_shop",
	},
	"Company": {
		"on_update": "commera.storefront_cache.bump_shop",
	},
	# //// Neoffice — its page is the shop's last contact (shop_contact.py): switched off, no kept page links it any more.
	"Contact Us Settings": {
		"on_update": "commera.storefront_cache.bump_shop",
	},
	"System Settings": {
		"on_update": "commera.storefront_cache.bump_shop",
	},
	"User": {
		"before_insert": "commera.utils.prevent_welcome_email",
		"on_trash": "commera.analytics.carts.forget_user",  # //// Neoffice — see ignore_links_on_delete
	},
	# //// Neoffice — the Website Item is the source of the catalogue: its product follows it.
	# //// Neoffice — `published` ticked there puts the pages of its product online (follow.py).
	"Website Item": {
		# //// Neoffice — several shops: a new item is sold where the pages of its product are (shop_listing.py)
		"before_insert": "commera.webshop_catalog.shop_listing.follow_the_pages",
		"validate": "commera.webshop_catalog.website_items.keep_store_address",
		"on_update": "commera.webshop_catalog.follow.on_website_item_change",
		"on_trash": "commera.webshop_catalog.follow.on_website_item_change",
	},
	"Address": {
		"validate": "commera.core.validate_address_links",
	},
	"Item Group": {
		# //// Neoffice — a category made from the dashboard is on the shop (webshop_catalog/category_pages.py).
		"before_insert": "commera.webshop_catalog.category_pages.show_new_category",
		"before_validate": "commera.utils.set_item_group_displayname",
		"on_update": [
			"commera.product_collections.on_item_group_update",
			"commera.plugin_events.on_item_group_change",
			"commera.discounts.preview.clear_item_tax_cache",
			"commera.storefront_cache.bump_catalog_and_shop",
			# //// Neoffice — the pages drawn with a site menu that shows the categories are drawn again
			"commera.site_menu_links.forget_the_pages",
		],
		"on_trash": [
			"commera.plugin_events.on_item_group_change",
			"commera.discounts.preview.clear_item_tax_cache",
			"commera.storefront_cache.bump_catalog_and_shop",
			# //// Neoffice — the pages drawn with a site menu that shows the categories are drawn again
			"commera.site_menu_links.forget_the_pages",
		],
		# //// Neoffice — the page of a category deleted in the ERP goes with it, its old addresses lead above.
		"after_delete": "commera.webshop_catalog.category_pages.follow_deleted_group",
		"after_rename": [
			"commera.search.source_sync.on_collection_rename",
			"commera.discounts.preview.clear_item_tax_cache",
			"commera.storefront_cache.bump_catalog_and_shop",
			# //// Neoffice — the pages drawn with a site menu that shows the categories are drawn again
			"commera.site_menu_links.forget_the_pages",
		],
	},
	# //// Neoffice — a menu links the terms of sale only while a page answers there: its pages are drawn again with it.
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
	"Shop Web Page": {
		"on_update": [
			"commera.plugin_events.on_shop_web_page_change",
			"commera.storefront_cache.bump_shop",
		],
		"on_trash": [
			"commera.plugin_events.on_shop_web_page_change",
			"commera.localization.content.delete_translations",
			"commera.storefront_cache.bump_shop",
		],
	},
	"Footer Section Config": {
		"on_update": [
			"commera.plugin_events.on_menu_change",
			"commera.localization.content.delete_removed_row_translations",
			"commera.storefront_cache.bump_shop",
		],
		"on_trash": [
			"commera.localization.content.delete_translations",
			"commera.storefront_cache.bump_shop",
		],
	},
	"Commera Settings": {
		"on_update": [
			"commera.plugin_events.on_menu_change",
			"commera.store_config.clear_selling_currencies_cache",
			"commera.storefront_cache.bump_prices_and_shop",
		],
		# //// Neoffice — the return period the product page promises is the one a request is held to.
		"validate": [
			"commera.webshop_catalog.trust.keep_return_period",
			"commera.orders.return_requests.keep_reasons_with_the_delay",  # //// Neoffice — after the delay above
		],
	},
	# //// Neoffice — « online purchase » switched off stops Commera too (guest_gates.py).
	"Webshop Settings": {"on_update": "commera.guest_gates.remember_purchase_switch"},
	"Price List": {
		"validate": "commera.doc_events.price_list.validate",
		"on_update": [
			"commera.store_config.clear_selling_currencies_cache",
			"commera.storefront_cache.bump_prices_and_shop",
		],
		"on_trash": [
			"commera.store_config.clear_selling_currencies_cache",
			"commera.storefront_cache.bump_prices_and_shop",
		],
		"after_rename": [
			"commera.search.price_sync.on_price_list_rename",
			"commera.storefront_cache.bump_prices",
		],
	},
	"Tax Rule": {
		"on_update": "commera.cart_taxes.clear_tax_rules_cache",
		"on_trash": "commera.cart_taxes.clear_tax_rules_cache",
	},
	"Coupon Code": {"validate": "commera.discounts.codes.keep_shop_coupon"},  # //// Neoffice
	# //// Neoffice — a shop discount is a Pricing Rule (discounts/records.py): it stays out of the ERP's engine,
	# //// and it is kept once orders used it.
	"Pricing Rule": {
		"validate": "commera.discounts.records.keep_out_of_the_erp_engine",
		"on_update": [
			"commera.discounts.preview.clear_pricing_rules_cache",
			"commera.storefront_cache.bump_prices",
			# //// Neoffice — an automatic discount is a Pricing Rule: its changes clear the cache.
			"commera.discounts.selection.clear_automatic_discounts_cache",
			"commera.storefront_cache.bump_discounts",
			"commera.discounts.records.mirror_codes",  # //// Neoffice — its codes follow its dates
		],
		"on_trash": [
			# //// Neoffice — an automatic discount is a Pricing Rule: its changes clear the cache.
			"commera.discounts.records.refuse_used_or_drop_codes",
			"commera.discounts.preview.clear_pricing_rules_cache",
			"commera.storefront_cache.bump_prices",
			# //// Neoffice — an automatic discount is a Pricing Rule: its changes clear the cache.
			"commera.discounts.selection.clear_automatic_discounts_cache",
			"commera.storefront_cache.bump_discounts",
		],
	},
	"Item Tax Template": {
		"on_update": "commera.discounts.preview.clear_item_tax_cache",
		"on_trash": "commera.discounts.preview.clear_item_tax_cache",
	},
	"Customer": {
		"on_update": "commera.core.clear_user_party_cache",
		# //// Neoffice — what a reseller made goes with them, and two records merged keep one brand (reseller_catalogues/access.py)
		"before_rename": "commera.commera_b2b.reseller_catalogues.access.keep_one_of_each",
		"on_trash": [
			"commera.core.clear_user_party_cache",
			"commera.commera_b2b.reseller_catalogues.access.forget_customer",
		],
	},
	"Contact": {
		"on_update": "commera.core.clear_user_party_cache",
		"on_trash": "commera.core.clear_user_party_cache",
	},
	"Sales Taxes and Charges Template": {
		"validate": "commera.localization.market_setup.validate_tax_template",
		"on_update": "commera.storefront_cache.bump_prices_and_shop",
		"on_trash": "commera.storefront_cache.bump_prices_and_shop",
	},
	"Shipping Rule": {
		"validate": ["commera.localization.market_setup.validate_shipping_rule"],
		# //// Neoffice — a selling rule is a delivery option of the shop (shipping/rule_services.py).
		"on_update": [
			"commera.storefront_cache.bump_shop",
			"commera.shipping.rule_services.sync_rule_service",
		],
		"on_trash": [
			"commera.storefront_cache.bump_shop",
			"commera.shipping.rule_services.release_rule_service",
		],
		"after_rename": "commera.shipping.rule_services.follow_renamed_rule",  # //// Neoffice
	},
	"Gateway Payment Request": {
		"on_update": "commera.doc_events.payment_request.on_payment_request_update",
	},
	# //// Neoffice — a refund the provider confirms or gives up later is told to the shop (commera/refunds.py)
	"Gateway Refund": {
		"on_update": "commera.refunds.on_gateway_refund_update",
	},
	# //// Neoffice — a payment the payments app confirms places the order here (commera_swiss_payments)
	"Payment Intent": {
		"on_update": "commera.commera_swiss_payments.bridge.on_payment_intent_update",
	},
	# //// Neoffice — the shops a payment method, a delivery option, a product listing or a cart names are kept as text:
	# a renamed shop is followed, and a shop a method or an option names cannot be deleted (commera/shop_names.py).
	"Website Profile": {
		"validate": "commera.api.admin.shops.forget_the_check",
		"on_update": "commera.storefront_cache.bump_catalog_and_shop",
		"after_rename": "commera.shop_names.follow_the_rename",
		"on_trash": "commera.shop_names.refuse_while_cited",
	},
	"Quotation": {
		"before_validate": "commera.discounts.pricing.remove_code_discounts",
		"validate": [
			"commera.discounts.pricing.apply_code_discounts",
			"commera.paid_checkout.restore_accepted_addresses",
			"commera.taxes.business.validate_identity_fields",
		],
		"on_late_payment": "commera.commera_payment_gateways.late_payments.notify_store_owners",
		"on_discard": "commera.b2b.quote_access.keep_untold",  # //// Neoffice — Frappe 16 only
		"before_submit": "commera.b2b.quote_destination.keep_priced_country",  # //// Neoffice
	},
	"Sales Order": {
		"on_refund_update": "commera.plugin_events.on_refund_update",
		"before_insert": [
			"commera.order_access.set_default_payment_mode",  # //// Neoffice
			"commera.discounts.pricing.drop_copied_discounts",
			"commera.commera_loyalty.orders.prepare_order",  # //// Neoffice — the gift card (commera_loyalty)
			"commera.commera_loyalty.points_orders.prepare_order",  # //// Neoffice
			"commera.orders.pickup.hold_goods_at_the_place",  # //// Neoffice — reserved where it is collected
		],
		"before_change": "commera.commera_loyalty.points_orders.follow_closing",  # //// Neoffice — points
		"before_validate": [
			"commera.discounts.pricing.remove_code_discounts",
			"commera.taxes.business.attach_on_confirmation",
		],
		"validate": [
			"commera.discounts.pricing.apply_code_discounts",
			"commera.paid_checkout.restore_accepted_addresses",
			"commera.taxes.business.validate_identity_fields",
		],
		"after_insert": "commera.discounts.usage.record_uses_on_placement",  # //// Neoffice
		"on_submit": [
			"commera.discounts.usage.record_uses_on_submit",  # //// Neoffice — a desk order's uses
			"commera.commera_loyalty.orders.spend_card",  # //// Neoffice — the card is spent once
			"commera.commera_loyalty.earning.join_program",  # //// Neoffice — the promised points are credited
			"commera.commera_loyalty.points_orders.hold_points",  # //// Neoffice — until the invoice
			"commera.orders.status.update_so_status_from_related_doc",
			"commera.plugin_events.on_sales_order_stock_reservation",
			"commera.indexnow.on_sales_order",  # //// Neoffice
			"commera.storefront_cache.bump_stock",
			"commera.order_confirmation.on_sales_order_submit",
			# //// Neoffice — the merchant's submit of a draft the partner API sent asks for the money, as the cart does.
			"commera.commera_b2b.partner_api.orders.settle_a_confirmed_draft",
		],
		"on_cancel": [
			"commera.orders.status.update_so_status_from_related_doc",
			"commera.plugin_events.on_sales_order_cancel",
			"commera.plugin_events.on_sales_order_stock_reservation",
			"commera.indexnow.on_sales_order",  # //// Neoffice
			"commera.storefront_cache.bump_stock",
			"commera.commera_loyalty.orders.give_card_back",  # //// Neoffice
			"commera.commera_loyalty.points_orders.release_on_cancel",  # //// Neoffice
			"commera.refunds.void_requests_on_cancel",  # //// Neoffice
			"commera.discounts.usage.release_discount_uses",  # //// Neoffice — the codes come back
		],
		"on_update_after_submit": [
			"commera.plugin_events.on_sales_order_update_after_submit",
			"commera.doc_events.sales_order.on_update_after_submit",
		],
		"on_change": "commera.doc_events.sales_order.on_change",
		"on_trash": [
			"commera.doc_events.sales_order.on_trash",
			"commera.discounts.usage.release_discount_uses",  # //// Neoffice — a placed draft is deleted
		],
		"on_late_payment": "commera.commera_payment_gateways.late_payments.notify_store_owners",
	},
	# //// Neoffice — a cancelled journal of a gift card gives the card its balance back, and the one of a credit note
	# //// takes again what it gave (commera_loyalty)
	"Journal Entry": {
		"on_cancel": [
			"commera.commera_loyalty.orders.give_back_for_journal",
			"commera.commera_loyalty.returns.on_journal_cancel",
		]
	},
	# //// Neoffice — the points credited are the points announced (commera_loyalty)
	"Loyalty Point Entry": {"before_insert": "commera.commera_loyalty.earning.settle_entry"},
	"Loyalty Program": {"on_update": "commera.storefront_cache.bump_shop"},
	"Stock Ledger Entry": {
		"after_insert": [
			"commera.jobs.send_product_back_in_stock_email",
			"commera.plugin_events.on_stock_ledger_entry_insert",
			"commera.indexnow.on_stock_ledger_entry",  # //// Neoffice
			"commera.storefront_cache.bump_stock",
		],
		"on_submit": "commera.storefront_cache.bump_stock",
		"on_cancel": "commera.storefront_cache.bump_stock",
	},
	"Bin": {
		"on_update": "commera.storefront_cache.bump_stock",
	},
	# //// Neoffice — the page of a bundle shows its parts and has the stock of the scarcest (webshop_catalog/product_bundle.py).
	"Product Bundle": {
		"on_update": "commera.storefront_cache.bump_catalog",
		"on_trash": "commera.storefront_cache.bump_catalog",
	},
	"Warehouse": {
		"on_update": "commera.storefront_cache.bump_stock",
		"on_trash": "commera.storefront_cache.bump_stock",
	},
	"Item": {
		"validate": "commera.product_collections.sync_collections",
		"on_update": [
			"commera.plugin_events.on_item_update",
			"commera.base_prices.clear_sales_uom_cache",
			"commera.discounts.preview.clear_item_tax_cache",
			"commera.storefront_cache.bump_catalog",
			# //// Neoffice — its Website Item takes its name, its group… once the webshop is gone
			"commera.webshop_catalog.item_sync.on_item_update",
		],
		"on_change": [
			# //// Neoffice — an item filed in another group takes its pages with it
			"commera.webshop_catalog.page_groups.on_item_change",
			"commera.search.source_sync.on_source_change",
			"commera.base_prices.clear_sales_uom_cache",
			"commera.discounts.preview.clear_item_tax_cache",
			"commera.storefront_cache.bump_catalog",
		],
		"after_rename": [
			"commera.search.source_sync.on_source_rename",
			"commera.storefront_cache.bump_catalog",
			# //// Neoffice — an item merged into another: its page and all that leads to it follow the product kept
			"commera.merged_products.follow_merged_item",
		],
		# //// Neoffice — see follow_merged_item
		"before_rename": "commera.merged_products.note_pages_before_merge",
		# //// Neoffice — an item deleted by force goes off sale once the webshop is gone
		"after_delete": "commera.webshop_catalog.item_sync.on_item_deleted",
	},
	# ERPNext sets the Item's default manufacturer part number with db.set_value, which skips Item hooks.
	"Item Manufacturer": {
		"on_update": "commera.storefront_cache.bump_catalog",
		"on_trash": "commera.storefront_cache.bump_catalog",
	},
	"Style Attribute Configurator": {
		"after_insert": "commera.product_collections.add_configurator_to_collections",
		"on_trash": "commera.product_collections.remove_configurator_from_collections",
		"on_change": [
			"commera.search.source_sync.on_source_change",
			"commera.storefront_cache.bump_catalog",
		],
		"after_rename": [
			"commera.search.source_sync.on_source_rename",
			"commera.storefront_cache.bump_catalog",
		],
	},
	"Item Price": {
		# //// Neoffice — an item on request for want of a price shows the first one it gets.
		"after_insert": "commera.webshop_catalog.storefront.show_first_price",
		"on_update": [
			"commera.plugin_events.on_item_price_change",
			"commera.search.price_sync.on_item_price_change",
			"commera.base_prices.clear_template_price_cache",
			"commera.storefront_cache.bump_prices",
		],
		"on_trash": [
			"commera.plugin_events.on_item_price_change",
			"commera.search.price_sync.on_item_price_change",
			"commera.base_prices.clear_template_price_cache",
			"commera.storefront_cache.bump_prices",
		],
		"after_rename": [
			"commera.search.price_sync.on_item_price_rename",
			"commera.base_prices.clear_template_price_cache",
			"commera.storefront_cache.bump_prices",
		],
	},
	"POS Invoice": {
		"on_submit": "commera.utils.clear_pos_invoice_cache",
		"on_cancel": "commera.utils.clear_pos_invoice_cache",
		"on_update_after_submit": "commera.utils.clear_pos_invoice_cache",
		# //// Neoffice — upstream's "Commera Discount" hooks are gone with the doctype: a shop discount is a Pricing Rule (discounts/records.py).
	},
	"Automation Action": {
		"validate": "commera.automation.compat.check_flow_author",
		"before_discard": "commera.automation.compat.check_flow_author",
		"on_trash": "commera.automation.compat.check_flow_author",
	},
	"Automation Flow": {
		"validate": "commera.automation.compat.check_flow_author",
		"before_rename": "commera.automation.compat.check_flow_author",
		"before_discard": "commera.automation.compat.check_flow_author",
		"on_update": "commera.automation.reference_flows.sync_abandoned_checkout_email_on_flow_update",
	},
	"Style Attribute Variant": {
		# //// Neoffice — several shops: a new colour is sold where its product is (shop_catalogue.py)
		"before_insert": "commera.shop_catalogue.follow_the_product",
		"on_update": [
			# //// Neoffice — the publish switch of a page and its Website Items are one thing (website_items.py)
			"commera.webshop_catalog.website_items.on_page_update",
			# //// Neoffice — a page that changes its address keeps answering at the old one
			"commera.old_addresses.record_route_change",
			"commera.indexnow.on_page_update",  # //// Neoffice
			"commera.search.sync.on_update",
			"commera.plugin_events.on_style_attribute_variant_update",
			"commera.storefront_cache.bump_catalog",
		],
		"after_rename": [
			"commera.search.sync.after_rename",
			"commera.storefront_cache.bump_catalog",
		],
		"on_trash": [
			"commera.search.sync.on_trash",
			"commera.plugin_events.on_style_attribute_variant_trash",
			"commera.indexnow.on_page_trash",  # //// Neoffice
			"commera.localization.content.delete_translations",
			"commera.storefront_cache.bump_catalog",
		],
		# //// Neoffice — the addresses that led to the page lead to another of the product, or leave with it
		"after_delete": "commera.old_addresses.follow_deleted_page",
	},
	# //// Neoffice — the doctype is named "Commera Content Translation" here: upstream's name collides with another app's on a site (b3e6b363).
	"Commera Content Translation": {
		"on_update": [
			"commera.search.translations.on_translation_change",
			"commera.storefront_cache.bump_catalog_and_shop",
		],
		"on_trash": [
			"commera.search.translations.on_translation_change",
			"commera.storefront_cache.bump_catalog_and_shop",
		],
	},
	# //// Neoffice — the shop reads the site's menus too (commera.site_menu_links).
	"Site Menu": {
		"on_update": "commera.commera_ecommerce.doctype.commera_menu.menu_links.clear_menu_tree_cache",
		"on_trash": "commera.commera_ecommerce.doctype.commera_menu.menu_links.clear_menu_tree_cache",
	},
	"Commera Menu": {
		"on_update": [
			"commera.plugin_events.on_menu_change",
			"commera.commera_ecommerce.doctype.commera_menu.menu_links.clear_menu_tree_cache",
		],
		"on_trash": [
			"commera.plugin_events.on_menu_change",
			"commera.localization.content.delete_translations",
			"commera.commera_ecommerce.doctype.commera_menu.menu_links.clear_menu_tree_cache",
		],
	},
	"Commera Collection": {
		"on_update": [
			"commera.search.sync.on_update",
			"commera.plugin_events.on_menu_change",
			"commera.commera_ecommerce.doctype.commera_menu.menu_links.clear_menu_tree_cache",
			"commera.storefront_cache.bump_catalog_and_shop",
		],
		"after_rename": [
			"commera.search.sync.after_rename",
			"commera.commera_ecommerce.doctype.commera_menu.menu_links.clear_menu_tree_cache",
			"commera.storefront_cache.bump_catalog_and_shop",
		],
		"on_trash": [
			"commera.search.sync.on_trash",
			"commera.plugin_events.on_menu_change",
			"commera.localization.content.delete_translations",
			"commera.commera_ecommerce.doctype.commera_menu.menu_links.clear_menu_tree_cache",
			"commera.storefront_cache.bump_catalog_and_shop",
		],
	},
	# //// Neoffice — a question shown on a product's page, changed or taken off it (product_questions.py).
	"Website Message": {
		"on_change": "commera.product_questions.refresh_pages",
		"on_trash": "commera.product_questions.refresh_pages",
	},
	"Product Review": {
		"on_update": "commera.storefront_cache.bump_reviews",
		"on_trash": "commera.storefront_cache.bump_reviews",
	},
	"Commera Market": {
		"on_update": "commera.storefront_cache.bump_prices_and_shop",
		"on_trash": "commera.storefront_cache.bump_prices_and_shop",
	},
	"Currency Exchange": {
		"on_update": "commera.storefront_cache.bump_prices",
		"on_trash": "commera.storefront_cache.bump_prices",
	},
	# //// Neoffice — the theme translates the section texts: a change of the theme asks it to read them again
	"Shop Theme": {
		"on_update": [
			"commera.storefront_cache.bump_theme",
			"commera.localization.theme_units.mark_theme_texts",
		],
		"on_trash": "commera.storefront_cache.bump_theme",
	},
	# //// Neoffice — its texts and a layout's are read again too (mark_theme_texts)
	"Shop Theme Settings": {
		"on_update": [
			"commera.storefront_cache.bump_theme",
			"commera.localization.theme_units.mark_theme_texts",
		],
	},
	"Theme Layout": {
		"on_update": [
			"commera.storefront_cache.bump_theme",
			"commera.localization.theme_units.mark_theme_texts",
		],
		"on_trash": [
			"commera.storefront_cache.bump_theme",
			"commera.localization.theme_units.mark_theme_texts",
		],
	},
	# //// Neoffice — a translation written in the theme's store (its Translations screen, the automatic
	# //// translation or the shop's page): what shows the text is refreshed
	"Content Translation": {
		"on_update": "commera.localization.theme_store.translation_changed",
		"on_trash": "commera.localization.theme_store.translation_changed",
	},
	"Commera Standard Settings": {
		"on_update": "commera.storefront_cache.bump_theme",
	},
	# //// Neoffice — a category page and the categories page show a slideshow (webshop_catalog/listing.py).
	"Website Slideshow": {
		"on_update": "commera.storefront_cache.bump_catalog",
		"on_trash": "commera.storefront_cache.bump_catalog",
	},
	"Shop Default Theme Settings": {
		"on_update": "commera.storefront_cache.bump_theme",
	},
	"Payment Gateway Profile": {
		"on_update": "commera.storefront_cache.bump_shop",
		"on_trash": "commera.storefront_cache.bump_shop",
	},
	"Brand": {
		"on_update": "commera.storefront_cache.bump_catalog",
		"on_trash": "commera.storefront_cache.bump_catalog",
	},
	"Sales Invoice": {
		# //// Neoffice — an invoice paid from the account (invoice_payments.py).
		"on_late_payment": "commera.invoice_payments.book_late_payment",
		"before_mapping": "commera.item_price_guard.refuse_cart_quotation_invoice",
		"after_mapping": "commera.taxes.business.copy_pickup_gst_on_mapping",
		"before_insert": "commera.naming.set_return_series",
		# //// Neoffice — the invoice of an account order takes its payment terms (commera_b2b)
		"before_validate": [
			"commera.discounts.pricing.remove_code_discounts",
			"commera.commera_b2b.offline.take_order_terms",
			"commera.commera_loyalty.points_orders.redeem_on_invoice",  # //// Neoffice — ERPNext books the points
			"commera.commera_loyalty.orders.take_card_advance",  # //// Neoffice — then the gift card's journal
			"commera.taxes.business.preserve_invoice_pickup_gst",
		],
		"validate": [
			"commera.discounts.pricing.apply_code_discounts",
			"commera.paid_checkout.restore_accepted_addresses",
			"commera.taxes.business.validate_identity_fields",
		],
		"on_submit": [
			"commera.discounts.usage.record_uses_on_invoice",  # //// Neoffice — a sale billed at the desk or at the till
			"commera.discounts.usage.release_uses_on_full_return",  # //// Neoffice — a till sale returned in full
			"commera.orders.status.update_so_status_from_related_doc",
			"commera.commera_loyalty.sales.on_invoice_submit",  # //// Neoffice — the gift cards of the sale
			"commera.commera_loyalty.points_orders.hold_again",  # //// Neoffice — what is left to bill
			"commera.commera_loyalty.returns.on_submit",  # //// Neoffice — a return gives back points and card
		],
		"before_submit": "commera.commera_loyalty.returns.before_submit",  # //// Neoffice
		"before_cancel": "commera.commera_loyalty.returns.before_cancel",  # //// Neoffice
		"on_update": "commera.commera_loyalty.points_orders.hold_again_for_draft",  # //// Neoffice
		"on_cancel": [  # //// Neoffice
			"commera.commera_loyalty.sales.on_invoice_cancel",
			"commera.commera_loyalty.points_orders.hold_again",
			"commera.commera_loyalty.returns.on_cancel",
			"commera.discounts.usage.release_discount_uses",  # //// Neoffice — a sale billed at the desk
		],
	},
	# //// Neoffice — money booked for a transfer order releases it (commera_b2b)
	"Payment Entry": {
		# //// Neoffice — a transfer order's money closes its Payment Request the ERPNext way (commera_b2b), and a
		# //// refund is asked of the provider before the entry is submitted.
		"before_submit": [
			"commera.commera_b2b.offline.link_transfer_request",
			"commera.doc_events.payment_entry.before_submit",
		],
		"on_submit": [
			"commera.doc_events.payment_entry.on_submit",
			"commera.commera_b2b.offline.release_orders_paid_by",
			"commera.commera_loyalty.sales.mint_paid_by",  # //// Neoffice — the gift cards of a paid sale
		],
		"on_cancel": "commera.commera_loyalty.sales.void_unpaid",  # //// Neoffice — the sale is unpaid again
	},
	"Translation": {
		"on_update": "commera.doc_events.translation.on_update",
		"on_trash": "commera.doc_events.translation.on_trash",
	},
	# //// Neoffice — the record of the desk's returns window (the theme's): it names the credit note of the return
	"Customer Return": {"on_change": "commera.orders.return_requests.follow_customer_return"},
	"Delivery Note": {
		"before_insert": "commera.naming.set_return_series",
		# //// Neoffice — goods whose money went back in full do not leave.
		"before_submit": [
			"commera.refunds.refuse_shipping_a_refunded_order",
			"commera.doc_events.delivery_note.before_submit",  # //// Neoffice — one credit note per return
		],
		"before_validate": "commera.discounts.pricing.remove_code_discounts",
		"validate": "commera.discounts.pricing.apply_code_discounts",
		"after_insert": "commera.orders.status.update_so_status_from_related_doc",
		"on_submit": [
			"commera.orders.status.update_so_status_from_related_doc",
			"commera.doc_events.delivery_note.on_submit",
		],
		"before_cancel": "commera.doc_events.delivery_note.before_cancel",  # //// Neoffice — its credit note first
		"on_cancel": [
			"commera.orders.status.update_so_status_from_related_doc",
			"commera.doc_events.delivery_note.on_cancel",  # //// Neoffice — the buyer's return request
		],
		"on_trash": "commera.orders.status.update_so_status_from_related_doc",
	},
	"Shipment": {
		"validate": "commera.doc_events.shipment.validate",
		"before_update_after_submit": "commera.doc_events.shipment.before_update_after_submit",
		"on_update": "commera.doc_events.shipment.on_update",
		"on_submit": "commera.doc_events.shipment.on_submit",
		"on_update_after_submit": "commera.doc_events.shipment.on_update_after_submit",
		"before_cancel": "commera.doc_events.shipment.before_cancel",
		"on_cancel": "commera.doc_events.shipment.on_cancel",
	},
}

jinja = {
	"filters": ["commera.utils.can_return"],
	"methods": [
		# //// Neoffice — the shop account's menu (account_menu.py)
		"commera.account_menu.get_account_menu",
		"commera.analytics.ai_referrers.get_ai_assistant_sources",
		"commera.b2b.settings.get_b2b_context",
		"commera.branding.get_brand_assets",
		# //// Neoffice — the gift card's page and the account's list of cards (commera_loyalty).
		"commera.commera_loyalty.product.get_gift_card_offer_of",
		# //// Neoffice — a line that takes a choice which prices it, a course's duration (line_choices.py).
		"commera.line_choices.get_line_choice_of",
		"commera.commera_loyalty.card_page.describe_gift_card_page",
		"commera.commera_loyalty.card_page.draw_card_tile",
		"commera.commera_loyalty.cart.takes_gift_cards",
		"commera.commera_loyalty.product.get_gift_card_url",
		"commera.commera_loyalty.account.get_my_gift_cards",
		"commera.commera_loyalty.buyer.get_points_line",  # //// Neoffice — "Earn 24 points", on a card
		"commera.commera_loyalty.buyer.get_points_lines",  # //// Neoffice — the same on a page, size by size
		"commera.commera_loyalty.buyer.get_points_page",  # //// Neoffice — the account's page
		"commera.builder_themes.head.commera_builder_head",
		# //// Neoffice — the terms of sale the checkout makes a buyer accept (commera_b2b/terms.py).
		"commera.commera_b2b.terms.get_checkout_terms_text",
		# //// Neoffice — a reseller's catalogues: the fonts of their pages, and the sheets of a product (reseller_catalogues).
		"commera.commera_b2b.reseller_catalogues.pages.get_catalogue_fonts",
		"commera.commera_b2b.reseller_catalogues.sheet.get_product_sheets",
		"commera.guest.is_guest_checkout_enabled",
		# //// Neoffice — the most units a line of the cart takes: the pages say it before the cart refuses (base.html).
		"commera.commera_ecommerce.doctype.commera_cart.commera_cart.get_max_line_quantity",
		"commera.localization.cart_currency.get_cart_currency",
		"commera.localization.formatter.email_money",
		"commera.localization.get_country_choices",
		"commera.localization.get_localization",
		"commera.localization.get_market_place",
		# //// Neoffice — the language a page tells its calls, when the website profile adds it (frappe-call-script.html).
		"commera.localization.theme_content.get_profile_page_language",
		"commera.localization.switch_url",
		"commera.localization.url",
		# //// Neoffice — why the shop refused the code of a link, on the cart and the checkout (referral_links.py).
		"commera.referral_links.get_link_code_refusal",
		"commera.print_views.get_commera_print_view",
		"commera.taxes.get_store_tax_context",
		"commera.utils.format_theme_css",
		"commera.utils.get_currency_symbol",
		"commera.search.result_card.get_search_result_fields",
		"commera.search.typeahead.get_typeahead",
		"commera.sdk.format.product_url",
		# //// Neoffice — the pictures, references, stock and free delivery of the product page (product_page.py).
		"commera.webshop_catalog.product_page.describe_product_page",
		"commera.webshop_catalog.product_page.shows_free_delivery",
		"commera.webshop_catalog.card_marks.get_card_reader",  # //// Neoffice — the hearts and the bells of the cards
		# //// Neoffice — the question a visitor may ask on the page, and those the merchant shows there.
		"commera.product_questions.get_product_questions",
		"commera.seo_jinja",
		# //// Neoffice — the shop's header section asks whether the Builder's header takes its place (shop_chrome.py).
		"commera.shop_chrome.builder_header_on",
		# //// Neoffice — the shop's header drops its cart where the shop takes no order (guest_gates.py).
		"commera.guest_gates.takes_no_order",
		"commera.guest_gates.is_cart_closed",
		"commera.guest_gates.has_request_cart",
		# //// Neoffice — whether the reader may ask for a quote, and what the shop announces (quote_requests.py).
		"commera.b2b.quote_requests.get_quote_offer",
		"commera.guest_gates.is_quote_mode",
		"commera.guest_gates.hides_prices",
		"commera.guest_gates.shows_no_price",
		# //// Neoffice — a visitor of a shop for businesses gets no cart in its pages (shop.py).
		"commera.shop.refuses_visitor_orders",
		# //// Neoffice — the wall of a shop for businesses offers the request of an account only where it can be filed.
		"commera.b2b.visitor_request.can_request_account",
		# //// Neoffice — the pages a closed shop keeps open show no way to its catalogue (base.html, header.html).
		"commera.storefront_access.is_storefront_hidden",
		"commera.shop_data.get_header_data",
		"commera.shop_data.get_storefront_menu",
		"commera.store_frame.get_shop_details",
		"commera.store_frame.get_storefront_footer",
		"commera.shop_themes.jinja_helpers.shop_theme_asset_url",
		"commera.shop_themes.jinja_helpers.shop_theme_config",
		"commera.shop_themes.jinja_helpers.format_shop_theme_css",
		"commera.shop_themes.jinja_helpers.get_theme_editor_url",
		"commera.shop_themes.sections.render_layout",
		"commera.shop_themes.storefront_header.render_storefront_header",
		"commera.storefront_plugins.format_plugin_includes",
		"commera.storefront_plugins.plugin_slot",
		# //// Neoffice — the product and brand carousels a Builder page includes (builder_blocks.py).
		"commera.builder_blocks.commera_carousel_products",
		"commera.builder_blocks.commera_carousel_brands",
		"commera.builder_blocks.commera_carousel_link",
		"commera.builder_blocks.commera_carousel_first_print",
		"commera.builder_blocks.commera_carousel_id",
	],
}

update_website_context = [
	"commera.website_context.update_website_context",
	# //// Neoffice — several shops: a shop's robots.txt names its own sitemap
	"commera.shop.rewrite_robots",
	"commera.roles.redirect_commera_users_from_desk",
	"commera.onboarding.redirect_from_desk_before_setup",
	# //// Neoffice — the portal's pages draw the shop account's menu (account_menu.py)
	"commera.account_menu.update_website_context",
	# //// Neoffice — the site's own sign-in page leads a professional to the shop's form (b2b/account_request.py)
	"commera.b2b.account_request.name_the_page",
]

# GDPR erasure: the event log stores the signed-in email as plain Data, so core is told which column to redact.
user_data_fields = [
	{
		"doctype": "Storefront Analytics Event",
		"filter_by": "visitor_user",
		"redact_fields": ["visitor_user"],
	},
	{
		"doctype": "Commera Abandoned Checkout",
		"filter_by": "email",
		"redact_fields": ["email", "customer_name", "user"],
	},
	# //// Neoffice — see analytics/carts.py
	{
		"doctype": "Commera Cart Record",
		"filter_by": "user",
		"redact_fields": ["user"],
	},
]

# Deliberately NOT frappe's `sqlite_search` hook: it enlists a global `*` doc_events probe on every save.


ignore_links_on_delete = [
	"Bulk Image Upload Log",
	"Bulk Style Attribute Configurator Creation Log",
	"Commera Abandoned Checkout",
	"Commera Event",
	"Commera Event Delivery",
	"Commera Webhook Log",
	"Commera Push Device",
	"Commera Push Log",
	"Commera Return Request",  # //// Neoffice — it says what a buyer asked; it must never hold an order back
	# //// Neoffice — a use leaves with its order (discounts/usage.py); it must never hold a record.
	"Commera Discount Use",
	# //// Neoffice — what a reseller put in a catalogue must never hold back a product, a category, a brand or a customer.
	"Commera Catalogue Access",
	"Commera Catalogue Choice",
	"Commera Reseller Catalogue",
	"Commera Reseller Feed",
	"Commera Reseller Markup",
	"Commera Reseller Profile",
	# //// Neoffice — a cart that is counted (analytics/carts.py) must never hold a customer's account or a quotation.
	"Commera Cart Record",
	# Lets a record go even when its app does not hook delete_translations on on_trash.
	"Commera Content Translation",
]

# Apps
# ------------------


# `name` must stay the app name: frappe.apps.get_route matches on it to resolve /apps tiles.
add_to_apps_screen = [
	{
		"name": "commera",
		"logo": "/assets/commera/images/commera.svg",
		"title": "Commera",
		"route": "/commera",
		"has_permission": "commera.roles.has_app_permission",
	}
]

# Includes in <head>
# ------------------

# include js, css files in header of desk.html
# app_include_css = "/assets/commera/css/commera.css"
# app_include_js = "/assets/commera/js/commera.js"

# include js, css files in header of web template
# web_include_css = "/assets/commera/css/commera.css"
# web_include_js = "/assets/commera/js/commera.js"

# include custom scss in every website theme (without file extension ".scss")
# website_theme_scss = "commera/public/scss/website"

# include js, css files in header of web form
# webform_include_js = {"doctype": "public/js/doctype.js"}
# webform_include_css = {"doctype": "public/css/doctype.css"}

# include js in page
# page_js = {"page" : "public/js/file.js"}

# include js in doctype views
# doctype_js = {"doctype" : "public/js/doctype.js"}
# doctype_list_js = {"doctype" : "public/js/doctype_list.js"}
# doctype_tree_js = {"doctype" : "public/js/doctype_tree.js"}
# doctype_calendar_js = {"doctype" : "public/js/doctype_calendar.js"}

# Desk module icons
# //// Neoffice — Frappe 15 puts "/assets/" before these paths itself; Frappe 16 takes them whole.
_assets = "" if int(frappe.__version__.split(".")[0]) < 16 else "/assets/"
app_include_icons = [f"{_assets}commera/icons/module-icons.svg"]

# Home Pages
# ----------

# application home page (will override Website Settings)
# home_page = "login"

# website user home page (by Role)
# role_home_page = {
# 	"Role": "home_page"
# }

# Generators
# ----------

# automatically create page for each record of this doctype
# website_generators = ["Web Page"]

# Jinja
# ----------

# add methods and filters to jinja environment
# jinja = {
# 	"methods": "commera.utils.jinja_methods",
# 	"filters": "commera.utils.jinja_filters"
# }

# Installation
# ------------

# before_install = "commera.install.before_install"
# after_install = "commera.install.after_install"

# Uninstallation
# ------------

# after_uninstall = "commera.uninstall.after_uninstall"

# Integration Setup
# ------------------

# before_app_install = "commera.utils.before_app_install"
# after_app_install = "commera.utils.after_app_install"

# Integration Cleanup
# -------------------

# before_app_uninstall = "commera.utils.before_app_uninstall"
# after_app_uninstall = "commera.utils.after_app_uninstall"

# Desk Notifications
# ------------------
# See frappe.core.notifications.get_notification_config

# notification_config = "commera.notifications.get_notification_config"

# Permissions
# -----------

# //// Neoffice — the shop's administrator reaches the shop's rules and codes, not the ERP's others nor gift cards.
permission_query_conditions = {
	"Pricing Rule": "commera.discounts.permissions.get_rule_conditions",
	"Coupon Code": "commera.discounts.permissions.get_code_conditions",
}

has_permission = {
	"Pricing Rule": "commera.discounts.permissions.has_rule_permission",
	"Coupon Code": "commera.discounts.permissions.has_code_permission",
}

# DocType Class
# ---------------
# Override standard doctype classes


extend_doctype_class = {
	"Payment Entry": ["commera.doc_events.payment_entry.OrderPaymentEntry"],
	"Shipping Rule": ["commera.shipping.shipping_rule.StoreShippingRule"],
	"Shipment": ["commera.shipping.labelled_shipment.LabelledShipment"],  # //// Neoffice — Swiss Post labels
}

# Document Events
# ---------------

# doc_events = {
# 	"*": {
# 		"on_update": "method",
# 		"on_cancel": "method",
# 		"on_trash": "method"
# 	}
# }

# Scheduled Tasks
# ---------------

# scheduler_events = {
# 	"all": [
# 		"commera.tasks.all"
# 	],
# 	"daily": [
# 		"commera.tasks.daily"
# 	],
# 	"hourly": [
# 		"commera.tasks.hourly"
# 	],
# 	"weekly": [
# 		"commera.tasks.weekly"
# 	],
# 	"monthly": [
# 		"commera.tasks.monthly"
# 	],
# }

# Testing
# -------

before_tests = "commera.install.before_tests"

# Run after a store order is confirmed and committed. Each gets the Sales Order name.
commera_order_confirmed = [
	"commera.taxes.verification.schedule_gstin_check",
	"commera.push.schedule_low_stock_check",
]

# Overriding Methods
# ------------------------------

override_whitelisted_methods = {
	# //// Neoffice — the old shop's quick order fills the shop's cart, not the old one (old_shop_quick_order.py)
	"webshop.webshop.quick_order.api.add_lines": "commera.old_shop_quick_order.add_lines",
	# //// Neoffice — and its grid shows a wholesale buyer the prices that cart charges.
	"webshop.webshop.quick_order.api.get_matrix": "commera.old_shop_quick_order.get_matrix",
	# Carriers set up before the move still post to the bwh_shipping URL; drop once they use the new one.
	"bwh_shipping.bwh_shipping.webhook.handle": "commera.shipping.webhook.handle",
}
#
# each overriding function accepts a `data` argument;
# generated from the base implementation of the doctype dashboard,
# along with any modifications made in other Frappe apps
# override_doctype_dashboards = {
# 	"Task": "commera.task.get_dashboard_data"
# }

# exempt linked doctypes from being automatically cancelled
#
# auto_cancel_exempted_doctypes = ["Auto Repeat"]

# Ignore links to specified DocTypes when deleting documents
# -----------------------------------------------------------

# ignore_links_on_delete = ["Communication", "ToDo"]

# Request Events
# ----------------

# //// Neoffice — after_request is set once, beside before_request: a second assignment would replace it.

# Job Events
# ----------
# before_job = ["commera.utils.before_job"]
# after_job = ["commera.utils.after_job"]

# User Data Protection
# --------------------

# user_data_fields = [
# 	{
# 		"doctype": "{doctype_1}",
# 		"filter_by": "{filter_by}",
# 		"redact_fields": ["{field_1}", "{field_2}"],
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_2}",
# 		"filter_by": "{filter_by}",
# 		"partial": 1,
# 	},
# 	{
# 		"doctype": "{doctype_3}",
# 		"strict": False,
# 	},
# 	{
# 		"doctype": "{doctype_4}"
# 	}
# ]

# Automatically update python controller files with type annotations for this app.
export_python_type_annotations = True

# //// Neoffice — the journal of the partner API's calls is kept 30 days (commera_b2b/partner_api/journal.py)
default_log_clearing_doctypes = {
	"Commera Event": 14,
	"Commera Webhook Log": 30,
	"Commera Push Log": 30,
	"Commera Partner Call": 30,
}

scheduler_events = {
	# Cron entries still only fire on the scheduler tick (scheduler_tick_interval, 4 minutes by default),
	# so a retry due after 1 minute really runs up to a tick later.
	"cron": {
		"* * * * *": ["commera.plugin_events.run_due_deliveries"],
		"*/5 * * * *": [
			"commera.abandoned_checkout.tracker.sweep_abandoned_checkouts",
			"commera.indexnow_sending.send_changes",  # //// Neoffice
		],
	},
	"hourly": [
		"commera.plugin_events.sweep_missed_cod_payments",
		# //// Neoffice — a sold-out product also comes back by ways no voucher tells (restock.py).
		"commera.webshop_catalog.restock.notify_waiting_shoppers",
	],
	# Per-site hash offset avoids every site on a shared Frappe Cloud server hitting the exchange at :00.
	"hourly_maintenance": [
		"commera.cloud.link.queue_link_if_pending",
	],
	# Long queue, not the short one: sync_status() is a gateway round-trip per pending request, so a
	# slow gateway would otherwise sit on a worker the whole storefront shares.
	"hourly_long": [
		"commera.jobs.sync_pending_gateway_payments",
		# //// Neoffice — a refund the provider never answered is looked up there (lost_refunds.py).
		"commera.commera_payment_gateways.lost_refunds.look_up_all",
	],
	# //// Neoffice — payments confirmed after the hourly run gave up (jobs.py).
	"daily_long": [
		"commera.jobs.sync_late_gateway_payments",
		# //// Neoffice — whether the domain of each shop leads here, with its certificate.
		"commera.api.admin.shops.check_shop_domains",
	],
	"daily": [
		"commera.jobs.delete_notified_oos",
		"commera.jobs.delete_old_draft_quotations",
		# //// Neoffice — pending Newsletter confirmations are rows of a table, not cache entries.
		"commera.jobs.delete_expired_newsletter_confirmations",
		"commera.commera_ecommerce.doctype.commera_cart.commera_cart.delete_abandoned_guest_carts",
		"commera.abandoned_checkout.tracker.cleanup_old_abandoned_checkouts",
		# //// Neoffice — a cart keeps counting and forgets whose it was, as the abandoned checkouts above.
		"commera.analytics.carts.forget_old_buyers",
		"commera.search.build.rebuild_index_nightly",
		"commera.og.generator.clear_old_cards",
		# //// Neoffice — the partner API's idempotency keys are forgotten 90 days after their order, never while it waits.
		"commera.commera_b2b.partner_api.orders.purge_old_keys",
		# //// Neoffice — a reseller's catalogues are kept thirty days, and their feeds take the prices of the day.
		"commera.commera_b2b.reseller_catalogues.making.clean_up",
		"commera.commera_b2b.reseller_catalogues.feeds.refresh_all",
		# //// Neoffice — the codes of an import of gift cards left by a reload do not stay on the server.
		"commera.commera_loyalty.card_import.forget_old_files",
	],
}

email_as_user_id_in_tests = True

# //// Neoffice — `.TFY.` in the naming series is an ERPNext 16 variable; ERPNext 16 keeps answering it first.
# To remove when the fleet runs Frappe 16.
naming_series_variables = {"TFY": "commera.frappe15.parse_truncated_fiscal_year"}

# //// Neoffice — the carousels the Builder offers on a page, with the webshop's parameter names so a stored page
# //// keeps working. The Builder reads this hook (site_ai/components.py); upstream has no such hook.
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
				# //// Neoffice — the box lists the shop's categories (collections, then item groups) instead of a free text.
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
				# //// Neoffice — word for word the Builder's: no address of the old shop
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

# //// Neoffice — the Builder's site header leads its cart, search and account to the shop: the bridge the Builder reads
# //// (builder/shop_bridge.py).
shop_chrome_bridge = "commera.shop_chrome.get_bridge"

# //// Neoffice — the till prices a sale with the shop's own discounts: POS Next reads the functions this gives it
# //// (discounts/till.py), and a site that has not switched Commera on does not see the hook (dormant.py).
pos_next_shop_discounts = ["commera.discounts.till.get_provider"]

# //// Neoffice — a site that has not switched Commera on (site_config `commera_active`) sees none of the hooks above.
# See dormant.py. A hook added here is hidden the same way; nothing else to do.
from commera.dormant import visible_names


def __dir__():
	return visible_names(globals())


# //// Neoffice — what the online shop owns, so that a site that has not switched it on shows none of it (14.12.2026): the
# //// theme's `neoffice_trade_footprint` hook, which nothing reads on a site without the theme. Upstream has no such hook.
neoffice_trade_footprint = ["commera.neoffice_footprint.footprint"]

# //// Neoffice — the gear of the website space (neoffice_theme's settings window) leads to the shop's
# product list settings.
neoffice_document_settings_sections = ["commera.neoffice_settings.document_settings_sections"]

# //// Neoffice — what an entry of the site's menus opens on this shop (builder.site_menu.link_types).
site_menu_link_types = ["commera.site_menu_links.kinds"]
# //// Neoffice — where the shop shows a menu of the site, said in the site editor's list of menus.
site_menu_places = ["commera.site_menu_links.shop_places"]
# //// Neoffice — the products the newsletter studio of the theme offers, where the webshop's table has none here.
newsletter_product_rows = ["commera.newsletter_products.get_rows"]
# //// Neoffice — the brands a site shows, said by the shop that serves it: the Builder's brand carousel is drawn only
# //// over brands the storefront lists (builder.empty_includes._offered_brands). Webshop's rule reads the brand of a
# //// Website Item, a field the pages of this shop never read: it answered "none" where the storefront lists brands.
offered_brands_provider = ["commera.builder_blocks.get_site_brands"]
# //// Neoffice — what a website item's product card says of its stock, from this shop's own count: the desk's stock status
# //// (neoffice_theme.stock) reads it here, so that a site whose shop is this one no longer asks webshop. Webshop's
# //// answer stays for a site that does not run this shop.
shop_availability_provider = ["commera.webshop_catalog.stock.get_card_availability"]
# //// Neoffice — the shop's administrator may use the site editor (builder.site_editor.permissions): they already
# //// edit the shop's menus.
site_editor_roles = ["Commera Admin"]
# //// Neoffice — and where the editor opens inside the shop: a link /site-editor/… sends a shop administrator who
# //// builds no pages here (builder.site_editor.address).
site_editor_address = ["/commera/storefront/site"]
# //// Neoffice — a question about a product is a message of the site: its answer leaves in the shop's own email, and the
# //// bell opens it here for who runs the shop (neoffice_theme/website_messages.py).
product_question_mail = ["commera.product_questions.send_answer"]
product_question_page = ["commera.product_questions.get_question_page"]
# //// Neoffice — the ERP's returns window (neoffice_theme/logistics/customer_return.py) asks the shop for what is its own
# //// on a parcel of a web order: the invoice of the order, its credit note, the money its provider gives back.
neo_shop_return = ["commera.orders.desk_returns.get_shop_return"]
