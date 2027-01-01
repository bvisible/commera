# //// Neoffice — added file (no upstream equivalent)
"""What Nora may do with each method of the merchant's dashboard: L read, A has a draft state, B done then kept or undone, C click only, X never.
A method added without a class turns tests/test_nora_classes.py red."""

import ast
import os

# Methods that left a file for another: they keep the key they had there, the name Nora's tools are made of.
# key -> the file of `api/admin/` that holds the method, by its stem.
MOVED = {
	"analytics.get_best_sellers": "shop_reports",
	"analytics.get_cart_report": "shop_reports",
	"api_orders.cancel_order": "orders",
	"api_orders.get_sales_order_refund_status": "refunds",
	"dashboard.get_abandoned_carts": "analytics_dashboard",
	"dashboard.get_device_split": "analytics_dashboard",
	"dashboard.get_external_summaries": "analytics_dashboard",
	"dashboard.get_funnel": "analytics_dashboard",
	"dashboard.get_item_analytics": "analytics_dashboard",
	"dashboard.get_landing_pages": "analytics_dashboard",
	"dashboard.get_live_view": "analytics_dashboard",
	"dashboard.get_overview": "analytics_dashboard",
	"dashboard.get_product_engagement": "analytics_dashboard",
	"dashboard.get_sales_heatmap": "analytics_dashboard",
	"dashboard.get_sales_timeseries": "analytics_dashboard",
	"dashboard.get_stock_movement": "analytics_dashboard",
	"dashboard.get_top_products": "analytics_dashboard",
	"dashboard.get_tracking_health": "analytics_dashboard",
	"dashboard.get_traffic_sources": "analytics_dashboard",
	"returns.return_items": "refunds",
}

# A method whose name starts so reads and writes nothing (checked by problems(), and by the test that plays them).
READ_PREFIXES = (
	"count_",
	"get_",
	"list_",
	"search_",
	"preview_",
	"download_",
	"validate_",
	"look_up_",
	"find_",
	"export_",
)
READ_NAMES = frozenset(
	{
		"test_discount",
		# //// Neoffice — the drawings of a gift card in the settings
		"draw_gift_card_models",
		"draw_gift_card_preview",
		"print_label",  # //// Neoffice — the file of a label already made
		"print_papers",  # //// Neoffice — the slip and the return sheet of a parcel, already prepared
		"check_theme",  # //// Neoffice — it draws each page of a theme and names its errors, nothing is kept
	}
)

# What a read must never call (a direct call only: the test that plays the reads watches the writes the helpers make).
WRITE_CALLS = frozenset(
	{
		"insert",
		"save",
		"submit",
		"cancel",
		"delete",
		"delete_doc",
		"set_value",
		"db_set",
		"db_insert",
		"db_update",
		"rename_doc",
		"sendmail",
		"enqueue",
		"commit",
		"run_method",
	}
)

