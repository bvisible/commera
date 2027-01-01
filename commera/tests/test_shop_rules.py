# //// Neoffice — added file (no upstream equivalent)
"""What the old shop kept in Webshop Settings for a visitor, a price, a closed shop and a list is the merchant's choice
in Commera Settings: read there (guest_gates.py), copied there at the switch (migration.py), kept where buyers meet it."""

from unittest.mock import patch

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.utils import add_days, cint, now_datetime, set_request
from frappe.utils.nestedset import get_root_of

from commera import guest_gates, hooks, neo_storefront_access
from commera.closure import OF_ALL
from commera.commera.doctype.commera_settings import commera_settings
from commera.customers import party as core
from commera.patches import drop_free_delivery_amount, show_the_attribute_filters_of_a_shop_taken_over
from commera.tests.guest_gate_support import (
	CUSTOMER,
	EVERYONE,
	NOBODY,
	SIGNED_IN,
	STAFF,
	VISITOR,
	GateCase,
	set_gate,
)
from commera.tests.test_delivery_audience import get_company
from commera.tests.test_localization import use_storefront_languages
from commera.tests.test_webshop_catalog_migration import MigrationCase
from commera.webshop_catalog import filter_layout, migration, storefront
from commera.webshop_catalog.fields import get_fields, install_fields


class TestPricesAreShownToWhoTheMerchantSays(GateCase):
	def test_a_shop_that_chose_nothing_shows_its_prices_to_everyone(self):
		for user in (VISITOR, CUSTOMER, STAFF):
			with self.subTest(user=user):
				self.as_user(user)
				self.assertFalse(guest_gates.hides_prices())
		self.assertFalse(guest_gates.hides_public_prices())

	def test_prices_shown_to_nobody_are_hidden_from_a_signed_in_customer_and_from_the_staff_too(self):
		set_gate(custom_prices_shown=NOBODY)
		for user in (VISITOR, CUSTOMER, STAFF):
			with self.subTest(user=user):
				self.as_user(user)
				self.assertTrue(guest_gates.hides_prices())
		self.assertTrue(guest_gates.hides_public_prices())

	def test_the_refusal_says_to_sign_in_only_where_that_shows_the_prices(self):
		for shown, user, words in (
			(SIGNED_IN, VISITOR, "Sign in to see the prices"),
			(NOBODY, VISITOR, "does not show its prices"),
			(NOBODY, CUSTOMER, "does not show its prices"),
		):
			with self.subTest(shown=shown, user=user):
				set_gate(custom_prices_shown=shown)
				self.as_user(user)
				with self.assertRaisesRegex(frappe.PermissionError, words):
					guest_gates.refuse("prices")

	def test_a_product_page_without_a_size_on_sale_is_asked_for_its_price_too(self):
		for shown, asked in ((NOBODY, True), (SIGNED_IN, False)):
			with self.subTest(shown=shown):
				set_gate(custom_prices_shown=shown)
				self.as_user(VISITOR)
				flags = storefront.get_product_flags([])
				self.assertTrue(flags["prices_hidden"])
				self.assertEqual(bool(flags.get("price_on_request")), asked)
				self.assertEqual("contact" in flags, asked)

	def test_a_text_page_says_to_sign_in_only_where_that_shows_the_prices(self):
		for shown, words in ((SIGNED_IN, "Sign in to see the price"), (NOBODY, "Price on request")):
			with self.subTest(shown=shown):
				set_gate(custom_prices_shown=shown)
				self.assertEqual(guest_gates.get_hidden_price_text(), words)

	def test_the_cart_of_a_shop_that_shows_no_price_is_closed_to_everyone(self):
		from commera.neo_storefront_access import get_buying_closure

		set_gate(custom_prices_shown=NOBODY)
		for user in (VISITOR, CUSTOMER):
			with self.subTest(user=user):
				self.as_user(user)
				self.assertEqual(get_buying_closure(), "prices")