# "<module>.<method>" -> class, for everything that is not a plain read. An explicit entry wins over the name rule.
CLASSES = {
	# A: the method has a draft state (a discount that is not switched on, a product not published, a parcel in preparation, a
	# theme not published). Nora finishes what the merchant asks (21.12: she switches it on, publishes, saves); she leaves the
	# draft when the merchant asks her to prepare, or when the shop refuses a piece of it, and the click on the card then makes
	# it live.
	"b2b.revise_quote": "A",
	"b2b.save_quote_pricing": "A",
	"builder_theme.create_theme": "A",
	"catalog.create_product": "A",
	"discounts.save_discount": "A",
	"erpnext_import.start_erpnext_import": "A",
	"fulfilment.add_to_package": "A",
	"fulfilment.mark_processing": "A",
	"fulfilment.remove_from_package": "A",
	"fulfilment.split_package": "A",
	"fulfilment.unpack_package": "A",
	"imports.run_import": "A",
	"theme.create_builder_theme": "A",
	"theme_layout.save_draft": "A",
	# B: Nora does it, the merchant sees a card and keeps it or undoes it afterwards (the card says so when a change cannot be taken back).
	"abandoned_checkouts.save_recovery_settings": "B",
	"abandoned_checkouts.send_recovery_email_now": "B",
	"ai_agents.save_ai_agent_settings": "B",
	"analytics.save_analytics_settings": "B",
	"automations.create_automation_from_template": "B",
	"automations.delete_automation": "B",
	"automations.set_automation_enabled": "B",
	"b2b.decline_quote": "B",
	"b2b.save_customer_b2b": "B",
	"b2b.send_quote": "B",
	"builder_theme.make_theme_live": "B",
	"theme_layout.make_live": "B",
	"builder_theme.publish_theme": "B",
	"bulk_products.print_labels": "B",
	"bulk_products.resume": "B",
	"bulk_products.start": "B",
	"catalog.add_attribute_value": "B",
	"catalog.add_product_images": "B",
	"catalog.add_products_to_collection": "B",
	"catalog.clear_swatch": "B",
	"catalog.create_attribute": "B",
	"catalog.create_category": "B",
	"catalog.create_collection": "B",
	"catalog.delete_collection": "B",
	"catalog.move_product_image": "B",
	"catalog.receive_product_stock": "B",
	"catalog.remove_product_image": "B",
	"catalog.remove_products_from_collection": "B",
	"catalog.rename_attribute_value": "B",
	"catalog.rename_collection": "B",
	"catalog.retry_variant_job": "B",
	"catalog.save_all_variant_values": "B",
	"catalog.save_product_options": "B",
	"catalog.save_product_prices": "B",
	"catalog.set_attribute_kind": "B",
	"catalog.set_product_published": "B",
	"catalog.set_restock_level": "B",
	"catalog.set_swatch": "B",
	"catalog.set_variant_price": "B",
	"catalog.set_variant_published": "B",
	"catalog.update_product": "B",
	"brand_page.save_brand_page": "B",  # //// Neoffice — the words of the page of a brand
	"category_page.save_category_page": "B",
	"closure.close_shop": "B",  # //// Neoffice — a shop closed for a while
	"closure.open_shop": "B",  # //// Neoffice — a shop closed for a while
	"collection_listing.save_settings": "B",
	"customer_emails.send_test_email": "B",
	"customer_emails.set_email_enabled": "B",
	"customer_emails.set_email_template": "B",
	"customers.save_customer_group": "B",
	"customers.save_customer_note": "B",
	"delivery_options.delete_delivery_option": "B",
	"delivery_options.delete_shipping_rule_row": "B",
	"delivery_options.save_delivery_option": "B",
	"delivery_options.save_delivery_option_rules": "B",
	"delivery_options.save_shipping_rule_row": "B",
	"delivery_options.toggle_delivery_option": "B",
	"neo_delivery_options.save_delivery_option_collection": "B",  # //// Neoffice — delivered, or collected in store
	"discounts.create_codes": "B",
	"discounts.delete_discount": "B",
	"erpnext_import.publish_imported_products": "B",
	"fulfilment.cancel_package_fulfilment": "B",
	"fulfilment.fulfil_items": "B",
	"fulfilment.hold_package": "B",
	"fulfilment.mark_package_delivered": "B",
	"fulfilment.mark_package_fulfilled": "B",
	"fulfilment.mark_package_not_delivered": "B",
	"fulfilment.record_label_printed": "B",
	"fulfilment.release_package_hold": "B",
	"fulfilment.set_package_tracking": "B",
	"gift_cards.save_gift_card_settings": "B",  # //// Neoffice — the gift cards of the shop
	"gift_cards.start_gift_card": "B",  # //// Neoffice — the product « Gift card »
	"google_feed.save_google_category": "B",  # //// Neoffice — the products given to Google
	"home.set_storefront_published": "B",
	"imports.match_import_images": "B",
	"imports.publish_imported_products": "B",
	"inventory.receive_stock": "B",
	"inventory.set_stock": "B",
	"language.set_language": "B",
	"markets.create_market": "B",
	"markets.delete_market": "B",
	"markets.update_market": "B",
	"menus.add_node": "B",
	"menus.create_menu": "B",
	"menus.delete_menu": "B",
	"menus.delete_node": "B",
	"menus.move_node": "B",
	"menus.rename_menu": "B",
	"menus.set_menu_type": "B",
	"menus.set_visibility": "B",
	"menus.update_node": "B",
	"onboarding.complete_onboarding": "B",
	"onboarding.save_brand": "B",
	"onboarding.save_profile": "B",
	"onboarding.start_store_setup": "B",
	"orders.confirm_order": "B",
	"orders.fulfil_order": "B",
	"pages.delete_page": "B",
	"pages.save_page": "B",
	"partner_api.give_partner_access": "B",
	"partner_api.refuse_partner_access": "B",
	"partner_api.resume_partner_access": "B",
	"partner_api.save_partner_access_limits": "B",
	"partner_api.save_partner_api_settings": "B",
	# The key is taken back for good: its owner makes another one, nobody restores this one (the card says so).
	"partner_api.revoke_partner_key": "B",
	"partner_api.suspend_partner_access": "B",
	"plugins.save_plugin_setting": "B",
	"plugins.set_storefront_enabled": "B",
	"product_sheet.save_product_photo": "B",
	"product_sheet.save_product_sheet": "B",
	"product_sheet.sell_used_unit": "B",
	"put_online.put_item_online": "B",  # //// Neoffice — the Item form's button: unticked again takes it off
	"questions.set_on_product_page": "B",  # //// Neoffice — shown on the product's page, or taken off it
	# //// Neoffice — the catalogues of a reseller: given, cut, given back, a link closed, a feed stopped
	"reseller_catalogues.close_customer_catalogue_link": "B",
	"reseller_catalogues.cut_customer_catalogues": "B",
	"reseller_catalogues.give_customer_catalogues": "B",
	"reseller_catalogues.restore_customer_catalogues": "B",
	"reseller_catalogues.save_reseller_catalogue_settings": "B",
	"reseller_catalogues.stop_customer_catalogue_feed": "B",
	"reviews.save_reply": "B",
	"reviews.set_published": "B",
	"sample_products.load_sample_products": "B",
	"sample_products.remove_sample_products": "B",
	"search_engines.save_search_engines": "B",  # //// Neoffice — telling the search engines of a change
	"settings.install_demo_data": "B",
	"settings.save_advanced_settings": "B",
	"settings.save_pickup_address": "B",
	"settings.save_profile": "B",
	"settings.save_store_pickup": "B",
	"settings.save_store_settings": "B",
	"settings.save_tab_settings": "B",
	"settings.save_warehouse_pickup": "B",
	"return_requests.save_return_settings": "B",  # //// Neoffice — the delay and the reasons of a return
	"stock_sources.delete_stock_source": "B",
	"stock_sources.save_product_stock_sources": "B",
	"stock_sources.save_stock_source": "B",
	"stock_sources.save_stock_switches": "B",
	"storefront_languages.add_storefront_language": "B",
	"storefront_languages.move_storefront_language": "B",
	"storefront_languages.remove_storefront_language": "B",
	"storefront_languages.set_default_storefront_language": "B",
	"storefront_languages.set_storefront_language_published": "B",
	"taxes.save_company_gst_address": "B",
	"taxes.save_tax_settings": "B",
	"theme.activate_theme": "B",
	"theme.delete_theme": "B",  # //// Neoffice — a made theme and its pages go; the card says it cannot be taken back
	"theme.save_theme_settings": "B",
	"theme_layout.discard": "B",
	"theme_layout.publish": "B",
	"theme_layout.save_thumbnail": "B",
	"translations.import_translations": "B",
	"translations.save_translations": "B",
	"variant_pricing.set_variant_prices": "B",
	"wholesale.add_wholesale_group": "B",  # //// Neoffice — the wholesale page
	"wholesale.remove_wholesale_group": "B",  # //// Neoffice — the wholesale page
	"wholesale.save_wholesale_group": "B",  # //// Neoffice — the wholesale page
	"wholesale.save_wholesale_settings": "B",  # //// Neoffice — the wholesale page
	"webhooks.create_webhook": "B",
	"swiss_post.save_label_size": "B",  # //// Neoffice — the settings of the labels
	"swiss_post.save_prices": "B",  # //// Neoffice — the settings of the labels
	"webhooks.delete_webhook": "B",
	"webhooks.replay": "B",
	"webhooks.retry_failed": "B",
	"webhooks.send_test": "B",
	# //// Neoffice — an order collected in store
	"neo_pickup.mark_pickup_ready": "B",
	"neo_pickup.resend_pickup_email": "B",
	"neo_pickup.undo_pickup_ready": "B",
	"webhooks.update_webhook": "B",
	# C: Nora prepares it and moves nothing: money, goods, a cancelled order, a deleted product. The merchant's own click does it, with his rights.
	"api_orders.cancel_order": "C",
	"refunds.create_order_refund": "C",
	"catalog.delete_product": "C",
	"fulfilment.record_payment": "C",
	# //// Neoffice — the goods and the money at the counter of the shop
	"neo_pickup.hand_over_pickup": "C",
	"neo_pickup.undo_pickup_handover": "C",
	# //// Neoffice — a gift card is money: giving, sending, changing or importing one is the merchant's own click.
	"gift_cards.check_gift_card_file": "C",
	"gift_cards.email_gift_card": "C",
	"gift_cards.forget_gift_card_file": "C",
	"gift_cards.give_gift_card": "C",
	"gift_cards.import_gift_cards": "C",
	"gift_cards.save_gift_card": "C",
	"gift_cards.set_gift_card_enabled": "C",
	# //// Neoffice — what a purchase earns and what a point is worth changes what every buyer pays.
	"loyalty.save_loyalty_settings": "C",
	# //// Neoffice — who may pay by what, at what surcharge and on which terms changes what every buyer pays: Nora prepares it, the click is the merchant's.
	"payments.save_payment_method_rules": "C",
	"neo_payment_order.save_payment_order": "C",
	"taxes.add_tax_rate": "C",  # a rate every buyer is then charged
	"settings.save_pay_at_pickup": "C",  # //// Neoffice — the same: an order collected in store, paid there
	# //// Neoffice — La Poste charges a label or a stamp, and a cancelled one is asked for again: the click is the merchant's.
	"swiss_post.cancel_label": "C",
	"swiss_post.make_label": "C",
	"returns.return_items": "C",
	# //// Neoffice — an answer leaves by email, a ticket writes to the person: Nora prepares them, the click is the merchant's.
	"questions.answer_question": "C",
	"questions.close_question": "C",
	"questions.make_ticket": "C",
	"questions.release_question": "C",
	"return_requests.answer_return_request": "C",  # //// Neoffice — it writes to the buyer
	# //// Neoffice — the sheet of a parcel: its label is asked of La Poste, and a parcel that came back is held in hand
	"return_sheets.forget_parcel_back": "C",
	"return_sheets.note_parcel_back": "C",
	"return_sheets.prepare_sheets": "C",
	# //// Neoffice — a business account asked for: a refusal writes to a person
	"account_requests.correct_account_request": "C",
	"account_requests.refuse_account_request": "C",
	# X: Nora never does it and never names it: secrets, payment and shipping integrations, a plugin's commands, a webhook's secret.
	# //// Neoffice — the whole code of a gift card, which pays for whoever holds it: read on screen, or on its sheet.
	"gift_cards.get_gift_card_sheet": "X",
	"gift_cards.read_gift_card_code": "X",
	# //// Neoffice — accepting a business account answers with the link that chooses its password.
	"account_requests.accept_account_request": "X",
	# //// Neoffice — these answer with the address of the Google feed, whose key is not to be repeated in a conversation.
	"google_feed.change_feed_key": "X",
	"google_feed.get_feed_report": "X",
	"google_feed.get_google_merchant": "X",
	"google_feed.save_google_merchant": "X",
	"payments.get_payment_integrations": "X",
	"payments.save_payment_integration": "X",
	"payments.test_payment_integration": "X",
	"plugins.run_command": "X",
	"plugins.run_record_action": "X",
	"shop_listings.add_products_to_shops": "B",  # //// Neoffice — several shops
	"shop_listings.remove_products_from_shops": "B",  # //// Neoffice — several shops
	"shop_listings.set_product_shops": "B",  # //// Neoffice — several shops
	"shop_notices.save_shop_notices": "B",  # //// Neoffice — where the shop reads its notices
	"shops.check_shop_domain": "B",  # //// Neoffice — several shops
	"shops.create_shop": "B",  # //// Neoffice — several shops
	"shops.save_shop": "B",  # //// Neoffice — several shops
	"shops.put_site_online": "B",  # //// Neoffice — several shops
	"takeover.start_takeover": "C",  # //// Neoffice — the webshop's shop becomes this one
	"shipping.get_shipping_integrations": "X",
	"shipping.save_shipping_integration": "X",
	# A phone says whose it is: upstream's phone app calls these for the person signed in on it.
	"mobile.register_device_token": "X",
	"mobile.unregister_device_token": "X",
	# The cards and the forms of the desk ask these: the dashboard's own reads say the same.
	"analytics_cards.addtocart_count": "X",
	"analytics_cards.ga4_activeusers_count": "X",
	"analytics_cards.ga4_addtocart_count": "X",
	"analytics_cards.ga4_begincheckout_count": "X",
	"analytics_cards.ga4_pageview_count": "X",
	"analytics_cards.ga4_purchase_count": "X",
	"analytics_cards.ga4_sessions_count": "X",
	"analytics_cards.ga4_viewitem_count": "X",
	"analytics_cards.get_facebook_summary": "X",
	"analytics_cards.get_ga4_summary": "X",
	"analytics_cards.initiatecheckout_count": "X",
	"analytics_cards.pageview_count": "X",
	"analytics_cards.purchase_count": "X",
	"analytics_cards.viewcontent_count": "X",
	"desk_forms.get_form_settings": "X",
	"desk_forms.get_stock_for_items": "X",
	# Closed in every shop here: an account is given in Neoffice, and no shop is linked to an outside service.
	"cloud.connect_frappe_cloud_store": "X",
	"cloud.connect_store": "X",
	"cloud.disconnect_store": "X",
	"cloud.get_connection": "X",
	"cloud.get_plan": "X",
	"cloud.send_code": "X",
	"cloud.verify_code": "X",
	"custom_plugins.create_custom_plugin": "X",
	"custom_plugins.delete_custom_plugin": "X",
	"custom_plugins.link_studio_app": "X",
	"custom_plugins.update_custom_plugin": "X",
	"settings.change_password": "X",
	"theme.install_store_theme": "X",
	"users.add_users": "X",
	"users.get_users": "X",
	"users.remove_users": "X",
	"users.resend_invite": "X",
	"users.retract_invite": "X",
	# //// Neoffice — the accounts of La Poste, with their secrets
	"swiss_post.check_account": "X",
	"swiss_post.get_card": "X",
	"swiss_post.save_account": "X",
	"swiss_post.save_return_licence": "X",
	"webhooks.reveal_secret": "X",
	"webhooks.rotate_secret": "X",
}