class TestAClosedShopKeepsOpenWhatACustomerIsSentTo(GateCase):
	PAGES = (
		"account/invoices/pay",
		"account/orders/confirmation",
		"account/orders/detail",
		"account/orders/gift-card",
		"account/quotes/detail",
		"thank-you",
		"track-order",
		"twint-pay",
	)

	def get_closure_at(self, page: str):
		self.as_user(VISITOR)
		set_request(method="GET", path=f"/{page}")
		return neo_storefront_access.get_page_closure(page)

	def test_the_app_declares_the_pages_a_payment_and_an_e_mail_send_a_customer_to(self):
		"""Read by our fork of Frappe 15 while the website itself is in maintenance."""
		self.assertEqual(sorted(hooks.website_maintenance_open_routes), sorted(self.PAGES))

	def test_a_visitor_back_from_a_payment_or_with_an_order_link_meets_the_page(self):
		set_gate(custom_maintenance=1)
		for page in (*self.PAGES, "account/orders/detail/SAL-ORD-1", "account/orders", "account/address"):
			with self.subTest(page=page):
				self.assertIsNone(self.get_closure_at(page))

	def test_the_pages_that_sell_meet_the_closed_page_however_they_are_typed(self):
		use_storefront_languages(self, "en", published=("en", "de"))
		set_gate(custom_maintenance=1)
		for page in (
			"products",
			"products/a-shirt",
			"de/products",
			"cart",
			"CART",
			"products.html",
			"account/wishlist",
		):
			with self.subTest(page=page):
				self.assertEqual(self.get_closure_at(page), "closed")

	def test_the_team_always_sees_its_closed_shop(self):
		set_gate(custom_maintenance=1)
		self.as_user("Administrator")
		self.assertIsNone(neo_storefront_access.get_closure())


class TestTheShopsOwnCustomerGroup(GateCase):
	def make_group(self, name: str, is_group: int = 0) -> str:
		if not frappe.db.exists("Customer Group", name):
			frappe.get_doc(
				{
					"doctype": "Customer Group",
					"customer_group_name": name,
					"parent_customer_group": get_root_of("Customer Group"),
					"is_group": is_group,
				}
			).insert(ignore_permissions=True)
			self.addCleanup(frappe.delete_doc, "Customer Group", name, force=True)
		return name

	def choose(self, group):
		frappe.db.set_single_value("Commera Settings", "custom_default_customer_group", group)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def test_a_new_customer_takes_the_group_the_merchant_chose(self):
		self.addCleanup(self.choose, None)
		self.choose(self.make_group("Shop Rules Retail"))
		self.assertEqual(core.get_default_customer_group(), "Shop Rules Retail")

	def test_a_group_that_cannot_hold_a_customer_or_is_gone_falls_back_to_the_selling_settings(self):
		self.addCleanup(self.choose, None)
		self.choose(None)
		fallback = core.get_default_customer_group()
		for chosen in (self.make_group("Shop Rules Branch", is_group=1), "Never Existed"):
			with self.subTest(chosen=chosen):
				self.choose(chosen)
				self.assertEqual(core.get_default_customer_group(), fallback)


class TestTheFreeDeliverySumHasOnePlace(GateCase):
	"""The delivery rules say from which sum a delivery is free (shipping/free_delivery.py): no setting repeats it."""

	FIELD = drop_free_delivery_amount.FIELD

	def test_no_part_of_the_shop_brings_the_setting_back(self):
		names = {field["fieldname"] for rows in get_fields().values() for field in rows}
		self.assertNotIn(self.FIELD, names)

	def test_a_site_that_received_the_setting_loses_it_with_its_amount(self):
		self.addCleanup(drop_free_delivery_amount.execute)
		create_custom_fields(
			{"Commera Settings": [{"fieldname": self.FIELD, "fieldtype": "Currency", "label": "ZZ Free"}]}
		)
		frappe.db.set_single_value("Commera Settings", self.FIELD, 100)

		drop_free_delivery_amount.execute()

		self.assertFalse(frappe.get_meta("Commera Settings").has_field(self.FIELD))
		self.assertNotIn(self.FIELD, frappe.db.get_singles_dict("Commera Settings"))
		drop_free_delivery_amount.execute()  # safe to run again


class TestTheRulesHaveTheirFields(GateCase):
	def test_every_choice_is_a_field_of_the_commera_settings(self):
		meta = frappe.get_meta("Commera Settings")
		for fieldname in (
			guest_gates.LOGIN_REQUIRED,
			guest_gates.PRICES_SHOWN,
			guest_gates.QUOTE_MODE,
			*OF_ALL,
			"custom_default_sort",
			"custom_hide_currency_symbol",
			"custom_default_customer_group",
		):
			with self.subTest(fieldname=fieldname):
				self.assertTrue(meta.has_field(fieldname))

	def test_the_prices_choice_offers_the_three_audiences_and_starts_on_everyone(self):
		field = frappe.get_meta("Commera Settings").get_field(guest_gates.PRICES_SHOWN)
		self.assertEqual(field.options.split("\n"), list(guest_gates.PRICES_OPTIONS))
		self.assertEqual(field.default, EVERYONE)
		self.assertIn(SIGNED_IN, field.options)

	def test_a_shop_without_a_payment_method_can_still_set_its_rules(self):
		settings = frappe.get_doc("Commera Settings")
		settings.cod_enabled = 0
		with (
			patch.object(commera_settings, "get_available_payment_modes", return_value=[]),
			patch.object(settings, "has_value_changed", side_effect=lambda field: field in changed),
		):
			changed = set()
			settings.validate_a_payment_method_is_available()
			changed = {"cod_enabled"}
			self.assertRaises(frappe.ValidationError, settings.validate_a_payment_method_is_available)

	def test_installing_the_fields_twice_changes_nothing(self):
		install_fields("shop_rules")
		install_fields("shop_rules")
		self.assertEqual(
			frappe.db.count(
				"Custom Field", {"dt": "Commera Settings", "fieldname": guest_gates.PRICES_SHOWN}
			),
			1,
		)