def package_dir() -> str:
	return os.path.dirname(os.path.abspath(__file__))


def module_files(root: str | None = None) -> dict[str, str]:
	"""module key -> path of its file under the package, the admin files by their stem."""
	root = root or package_dir()
	files = {}
	admin = os.path.join(root, "api", "admin")
	for name in sorted(os.listdir(admin)):
		if name.endswith(".py") and not name.startswith("_"):
			files[name[:-3]] = f"api/admin/{name}"
	return files


def _is_whitelisted_without_guest(node: ast.FunctionDef) -> bool:
	for decorator in node.decorator_list:
		target = decorator.func if isinstance(decorator, ast.Call) else decorator
		if getattr(target, "attr", getattr(target, "id", "")) != "whitelist":
			continue
		if isinstance(decorator, ast.Call):
			for keyword in decorator.keywords:
				if keyword.arg == "allow_guest":
					try:
						if ast.literal_eval(keyword.value):
							return False
					except ValueError:
						pass
		return True
	return False


def functions(root: str | None = None) -> dict[str, ast.FunctionDef]:
	"""'<module>.<method>' -> the function, for every whitelisted method of the dashboard that guests cannot call."""
	root = root or package_dir()
	found = {}
	kept = {f"{module}.{key.split('.', 1)[1]}": key for key, module in MOVED.items()}
	for key, rel in module_files(root).items():
		with open(os.path.join(root, rel), encoding="utf-8") as handle:
			tree = ast.parse(handle.read())
		for node in tree.body:
			if isinstance(node, ast.FunctionDef) and _is_whitelisted_without_guest(node):
				method_key = f"{key}.{node.name}"
				found[kept.get(method_key, method_key)] = node
	return found