class TestTheOldRulesAreCopiedAtTheSwitch(MigrationCase):
	"""The old shop's choices for a visitor, a price, a closed shop and a list, read in Webshop Settings, are written
	in Commera Settings where Commera has none, said in the journal, and undone with it."""

	RULES = (
		"allow_guest_checkout",
		guest_gates.LOGIN_REQUIRED,
		guest_gates.PRICES_SHOWN,
		guest_gates.QUOTE_MODE,
		*OF_ALL,
		"custom_default_sort",
		"custom_hide_currency_symbol",
		"custom_default_customer_group",
		filter_layout.FIELD,
		filter_layout.FILTERS_FIELD,
	)

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		install_fields("shop_rules")

	def setUp(self):
		super().setUp()
		self.leaf = frappe.db.get_value("Warehouse", {"is_group": 0}, "name")
		self.addCleanup(frappe.db.set_default, guest_gates.PURCHASE_OFF, None)
		for fieldname in (*self.RULES, "sale_price_list", "default_price_list", "ecommerce_warehouse"):
			frappe.db.set_single_value("Commera Settings", fieldname, None)
		frappe.db.set_single_value("Commera Settings", "allow_guest_checkout", 1)
		# What an old shop has switched off, so that each test sets what it reads.
		self.set_old(
			enabled=0,
			enable_checkout=0,
			enable_guest_cart=1,
			show_price=1,
			hide_price_for_guest=0,
			login_required_to_view_products=0,
			maintenance_webshop=0,
			maintenance_website=0,
			redirect_to_login=0,
			allow_system_users_during_maintenance=1,
			default_customer_group=None,
			free_shipping_from=0,
			hide_currency_symbol_in_shop="",
			default_product_sort="",
			enable_field_filters=1,
			enable_attribute_filters=1,
			enable_tag_filters=1,
			enable_price_filter=1,
			enable_stock_filter=1,
			filters_in_drawer=0,
			guest_customer=None,
		)
		self.publish(self.plain, website_warehouse=self.leaf)

	def set_old(self, **values):
		for fieldname, value in values.items():
			frappe.db.set_single_value("Webshop Settings", fieldname, value)
		frappe.clear_document_cache("Webshop Settings", "Webshop Settings")

	def get_rule(self, fieldname):
		return frappe.db.get_single_value("Commera Settings", fieldname)

	def forget(self, fieldname):
		frappe.db.set_single_value("Commera Settings", fieldname, None)

	def test_the_whitelist_of_the_old_settings_carries_the_cart_switch_and_the_checkout_switch(self):
		webshop = migration.get_webshop_settings()
		for fieldname in ("enabled", "enable_checkout", "enable_guest_cart", "show_price"):
			self.assertIn(fieldname, webshop)

	def test_a_guest_purchase_a_group_a_symbol_and_a_sort_are_copied(self):
		group = frappe.db.get_value("Customer Group", {"is_group": 0})
		self.set_old(
			enable_guest_cart=1,
			default_customer_group=group,
			hide_currency_symbol_in_shop="Yes",
			default_product_sort="price_low_to_high",
		)

		self.run_migration("settings")

		self.assertEqual(cint(self.get_rule("allow_guest_checkout")), 1)
		self.assertEqual(self.get_rule("custom_default_customer_group"), group)
		self.assertEqual(self.get_rule("custom_hide_currency_symbol"), "Yes")
		self.assertEqual(self.get_rule("custom_default_sort"), "Price, low to high")

	def test_prices_hidden_from_everyone_and_prices_hidden_from_visitors_are_told_apart(self):
		cases = (
			({"show_price": 0, "hide_price_for_guest": 0}, NOBODY),
			({"show_price": 0, "hide_price_for_guest": 1}, NOBODY),
			({"show_price": 1, "hide_price_for_guest": 1}, SIGNED_IN),
		)
		for old, chosen in cases:
			with self.subTest(old=old):
				self.forget(guest_gates.PRICES_SHOWN)
				self.set_old(**old)
				migration.save_journal({})

				self.run_migration("settings")

				self.assertEqual(self.get_rule(guest_gates.PRICES_SHOWN), chosen)
		self.forget(guest_gates.PRICES_SHOWN)
		self.set_old(show_price=1, hide_price_for_guest=0)
		self.run_migration("settings")
		self.assertFalse(self.get_rule(guest_gates.PRICES_SHOWN) or None)

	def test_a_cart_on_with_its_checkout_off_becomes_the_quote_mode(self):
		self.set_old(enabled=1, enable_checkout=0)
		self.run_migration("settings")
		self.assertEqual(cint(self.get_rule(guest_gates.QUOTE_MODE)), 1)

		self.forget(guest_gates.QUOTE_MODE)
		self.set_old(enabled=0, enable_checkout=0)
		self.run_migration("settings")
		self.assertEqual(cint(self.get_rule(guest_gates.QUOTE_MODE)), 0)

	def test_a_closed_shop_and_a_maintenance_are_copied_with_their_words_and_choices(self):
		ends = add_days(now_datetime(), 2)
		self.set_old(
			login_required_to_view_products=1,
			maintenance_website=1,
			maintenance_message="Counting the stock.",
			maintenance_end_time=ends,
		)

		self.run_migration("settings")

		self.assertEqual(cint(self.get_rule(guest_gates.LOGIN_REQUIRED)), 1)
		self.assertEqual(cint(self.get_rule(OF_ALL[0])), 1)
		self.assertEqual(self.get_rule(OF_ALL[1]), "Counting the stock.")
		self.assertTrue(self.get_rule(OF_ALL[2]))

	def test_an_old_shop_that_asked_its_guests_to_sign_in_stays_so_and_the_rollback_opens_it_again(self):
		self.set_old(enable_guest_cart=0)

		report = self.run_migration("settings")

		self.assertEqual(cint(self.get_rule("allow_guest_checkout")), 0)
		self.assertEqual(report["settings"]["set"]["allow_guest_checkout"], 0)
		migration.rollback(["settings"])
		self.assertEqual(cint(self.get_rule("allow_guest_checkout")), 1)

	def test_a_switch_the_old_shop_never_saved_carries_nothing(self):
		frappe.db.sql(
			"delete from `tabSingles` where doctype = 'Webshop Settings' and field in"
			" ('show_price', 'enable_guest_cart', 'enable_price_filter', 'enable_field_filters',"
			" 'enable_attribute_filters', 'enable_tag_filters', 'enable_stock_filter')"
		)

		self.run_migration("settings")

		self.assertFalse(self.get_rule(guest_gates.PRICES_SHOWN))
		self.assertFalse(self.get_rule(filter_layout.FILTERS_FIELD))
		self.assertEqual(cint(self.get_rule("allow_guest_checkout")), 1)

	@patch.object(migration, "get_old_filter_words", new=list)  # an old shop with no filter of its own
	def test_the_filters_the_old_lists_hid_are_not_shown_and_a_drawer_stays_a_drawer(self):
		self.set_old(enable_price_filter=0, enable_tag_filters=0, filters_in_drawer=1)

		self.run_migration("settings")

		shown = self.get_rule(filter_layout.FILTERS_FIELD).split("\n")
		self.assertEqual(shown, [name for name in filter_layout.ALL_FILTERS if name not in ("price", "tags")])
		self.assertEqual(self.get_rule(filter_layout.FIELD), "Filters in a drawer")

	@patch.object(migration, "get_old_filter_words", new=list)  # an old shop with no filter of its own
	def test_lists_that_hid_nothing_leave_the_choice_of_filters_empty(self):
		self.run_migration("settings")
		self.assertFalse(self.get_rule(filter_layout.FILTERS_FIELD))
		self.assertFalse(self.get_rule(filter_layout.FIELD))

	@patch.object(migration, "get_old_filter_words", new=list)
	def test_the_attribute_switch_off_from_the_start_hides_no_filter(self):
		self.set_old(enable_attribute_filters=0)
		self.run_migration("settings")
		self.assertFalse(self.get_rule(filter_layout.FILTERS_FIELD))

		migration.rollback(["settings"])
		self.set_old(enable_price_filter=0)
		self.run_migration("settings")
		shown = self.get_rule(filter_layout.FILTERS_FIELD).split("\n")
		self.assertEqual(shown, [name for name in filter_layout.ALL_FILTERS if name != "price"])

	def test_the_attributes_the_old_shop_chose_are_kept_as_listed(self):
		self.set_old(enable_attribute_filters=0, enable_field_filters=0)
		attribute = self.make_attribute("ZZ Width")
		with patch.object(migration, "get_old_attributes", return_value=[frappe._dict(attribute=attribute)]):
			self.run_migration("settings")
		shown = self.get_rule(filter_layout.FILTERS_FIELD).split("\n")
		self.assertEqual(shown[-1], attribute)
		self.assertFalse({"sizes", "colors"}.intersection(shown))

	@patch.object(migration, "get_old_filter_words", new=list)
	def test_a_shop_taken_over_without_them_gets_its_attribute_filters_once(self):
		field = filter_layout.FILTERS_FIELD
		self.set_old(enable_attribute_filters=0)
		self.run_migration("settings")
		journal = migration.get_journal()
		journal["settings"][field] = None
		migration.save_journal(journal)
		hidden = [name for name in filter_layout.ALL_FILTERS if name not in ("sizes", "colors")]
		cases = (
			("\n".join(hidden), ""),  # what that run wrote: every filter is back
			("price\nbrands", "price\nbrands"),  # a list the merchant made
			("", ""),
		)
		for said, expected in cases:
			with self.subTest(said=said):
				frappe.db.set_single_value("Commera Settings", field, said)
				show_the_attribute_filters_of_a_shop_taken_over.execute()
				self.assertEqual(self.get_rule(field) or "", expected)

	@patch.object(migration, "get_old_filter_words", new=list)
	def test_attribute_filters_the_merchant_took_off_himself_stay_off(self):
		"""The old shop showed them, so its takeover did too: their absence is the merchant's."""
		field = filter_layout.FILTERS_FIELD
		self.set_old(enable_attribute_filters=1, enable_stock_filter=0)
		self.run_migration("settings")
		names = [name for name in self.get_rule(field).split("\n") if name not in ("sizes", "colors")]
		frappe.db.set_single_value("Commera Settings", field, "\n".join(names))

		show_the_attribute_filters_of_a_shop_taken_over.execute()

		self.assertEqual(self.get_rule(field), "\n".join(names))

	def test_what_commera_cannot_hold_is_said_in_the_report(self):
		self.set_old(
			guest_customer="Walk-in",
			default_product_sort="relevance",
			enable_field_filters=0,
			enable_attribute_filters=0,
		)

		report = self.run_migration("settings")

		self.assertEqual(
			report["settings"]["not_carried"],
			{"guest_customer": "Walk-in", "default_product_sort": "relevance"},
		)

	def test_a_rule_the_merchant_already_set_in_commera_is_kept(self):
		frappe.db.set_single_value("Commera Settings", "custom_default_sort", "Price, high to low")
		self.set_old(default_product_sort="price_low_to_high")

		self.run_migration("settings")

		self.assertEqual(self.get_rule("custom_default_sort"), "Price, high to low")

	def test_a_free_delivery_the_old_pages_promised_and_no_rule_gives_is_said_in_the_report(self):
		self.set_old(free_shipping_from=100)
		free_delivery = migration.free_delivery
		# The start of a rule is a sum before tax; the old page printed what a shopper pays.
		for start, tax_included, said in (
			(None, True, 100),
			(150, False, 100),
			(100, False, None),
			(100, True, 100),
			(92.51, True, None),
		):
			with (
				self.subTest(start=start, tax_included=tax_included),
				patch.object(migration, "get_store_company", return_value=get_company()),
				patch.object(free_delivery, "get_store_company", return_value=get_company()),
				patch.object(free_delivery, "get_lowest_start", return_value=start),
				patch.object(free_delivery, "get_shop_ratio", return_value=1.081 if tax_included else 1.0),
			):
				report = self.run_migration("shipping")["shipping"]
				self.assertEqual(report.get("not_carried"), {"free_shipping_from": said} if said else None)

	def test_undoing_the_step_puts_every_rule_back(self):
		self.set_old(
			show_price=0,
			login_required_to_view_products=1,
			enable_guest_cart=0,
		)
		self.run_migration("settings")
		self.assertEqual(self.get_rule(guest_gates.PRICES_SHOWN), NOBODY)

		migration.rollback(["settings"])

		for fieldname in (
			guest_gates.PRICES_SHOWN,
			guest_gates.LOGIN_REQUIRED,
		):
			with self.subTest(fieldname=fieldname):
				self.assertFalse(self.get_rule(fieldname))

	def test_a_shop_whose_purchase_was_off_keeps_its_catalogue_for_real(self):
		# The settings that were read stood in a dict the test patched: here the real read decides.
		self.addCleanup(frappe.db.set_default, guest_gates.PURCHASE_OFF, None)
		frappe.db.set_default(guest_gates.PURCHASE_OFF, None)
		self.set_old(enabled=0)

		self.run_migration("settings")

		self.assertEqual(cint(frappe.db.get_default(guest_gates.PURCHASE_OFF)), 1)


class TestTheAudienceMeasureOfTheSiteIsCopied(MigrationCase):
	def setUp(self):
		super().setUp()
		self.settings = frappe.get_doc("Analytics Settings")
		self.settings.update({"enable_ga4": 0, "ga4_measurement_id": None})
		self.settings.set("custom_tracking_scripts", [])
		self.settings.save(ignore_permissions=True)
		self.website = frappe.get_doc("Website Settings")
		self.addCleanup(
			lambda: frappe.db.set_single_value(
				"Website Settings", {"google_analytics_id": None, "head_html": None}
			)
		)

	def set_site(self, **values):
		frappe.db.set_single_value("Website Settings", values)
		frappe.clear_document_cache("Website Settings", "Website Settings")

	def test_the_measurement_id_and_the_head_code_of_the_site_reach_the_pages_of_the_shop(self):
		self.set_site(google_analytics_id="G-ABCDE12345", head_html="<script>/* tracker */</script>")

		report = migration.copy_analytics({})

		settings = frappe.get_doc("Analytics Settings")
		self.assertEqual((cint(settings.enable_ga4), settings.ga4_measurement_id), (1, "G-ABCDE12345"))
		self.assertEqual(
			[row.script for row in settings.custom_tracking_scripts], ["<script>/* tracker */</script>"]
		)
		self.assertEqual(report, {"ga4_measurement_id": "G-ABCDE12345", "head_code": 1})

	def test_a_second_pass_adds_nothing_and_an_id_Commera_has_is_kept(self):
		self.set_site(google_analytics_id="G-ABCDE12345", head_html="<script>/* tracker */</script>")
		migration.copy_analytics({})
		self.set_site(google_analytics_id="G-OTHER00000")

		migration.copy_analytics({})

		settings = frappe.get_doc("Analytics Settings")
		self.assertEqual(settings.ga4_measurement_id, "G-ABCDE12345")
		self.assertEqual(len(settings.custom_tracking_scripts), 1)

	def test_an_old_universal_analytics_id_is_said_and_not_copied(self):
		self.set_site(google_analytics_id="UA-1234-1")

		report = migration.copy_analytics({})

		self.assertEqual(report, {"not_carried": "UA-1234-1"})
		self.assertFalse(frappe.get_doc("Analytics Settings").ga4_measurement_id)

	def test_undoing_takes_the_copied_id_and_code_back(self):
		self.set_site(google_analytics_id="G-ABCDE12345", head_html="<script>/* tracker */</script>")
		journal = {}
		migration.copy_analytics(journal)

		migration.undo_settings(journal)

		settings = frappe.get_doc("Analytics Settings")
		self.assertFalse(settings.ga4_measurement_id)
		self.assertEqual(len(settings.custom_tracking_scripts), 0)