def classify(method_key: str) -> str | None:
	"""L, A, B, C or X for '<module>.<method>'; None when nobody has placed it."""
	if method_key in CLASSES:
		return CLASSES[method_key]
	name = method_key.split(".", 1)[1]
	if name.startswith(READ_PREFIXES) or name in READ_NAMES:
		return "L"
	return None


def dotted_path(method_key: str, root: str | None = None) -> str:
	"""The path frappe.get_attr takes for '<module>.<method>'."""
	key, name = method_key.split(".", 1)
	rel = module_files(root)[MOVED.get(method_key, key)]
	return "commera." + rel[: -len(".py")].replace("/", ".") + "." + name


def _calls_a_write(node: ast.FunctionDef) -> list[str]:
	names = set()
	for child in ast.walk(node):
		if isinstance(child, ast.Call):
			target = child.func
			name = getattr(target, "attr", getattr(target, "id", ""))
			if name in WRITE_CALLS:
				names.add(name)
	return sorted(names)


def problems(root: str | None = None) -> list[str]:
	"""Everything that keeps the table from describing the code: empty when it does."""
	found = functions(root)
	out = []
	for key in sorted(found):
		cls = classify(key)
		if cls is None:
			out.append(f"{key}: no class (add it to CLASSES in commera/nora_classes.py)")
		elif cls == "L":
			writes = _calls_a_write(found[key])
			if writes:
				out.append(f"{key}: read by its name, but it calls {', '.join(writes)}")
	for key, cls in sorted(CLASSES.items()):
		if key not in found:
			out.append(f"{key}: classified {cls}, but no such whitelisted method")
		if cls not in ("A", "B", "C", "X"):
			out.append(f"{key}: class {cls!r} is not A, B, C or X")
	return out
