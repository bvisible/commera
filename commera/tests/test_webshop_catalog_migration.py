# //// Neoffice — added file (no upstream equivalent)

# Not named test_webshop_migration.py: upstream has a test of that name for its own webshop_migration.py
# (switching the webshop off, importing its data); this file tests our M1-M5 (webshop_catalog/migration.py).

# M1 to M5 of the webshop migration: settings, draft products, categories, page data, publication.
# Idempotent and reversible; the Items and stock never move, nor a price but a gift card's.

from unittest.mock import patch

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.utils import set_request
from frappe.utils.data import cint
from frappe.website.serve import get_response
from frappe.website.utils import cleanup_page_name

from commera import guest_gates, merchant_feed_rules, old_addresses, webshop_migration
from commera.commera_ecommerce.doctype.commera_menu.commera_menu import delete_subtree  # //// Neoffice
from commera.patches import copy_the_google_feed_of_the_webshop
from commera.tests import test_payment_hooks as hooks  # //// Neoffice
from commera.tests import webshop_stand_ins
from commera.tests.test_loyalty_points import ensure_program  # //// Neoffice
from commera.tests.test_webshop_preflight import PreflightTestCase
from commera.webshop_catalog import migration, payment_methods
from commera.webshop_catalog.fields import install_fields

EMPTY_EDITOR = '<div class="ql-editor read-mode"><p><br></p></div>'


class MigrationCase(PreflightTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.created_stand_ins = webshop_stand_ins.ensure()
		install_fields()
		create_custom_fields(
			{
				# The webshop brings this field to Item; a bench without it gets a stand-in.
				"Item": [
					{
						"fieldname": "website_specifications",
						"fieldtype": "Table",
						"options": "Item Website Specification",
						"label": "Website Specifications",
						"insert_after": "description",
					}
				],
				"Item Group": [
					{"fieldname": "show_in_website", "fieldtype": "Check", "label": "Show In Website"},
					{"fieldname": "weightage", "fieldtype": "Int", "label": "Weightage"},
					{"fieldname": "route", "fieldtype": "Data", "label": "Route"},
				],
			}
		)
		frappe.db.commit()

	@classmethod
	def tearDownClass(cls):
		super().tearDownClass()
		webshop_stand_ins.drop(cls.created_stand_ins)

	def setUp(self):
		super().setUp()
		patcher = patch.object(frappe.db, "commit")
		patcher.start()
		self.addCleanup(patcher.stop)
		# The stand-ins stand for an old shop whose app a bench may not carry (CI): it counts as installed.
		installed = patch("commera.listed_addresses.is_webshop_installed", return_value=True)
		installed.start()
		self.addCleanup(installed.stop)
		# The payments step has its own tests: here it must not carry the old payment rows a site really has.
		no_payments = patch.object(payment_methods, "get_old_rows", return_value=[])
		no_payments.start()
		self.addCleanup(no_payments.stop)
		# A site that was really moved holds the journal of that run, and a rollback undoes the whole journal: a test
		# starts from a site never moved, so its rollback undoes what the test made and nothing of the real run.
		if migration.has_journal_field():
			frappe.db.set_single_value("Commera Settings", migration.JOURNAL_FIELD, None)
		frappe.local.lang = "en"
		self.template, self.variants = self.make_template()
		self.plain = self.make_priced_plain_item()

	def publish(self, *item_codes, **fields):
		for item_code in item_codes:
			self.make_website_item(item_code, published=1, **fields)

	def hide_the_other_gift_cards(self):
		"""A shop really run has a gift card of its own, which the settings step sets up with a price: a test that
		counts prices or reads the card sees only its own."""
		frappe.db.set_value("Website Item", {"is_gift_card": 1, "published": 1}, "published", 0)

	def set_gift_card_amounts(self, *amounts):
		"""The amounts the old shop offered: rows of its settings where the doctype is a child table (the real
		webshop), one document each where a bench carries a stand-in."""
		if frappe.get_meta("Gift Card Amount").istable:
			webshop = frappe.get_doc("Webshop Settings")
			webshop.set("gift_card_amounts", [{"amount": amount} for amount in amounts])
			webshop.save()
			return
		frappe.db.delete("Gift Card Amount")
		for amount in amounts:
			frappe.get_doc({"doctype": "Gift Card Amount", "amount": amount}).insert(ignore_permissions=True)

	def give_the_old_shop_a_gift_card(self, priced=True) -> str:
		"""The only gift card the old shop offers, for 50 and 100, and Commera without one."""
		card = self.make_priced_plain_item()
		if not priced:
			frappe.db.delete("Item Price", {"item_code": card})
		self.hide_the_other_gift_cards()
		self.publish(card, is_gift_card=1)
		self.set_gift_card_amounts(100, 50)
		webshop = frappe.get_doc("Webshop Settings")
		webshop.update({"enable_custom_amount": 1, "number_of_valid_months": 12})
		webshop.save()
		for fieldname in ("gift_card_item", "amounts", "allow_custom_amount", "valid_months"):
			frappe.db.set_single_value("Commera Gift Card Settings", fieldname, None)
		return card

	def run_migration(self, *steps):
		return migration.run(steps or None)

	def get_pages(self, product):
		return frappe.get_all(
			"Style Attribute Variant",
			filters={"item_style": product},
			fields=["name", "is_published", "route"],
		)

	def get_sizes(self, page):
		return frappe.get_all("Color Size Item", filters={"parent": page}, pluck="item_code")

	def count(self, doctype, **filters):
		return frappe.db.count(doctype, filters)


class TestASiteWithoutTheWebshop(MigrationCase):
	def test_a_site_without_the_webshop_has_nothing_to_migrate(self):
		with patch.object(migration.preflight, "is_webshop_installed", return_value=False):
			with self.assertRaises(frappe.ValidationError):
				migration.run()


class TestSettings(MigrationCase):
	def setUp(self):
		super().setUp()
		# What the step copies is emptied on both sides: a site really moved holds it already on Commera's side, and
		# a setting already made is never changed.
		for fieldname in (
			"sale_price_list",
			"default_price_list",
			"ecommerce_warehouse",
			"custom_delivery_delay",
			"custom_return_days",
			"custom_promise_note",
			"search_supplier_references",
		):
			frappe.db.set_single_value("Commera Settings", fieldname, None)
		frappe.db.delete(
			"Commera Trust Item", {"parent": "Commera Settings", "parenttype": "Commera Settings"}
		)
		self.leaf = frappe.db.get_value("Warehouse", {"is_group": 0}, "name")
		webshop = frappe.get_doc("Webshop Settings")
		webshop.price_list = self.sale_price_list
		webshop.compare_at_price_list = self.default_price_list
		# What else the settings step copies, emptied: each test sets what it reads.
		for fieldname in (
			"delivery_delay",
			"return_days",
			"promise_note",
			"slideshow",
			"allow_items_not_in_stock",
			"enable_infinite_scroll",
			"enable_stock_filter",
			"stock_filter_default_checked",
			"products_per_page",
			"search_supplier_references",
		):
			webshop.set(fieldname, None)
		webshop.set("trust_items", [])
		webshop.save()
		self.publish(self.plain, website_warehouse=self.leaf)

	def get_setting(self, fieldname):
		return frappe.db.get_single_value("Commera Settings", fieldname)

	def set_list_options(self, **values):
		for fieldname in ("custom_in_stock_by_default", "custom_infinite_scroll"):
			frappe.db.set_single_value("Commera Settings", fieldname, 0)
		frappe.db.set_single_value("Commera Settings", "products_per_page", "24")
		webshop = frappe.get_doc("Webshop Settings")
		webshop.update(values)
		webshop.save()

	def test_the_old_shop_s_way_of_listing_comes_over_and_a_rollback_undoes_it(self):
		self.set_list_options(
			enable_infinite_scroll=1,
			enable_stock_filter=1,
			stock_filter_default_checked=1,
			products_per_page=6,
		)

		self.run_migration("settings")

		self.assertEqual(cint(self.get_setting("custom_infinite_scroll")), 1)
		self.assertEqual(cint(self.get_setting("custom_in_stock_by_default")), 1)
		self.assertEqual(cint(self.get_setting("products_per_page")), 12)

		migration.rollback(["settings"])

		self.assertEqual(cint(self.get_setting("custom_infinite_scroll")), 0)
		self.assertEqual(cint(self.get_setting("products_per_page")), 24)

	def test_a_stock_box_the_old_shop_never_showed_hides_nothing(self):
		self.set_list_options(stock_filter_default_checked=1)

		self.run_migration("settings")

		self.assertEqual(cint(self.get_setting("custom_in_stock_by_default")), 0)
		self.assertEqual(cint(self.get_setting("products_per_page")), 24)

	def test_the_shop_that_was_open_stays_open_and_a_rollback_closes_it_again(self):
		# Commera starts private: visitors would get 503 on the home page, the products and the cart
		frappe.db.set_single_value("Commera Settings", "storefront_published", 0)

		self.run_migration("settings")
		self.assertTrue(self.get_setting("storefront_published"))

		migration.rollback(["settings"])
		self.assertFalse(self.get_setting("storefront_published"))

	def test_a_shop_with_nothing_on_show_is_not_opened(self):
		frappe.db.set_single_value("Commera Settings", "storefront_published", 0)
		frappe.db.set_value("Website Item", {"published": 1}, "published", 0)

		self.run_migration("settings")

		self.assertFalse(self.get_setting("storefront_published"))

	def test_a_shop_kept_from_visitors_opens_with_the_rule_that_keeps_them_out(self):
		# a members-only or under-maintenance shop must not become public at the switch, nor closed to its customers
		install_fields("shop_rules")
		for closed, rule in (
			("login_required_to_view_products", guest_gates.LOGIN_REQUIRED),
			("maintenance_webshop", guest_gates.MAINTENANCE),
		):
			with self.subTest(closed):
				frappe.db.set_single_value("Commera Settings", "storefront_published", 0)
				frappe.db.set_single_value("Commera Settings", rule, 0)
				frappe.db.set_single_value("Webshop Settings", closed, 1)

				self.run_migration("settings")

				self.assertTrue(self.get_setting("storefront_published"))
				self.assertTrue(self.get_setting(rule))
				frappe.db.set_single_value("Webshop Settings", closed, 0)
				frappe.db.set_single_value("Commera Settings", rule, 0)

	def test_a_shop_whose_rule_commera_cannot_hold_yet_is_not_opened(self):
		meta = frappe.get_meta("Commera Settings")
		with patch.object(type(meta), "has_field", lambda self, field: False):
			self.assertFalse(migration.keeps_the_old_doors({"login_required_to_view_products": 1}))
			self.assertFalse(migration.keeps_the_old_doors({"maintenance_webshop": "1"}))
			self.assertTrue(migration.keeps_the_old_doors({"maintenance_webshop": "0"}))

	def test_the_price_a_gift_card_needed_goes_with_the_rollback(self):
		card = self.give_the_old_shop_a_gift_card(priced=False)
		self.set_price(
			card, 7
		)  # a price in another list is the shop's own: the card still has none to sell by

		report = self.run_migration("settings")

		# The shop sells only what has a price: the card gets one at its smallest amount, said in the report.
		self.assertEqual(self.count("Item Price", item_code=card, price_list=self.sale_price_list), 1)
		self.assertEqual(report["settings"]["set"]["gift_card_price"], 50)

		rolled_back = migration.rollback(["settings"])

		self.assertEqual(rolled_back["settings"]["removed_prices"], 1)
		self.assertEqual(frappe.get_all("Item Price", {"item_code": card}, pluck="price_list_rate"), [7])

	def test_a_price_the_card_already_had_is_never_taken_back(self):
		card = self.give_the_old_shop_a_gift_card()

		report = self.run_migration("settings")
		migration.rollback(["settings"])

		self.assertNotIn("gift_card_price", report["settings"]["set"])
		filters = {"item_code": card, "price_list": self.sale_price_list}
		self.assertEqual(frappe.db.get_value("Item Price", filters, "price_list_rate"), 25)

	def test_the_gift_card_of_the_old_shop_is_set_up_and_undone(self):
		card = self.give_the_old_shop_a_gift_card()

		self.run_migration("settings")

		self.assertEqual(self.get_card_settings(), [card, "50,100", 1, 12])

		migration.rollback(["settings"])

		self.assertEqual(self.get_card_settings(), [None, None, 0, 0])

	def test_the_loyalty_points_of_the_old_shop_are_offered_and_undone(self):
		program = self.make_a_program()
		frappe.db.set_single_value("Commera Loyalty Settings", "enabled", 0)
		frappe.db.set_single_value("Commera Loyalty Settings", "loyalty_program", None)
		frappe.db.set_single_value("Commera Loyalty Settings", "show_to_guests", 0)
		webshop = frappe.get_doc("Webshop Settings")
		webshop.update(
			{"enable_loyalty_points": 1, "loyalty_program": program, "show_loyalty_points_for_guests": 1}
		)
		webshop.save()

		self.run_migration("settings")

		self.assertEqual(self.get_loyalty_settings(), [1, program, 1])

		migration.rollback(["settings"])

		self.assertEqual(self.get_loyalty_settings(), [0, None, 0])

	def test_points_the_old_shop_did_not_offer_stay_off(self):
		program = self.make_a_program()
		frappe.db.set_single_value("Commera Loyalty Settings", "enabled", 0)
		webshop = frappe.get_doc("Webshop Settings")
		webshop.update({"enable_loyalty_points": 0, "loyalty_program": program})
		webshop.save()

		self.run_migration("settings")

		self.assertEqual(self.get_loyalty_settings()[0], 0)

	def make_a_program(self) -> str:
		"""The loyalty program the old shop offered. The CI's setup makes the company the test helper builds it for;
		a site really run has its own companies, and the program is made for one of them."""
		candidates = (hooks.COMPANY, frappe.defaults.get_global_default("company"))
		company = next((name for name in candidates if name and frappe.db.exists("Company", name)), None)
		company = company or frappe.db.get_value(
			"Account", {"root_type": "Expense", "is_group": 1}, "company"
		)
		with patch.object(hooks, "COMPANY", company):
			return ensure_program()

	def get_loyalty_settings(self) -> list:
		settings = frappe.get_doc("Commera Loyalty Settings")
		return [cint(settings.enabled), settings.loyalty_program or None, cint(settings.show_to_guests)]

	def get_card_settings(self) -> list:
		settings = frappe.get_doc("Commera Gift Card Settings")
		values = [settings.gift_card_item or None, settings.amounts or None]
		return [*values, cint(settings.allow_custom_amount), cint(settings.valid_months)]

	def test_empty_settings_are_filled_from_the_webshop(self):
		report = self.run_migration("settings")

		self.assertEqual(self.get_setting("sale_price_list"), self.sale_price_list)
		self.assertEqual(self.get_setting("default_price_list"), self.default_price_list)
		self.assertEqual(self.get_setting("ecommerce_warehouse"), self.leaf)
		self.assertLessEqual(
			{"default_price_list", "ecommerce_warehouse", "sale_price_list"}, set(report["settings"]["set"])
		)

	def test_without_a_compare_at_list_the_default_list_is_the_sale_list(self):
		webshop = frappe.get_doc("Webshop Settings")
		webshop.compare_at_price_list = None
		webshop.save()

		self.run_migration("settings")

		self.assertEqual(self.get_setting("default_price_list"), self.sale_price_list)

	def test_the_promises_and_trust_items_are_copied(self):
		webshop = frappe.get_doc("Webshop Settings")
		webshop.delivery_delay = "2 to 4 days"
		webshop.return_days = 30
		webshop.promise_note = "Free shipping from 100"
		webshop.append("trust_items", {"label": "Secure payment", "icon": "Lock"})
		webshop.save()

		report = self.run_migration("settings")

		self.assertEqual(self.get_setting("custom_delivery_delay"), "2 to 4 days")
		self.assertEqual(self.get_setting("custom_return_days"), 30)
		self.assertEqual(self.get_setting("custom_promise_note"), "Free shipping from 100")
		self.assertEqual(
			frappe.get_all("Commera Trust Item", filters={"parent": "Commera Settings"}, pluck="label"),
			["Secure payment"],
		)
		self.assertIn("custom_delivery_delay", report["settings"]["set"])

		self.run_migration("settings")
		self.assertEqual(self.count("Commera Trust Item", parent="Commera Settings"), 1)

		migration.rollback(["settings"])
		self.assertFalse(self.get_setting("custom_delivery_delay"))
		self.assertEqual(self.count("Commera Trust Item", parent="Commera Settings"), 0)

	def test_the_search_by_supplier_reference_follows_the_webshop(self):
		frappe.db.set_single_value("Commera Settings", "search_supplier_references", 0)
		self.run_migration("settings")
		self.assertFalse(self.get_setting("search_supplier_references"))

		webshop = frappe.get_doc("Webshop Settings")
		webshop.search_supplier_references = 1
		webshop.save()
		self.run_migration("settings")

		self.assertTrue(self.get_setting("search_supplier_references"))

	def test_a_setting_already_made_is_never_changed(self):
		frappe.db.set_single_value("Commera Settings", "sale_price_list", self.default_price_list)

		report = self.run_migration("settings")

		self.assertEqual(self.get_setting("sale_price_list"), self.default_price_list)
		self.assertNotIn("sale_price_list", report["settings"]["set"])

	def test_rolling_back_restores_what_was_there(self):
		frappe.db.set_single_value("Commera Settings", "ecommerce_warehouse", self.leaf)
		self.run_migration("settings")

		migration.rollback(["settings"])

		self.assertEqual(self.get_setting("sale_price_list") or None, None)
		self.assertEqual(self.get_setting("ecommerce_warehouse"), self.leaf)


class TestTheGoogleFeed(MigrationCase):
	"""What the webshop's Google tab decided goes to Commera once, and stays when the webshop goes."""

	TOKEN = "zz-r2-token-of-the-old-feed"

	def setUp(self):
		super().setUp()
		rules = merchant_feed_rules
		names = (rules.ON, rules.TOKEN, rules.SECOND_HAND)
		frappe.db.delete("Singles", {"doctype": rules.SETTINGS, "field": ("in", names)})
		rules.store_token("")
		self.publish(self.plain)

	def set_old_feed(self, on=0, token="", second_hand=1):
		for fieldname, value in (
			("enable_google_feed", on),
			("google_feed_token", token),
			("google_feed_include_second_hand", second_hand),
		):
			frappe.db.set_single_value("Webshop Settings", fieldname, value)

	def test_a_feed_that_was_on_stays_on_with_its_token_and_second_hand_choice(self):
		self.set_old_feed(on=1, token=self.TOKEN, second_hand=0)

		report = self.run_migration("settings")

		self.assertEqual(
			merchant_feed_rules.get_settings(),
			{"on": True, "token": self.TOKEN, "second_hand": False, "weight": True},
		)
		self.assertTrue(merchant_feed_rules.get_address().endswith(f"?token={self.TOKEN}"))
		self.assertNotIn(self.TOKEN, frappe.as_json(report))

	def answer(self, path, token):
		"""What a visitor (Google) gets at this address, with the before_request hook the site runs first."""
		set_request(method="GET", path=path, query_string=f"token={token}")
		frappe.local.form_dict = frappe._dict(token=token)
		old_addresses.serve_the_old_feeds()
		with (
			patch("commera.www.feeds.google_merchant.is_storefront_hidden", return_value=False),
			patch("commera.guest_gates.hides_public_prices", return_value=False),
		):
			return get_response()

	def test_the_address_given_to_google_answers_itself_with_the_feed_and_the_same_token(self):
		self.set_old_feed(on=1, token=self.TOKEN)

		report = self.run_migration("settings", "redirects")

		new = self.answer("/feeds/google-merchant.xml", self.TOKEN)
		old = self.answer("/feeds/google.xml", self.TOKEN)
		self.assertEqual((old.status_code, new.status_code), (200, 200))
		self.assertIn(b"<rss", old.get_data())
		self.assertEqual(old.get_data(), new.get_data())
		self.assertEqual(old.headers.get("Content-Type"), new.headers.get("Content-Type"))
		self.assertEqual(self.answer("/feeds/google.xml", "not-the-token").status_code, 404)
		self.assertEqual(self.answer("/feeds/google.xml", "").status_code, 404)
		self.assertTrue(merchant_feed_rules.get_address().endswith(f"?token={self.TOKEN}"))
		self.assertNotIn(self.TOKEN, frappe.as_json(report))
		self.assertFalse(frappe.db.exists(old_addresses.DOCTYPE, {"target": ("like", f"%{self.TOKEN}%")}))

	def test_the_token_is_never_written_in_the_journal(self):
		self.set_old_feed(on=1, token=self.TOKEN)

		self.run_migration("settings")

		self.assertNotIn(self.TOKEN, frappe.db.get_single_value("Commera Settings", migration.JOURNAL_FIELD))

	def test_a_feed_that_was_off_stays_off_and_keeps_its_token(self):
		self.set_old_feed(on=0, token=self.TOKEN)

		self.run_migration("settings")

		self.assertEqual(
			merchant_feed_rules.get_settings(),
			{"on": False, "token": self.TOKEN, "second_hand": True, "weight": True},
		)

	def test_a_shop_that_never_had_a_feed_starts_with_none(self):
		self.set_old_feed()

		self.run_migration("settings")

		self.assertEqual(
			merchant_feed_rules.get_settings(),
			{"on": False, "token": "", "second_hand": True, "weight": True},
		)
		self.assertFalse(merchant_feed_rules.is_open())

	def test_what_commera_already_holds_is_never_changed(self):
		frappe.db.set_single_value("Commera Settings", merchant_feed_rules.ON, 1)
		merchant_feed_rules.store_token("held-by-commera")
		self.set_old_feed(on=0, token=self.TOKEN, second_hand=0)

		self.run_migration("settings")

		self.assertEqual(
			merchant_feed_rules.get_settings(),
			{"on": True, "token": "held-by-commera", "second_hand": False, "weight": True},
		)

	def test_the_old_shops_no_to_second_hand_units_beats_the_default_and_is_copied_once(self):
		rules = merchant_feed_rules
		rules.write_default_choice()
		self.set_old_feed(on=1, token=self.TOKEN, second_hand=0)

		self.run_migration("settings")
		self.assertFalse(rules.sends_second_hand())

		frappe.db.set_single_value(rules.SETTINGS, rules.SECOND_HAND, 1)
		self.run_migration("settings")
		self.assertTrue(rules.sends_second_hand(), "the merchant ticked it again")

		migration.rollback(["settings"])
		self.assertTrue(rules.sends_second_hand())

	def test_a_rollback_puts_the_feed_back_to_none(self):
		self.set_old_feed(on=1, token=self.TOKEN, second_hand=0)
		self.run_migration("settings")

		migration.rollback(["settings"])

		self.assertEqual(
			merchant_feed_rules.get_settings(),
			{"on": False, "token": "", "second_hand": True, "weight": True},
		)

	def test_a_shop_already_switched_over_keeps_its_feed_by_a_patch(self):
		old_addresses.remember(old_addresses.OLD_LISTING, "/products")
		self.set_old_feed(on=1, token=self.TOKEN)
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "exclude_from_google_shopping", 1)

		copy_the_google_feed_of_the_webshop.execute()

		self.assertEqual(
			merchant_feed_rules.get_settings(),
			{"on": True, "token": self.TOKEN, "second_hand": True, "weight": True},
		)
		self.assertEqual(frappe.db.get_value("Item", self.plain, merchant_feed_rules.ITEM_EXCLUDED), 1)

	def test_a_shop_never_switched_over_is_left_to_its_switch_over(self):
		self.set_old_feed(on=1, token=self.TOKEN)
		with patch.object(old_addresses, "get_recorded", return_value=None):
			copy_the_google_feed_of_the_webshop.execute()

		self.assertFalse(merchant_feed_rules.get_settings()["on"])

	def test_an_item_the_old_shop_kept_out_stays_out_on_the_item_itself(self):
		other = self.make_priced_plain_item()
		self.publish(other)
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "exclude_from_google_shopping", 1)

		report = self.run_migration("products")

		excluded = merchant_feed_rules.ITEM_EXCLUDED
		self.assertEqual(frappe.db.get_value("Item", self.plain, excluded), 1)
		self.assertFalse(frappe.db.get_value("Item", other, excluded))
		self.assertEqual(report["products"]["kept_out_of_google"], 1)

	def test_a_tick_taken_away_on_the_website_item_leaves_the_item_too(self):
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "exclude_from_google_shopping", 1)
		self.run_migration("products")
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "exclude_from_google_shopping", 0)

		self.run_migration("products")

		self.assertFalse(frappe.db.get_value("Item", self.plain, merchant_feed_rules.ITEM_EXCLUDED))


class TestProducts(MigrationCase):
	def test_a_template_becomes_one_draft_page_per_colour_with_its_published_sizes(self):
		self.publish(self.template, *self.variants)

		report = self.run_migration("products")

		pages = self.get_pages(self.template)
		self.assertEqual(report["products"]["imported"], 1)
		self.assertTrue(pages)
		self.assertFalse(any(page.is_published for page in pages))
		self.assertEqual(
			sorted({code for page in pages for code in self.get_sizes(page.name)}), sorted(self.variants)
		)

	def test_a_variant_that_is_not_published_is_not_sold(self):
		self.publish(self.template, self.variants[0])

		self.run_migration("products")

		sold = {code for page in self.get_pages(self.template) for code in self.get_sizes(page.name)}
		self.assertEqual(sold, {self.variants[0]})

	def test_a_simple_item_becomes_one_draft_page(self):
		self.publish(self.plain)

		self.run_migration("products")

		self.assertEqual(len(self.get_pages(self.plain)), 1)

	def test_a_blocked_product_is_left_out_and_said_so(self):
		frappe.db.set_value("Item", self.plain, "disabled", 1)
		self.publish(self.plain)

		report = self.run_migration("products")

		self.assertEqual(self.get_pages(self.plain), [])
		self.assertEqual(report["products"]["left_out"][self.plain], ["not_for_sale"])

	def test_running_again_makes_nothing_more(self):
		self.publish(self.template, *self.variants)
		self.publish(self.plain)
		self.run_migration("products")
		pages = self.count("Style Attribute Variant")

		report = self.run_migration("products")

		self.assertEqual(self.count("Style Attribute Variant"), pages)
		self.assertEqual(report["products"]["imported"], 0)

	def test_the_items_prices_and_stock_do_not_move(self):
		self.publish(self.template, *self.variants)
		self.publish(self.plain)
		before = [self.count(doctype) for doctype in ("Item", "Item Price", "Bin")]

		self.run_migration("products")

		self.assertEqual([self.count(doctype) for doctype in ("Item", "Item Price", "Bin")], before)

	def test_rolling_back_removes_what_the_run_made_and_nothing_else(self):
		self.publish(self.template, *self.variants)
		pages = self.count("Style Attribute Variant")
		configurators = self.count("Style Attribute Configurator")
		self.run_migration("products")

		report = migration.rollback(["products"])

		self.assertEqual(self.count("Style Attribute Variant"), pages)
		self.assertEqual(self.count("Style Attribute Configurator"), configurators)
		self.assertGreater(report["products"]["removed_pages"], 0)
		self.assertTrue(frappe.db.exists("Item", self.template))

	def test_an_unpriced_product_comes_and_is_flagged_price_on_request(self):
		frappe.db.delete("Item Price", {"item_code": self.plain})
		self.publish(self.plain)

		report = self.run_migration("products", "pages")

		self.assertEqual(len(self.get_pages(self.plain)), 1)
		self.assertEqual(frappe.db.get_value("Item", self.plain, "custom_price_on_request"), 1)
		self.assertNotIn(self.plain, report["products"]["left_out"])

	def test_a_gift_card_is_never_put_on_request(self):
		frappe.db.delete("Item Price", {"item_code": self.plain})
		self.publish(self.plain, is_gift_card=1)

		report = self.run_migration("products")

		# Its price is the amount the buyer chooses: the page moves, never as "price on request".
		self.assertNotIn(self.plain, report["products"]["left_out"])
		self.assertEqual(len(self.get_pages(self.plain)), 1)
		self.assertFalse(frappe.db.get_value("Item", self.plain, "custom_price_on_request"))


class TestPages(MigrationCase):
	def setUp(self):
		super().setUp()
		self.publish(
			self.plain,
			web_item_name="Oak Table",
			seo_title="Oak Table | Shop",
			seo_description="A solid oak table.",
			short_description="Solid oak",
			web_long_description="<p>Made to last</p>",
			on_backorder=1,
		)
		# The page keeps its own address: the Website Item's is tested in test_website_item_follow.py.
		self.forget_website_item_route()
		self.run_migration("products")
		self.page = self.get_pages(self.plain)[0].name

	def apply(self):
		return self.run_migration("pages")

	def forget_website_item_route(self):
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "route", None)

	def get_page_value(self, fieldname):
		return frappe.db.get_value("Style Attribute Variant", self.page, fieldname)

	def test_the_name_and_the_meta_tags_are_copied(self):
		self.apply()

		self.assertEqual(self.get_page_value("display_name"), "Oak Table")
		self.assertEqual(self.get_page_value("meta_title"), "Oak Table | Shop")
		self.assertEqual(self.get_page_value("meta_description"), "A solid oak table.")

	def test_a_route_nobody_touched_follows_the_name(self):
		# A page made before the migration holds upstream's route, the item code and the option.
		upstream = cleanup_page_name(self.page).replace("_", "-")
		frappe.db.set_value("Style Attribute Variant", self.page, "route", upstream)
		self.forget_website_item_route()

		self.apply()

		self.assertEqual(self.get_page_value("route"), "oak-table")

	def test_the_pictures_are_added_once(self):
		slideshow = frappe.get_doc(
			{
				"doctype": "Website Slideshow",
				"slideshow_name": f"Migration {self.suffix}",
				"slideshow_items": [{"image": "/files/one.jpg"}, {"image": "/files/two.jpg"}],
			}
		).insert()
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "slideshow", slideshow.name)
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "website_image", "/files/main.jpg")

		self.apply()
		self.apply()

		images = frappe.get_all(
			"Website Slideshow Item",
			filters={"parent": self.page, "parenttype": "Style Attribute Variant"},
			pluck="image",
		)
		for image in ("/files/main.jpg", "/files/one.jpg", "/files/two.jpg"):
			self.assertEqual(images.count(image), 1)

	def test_descriptions_go_to_the_items_fields(self):
		self.apply()

		self.assertEqual(frappe.db.get_value("Item", self.plain, "custom_short_description"), "Solid oak")
		self.assertEqual(
			frappe.db.get_value("Item", self.plain, "custom_long_description"), "<p>Made to last</p>"
		)

	def test_the_page_content_is_folded_into_the_long_description_when_there_is_none(self):
		frappe.db.set_value(
			"Website Item",
			{"item_code": self.plain},
			{"web_long_description": "", "website_content": "<p>Page body</p>"},
		)

		self.apply()

		self.assertEqual(
			frappe.db.get_value("Item", self.plain, "custom_long_description"), "<p>Page body</p>"
		)

	def test_the_specifications_of_the_shop_page_are_copied_once(self):
		self.add_specifications("Website Item", ("Weight", "2 kg"), ("Material", "Oak"))

		self.apply()
		self.apply()

		self.assertEqual(self.get_item_specifications(), [("Weight", "2 kg"), ("Material", "Oak")])

		migration.rollback(["pages"])
		self.assertEqual(self.get_item_specifications(), [])

	def test_an_item_with_its_own_specifications_keeps_them(self):
		self.add_specifications("Item", ("Weight", "3 kg"))
		self.add_specifications("Website Item", ("Weight", "2 kg"))

		self.apply()

		self.assertEqual(self.get_item_specifications(), [("Weight", "3 kg")])

	def add_specifications(self, doctype, *rows):
		filters = self.plain if doctype == "Item" else {"item_code": self.plain}
		doc = frappe.get_doc(doctype, filters)
		for label, value in rows:
			doc.append("website_specifications", {"label": label, "description": value})
		doc.save()

	def get_item_specifications(self):
		rows = frappe.get_all(
			"Item Website Specification",
			filters={"parent": self.plain, "parenttype": "Item"},
			fields=["label", "description"],
			order_by="idx",
		)
		return [(row.label, row.description) for row in rows]

	def test_an_editor_left_empty_is_not_a_long_description(self):
		self.set_shop_texts(web_long_description=EMPTY_EDITOR, website_content="<p>Page body</p>")
		self.apply()
		self.assertEqual(
			frappe.db.get_value("Item", self.plain, "custom_long_description"), "<p>Page body</p>"
		)

	def test_nothing_is_written_when_the_shop_holds_no_text(self):
		self.clear_long_description()
		self.set_shop_texts(web_long_description=EMPTY_EDITOR, website_content="", description="")
		self.apply()
		self.assertFalse(frappe.db.get_value("Item", self.plain, "custom_long_description"))

	def test_the_shop_pages_own_description_is_kept_when_it_differs_from_the_items(self):
		self.set_shop_texts(web_long_description="", description="<p>Shop wording</p>")
		self.apply()
		self.assertEqual(
			frappe.db.get_value("Item", self.plain, "custom_long_description"), "<p>Shop wording</p>"
		)

	def test_the_items_description_is_not_written_twice(self):
		self.clear_long_description()
		frappe.db.set_value("Item", self.plain, "description", "<p>Item wording</p>")
		self.set_shop_texts(web_long_description="", description="<p>Item wording</p>")
		self.apply()
		self.assertFalse(frappe.db.get_value("Item", self.plain, "custom_long_description"))

	def set_shop_texts(self, **values):
		frappe.db.set_value("Website Item", {"item_code": self.plain}, values)

	def clear_long_description(self):
		"""The products step already copied the shop's long text: start from an item with none."""
		frappe.db.set_value("Item", self.plain, "custom_long_description", None)

	def test_videos_tabs_and_offers_are_copied_once(self):
		webshop_item = frappe.get_doc("Website Item", {"item_code": self.plain})
		webshop_item.append(
			"videos", {"source": "YouTube", "url": "https://videos.example.test/a", "title": "Demo"}
		)
		webshop_item.append("tabs", {"label": "Care", "content": "<p>Wash</p>"})
		webshop_item.append(
			"offers", {"offer_title": "Free shipping", "offer_subtitle": "", "offer_details": "Soon"}
		)
		webshop_item.save()

		self.apply()
		self.apply()

		kinds = sorted(
			block.block_type
			for block in frappe.get_all(
				"Commera Product Block", filters={"parent": self.plain}, fields=["block_type"]
			)
		)
		self.assertEqual(kinds, ["Offer", "Tab", "Video"])

	def test_the_backorder_flag_is_copied(self):
		self.apply()

		self.assertEqual(frappe.db.get_value("Item", self.plain, "custom_on_backorder"), 1)

	def test_recommended_products_are_linked_to_their_pages(self):
		other = self.make_priced_plain_item()
		self.publish(other)
		self.run_migration("products")
		other_page = self.get_pages(other)[0].name
		webshop_item = frappe.get_doc("Website Item", {"item_code": self.plain})
		webshop_item.append(
			"recommended_items",
			{"website_item": frappe.db.get_value("Website Item", {"item_code": other}, "name")},
		)
		webshop_item.save()

		self.apply()
		self.apply()

		configurator = frappe.db.get_value("Style Attribute Variant", self.page, "configurator")
		linked = frappe.get_all("Recommended Variant", filters={"parent": configurator}, pluck="item_variant")
		self.assertEqual(linked, [other_page])

	def test_running_again_changes_nothing(self):
		self.apply()
		modified = self.get_page_value("modified")

		report = self.apply()

		self.assertEqual(self.get_page_value("modified"), modified)
		self.assertEqual(sum(report["pages"].values()), 0)

	def test_rolling_back_gives_the_old_values_back(self):
		route = self.get_page_value("route")
		self.apply()
		self.assertEqual(self.get_page_value("display_name"), "Oak Table")

		migration.rollback(["pages"])

		# //// Neoffice — the name comes from upstream's importer, in the products step: the pages step did not
		# //// write it, so its undo leaves it. What the pages step wrote (the meta tags, the rest) goes back.
		self.assertEqual(self.get_page_value("display_name"), "Oak Table")
		self.assertFalse(self.get_page_value("meta_title"))
		self.assertEqual(self.get_page_value("route"), route)
		self.assertFalse(frappe.db.get_value("Item", self.plain, "custom_short_description"))

	def test_the_ranking_is_copied(self):
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "ranking", 7)

		self.apply()
		self.assertEqual(self.get_page_value("custom_ranking"), 7)

	def test_the_page_takes_the_date_of_its_website_item(self):
		made = "2024-03-02 10:00:00"
		frappe.db.set_value(
			"Website Item", {"item_code": self.plain}, "creation", made, update_modified=False
		)

		self.apply()
		self.assertEqual(str(self.get_page_value("creation")), made)

	def test_a_ranking_taken_away_leaves_the_page(self):
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "ranking", 7)
		self.apply()
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "ranking", 0)

		self.apply()
		self.assertEqual(self.get_page_value("custom_ranking"), 0)

	def test_the_picture_texts_are_copied(self):
		slideshow = frappe.get_doc(
			{
				"doctype": "Website Slideshow",
				"slideshow_name": f"Alt {self.suffix}",
				"slideshow_items": [{"image": "/files/side.jpg", "image_alt": "Side view"}],
			}
		).insert()
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "slideshow", slideshow.name)
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "website_image", "/files/main.jpg")
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "website_image_alt", "Front view")

		self.apply()
		self.assertEqual(self.get_alts(), {"/files/main.jpg": "Front view", "/files/side.jpg": "Side view"})

		migration.rollback(["pages"])
		self.assertEqual(self.get_alts(), {})

	def get_alts(self):
		rows = frappe.get_all(
			"Website Slideshow Item",
			filters={"parent": self.page, "parenttype": "Style Attribute Variant"},
			fields=["image", "image_alt"],
		)
		return {row.image: row.image_alt or None for row in rows if row.image.startswith("/files/")}

	def test_the_bridge_applies_the_page_data_of_a_batch_the_importer_made(self):
		counts = webshop_migration.apply_webshop_extras([self.plain])

		self.assertEqual(self.get_page_value("display_name"), "Oak Table")
		self.assertIsInstance(counts, dict)


class TestCategories(MigrationCase):
	def setUp(self):
		super().setUp()
		self.parent_group = self.make_group("Shop Parent", weightage=2)
		self.child_group = self.make_group("Shop Child", parent=self.parent_group, weightage=1)
		self.hidden_group = self.make_group("Hidden Group", show=0)
		frappe.db.set_value("Item", self.plain, "item_group", self.child_group)
		self.publish(self.plain)
		self.run_migration("products")

	def make_group(self, label, parent=None, show=1, weightage=0):
		group = frappe.new_doc("Item Group")
		group.item_group_name = f"{label} {self.suffix}"
		group.parent_item_group = parent or self.get_root_group()
		group.custom_displayname = group.item_group_name
		group.show_in_website = show
		group.weightage = weightage
		return group.insert().name

	def get_menu(self):
		return frappe.get_all(
			"Commera Menu",
			filters={"title": migration.MENU_TITLE},
			fields=["name", "menu_type", "parent_commera_menu"],
		)

	def test_an_old_category_address_leads_to_its_collection(self):
		frappe.db.delete("Commera Old Address")
		frappe.db.set_value("Item Group", self.child_group, "route", f"products/old-child-{self.suffix}")

		self.run_migration("categories", "redirects")

		slug = frappe.db.get_value("Commera Collection", {"title": self.child_group}, "route_slug")
		self.assertEqual(
			old_addresses.get_recorded(f"products/old-child-{self.suffix}"), f"/products?category={slug}"
		)

	def test_a_shop_group_gets_a_collection_and_a_menu_entry_under_its_parent(self):
		self.run_migration("categories")

		titles = frappe.get_all(
			"Commera Menu",
			filters={"title": ["like", f"%{self.suffix}"]},
			fields=["title", "parent_commera_menu"],
		)
		by_title = {row.title: row.parent_commera_menu for row in titles}
		self.assertIn(f"Shop Child {self.suffix}", by_title)
		self.assertEqual(
			by_title[f"Shop Child {self.suffix}"],
			frappe.db.get_value("Commera Menu", {"title": f"Shop Parent {self.suffix}"}),
		)
		self.assertNotIn(f"Hidden Group {self.suffix}", by_title)

	def test_the_menu_is_made_but_not_put_on_the_storefront(self):
		live = frappe.db.get_single_value("Shop Theme Settings", "header_menu")

		self.run_migration("categories")

		self.assertEqual(self.get_menu()[0].menu_type, "Header")
		self.assertEqual(frappe.db.get_single_value("Shop Theme Settings", "header_menu"), live)

	def get_site_menus(self):
		return frappe.get_all(
			"Site Menu", filters={"title": migration.MENU_TITLE, "parent_site_menu": ("is", "not set")}
		)

	def test_the_menu_is_made_for_the_site_too_and_rolling_back_removes_it(self):
		# //// Neoffice — the shop's menus are the site's: the one made here is edited in the site editor
		# //// Neoffice — the Builder upstream has no site menus: nothing to make there
		if not frappe.db.exists("DocType", "Site Menu"):
			self.skipTest("the Builder installed here has no site menus")
		for left in self.get_menu():  # one an earlier run left would be reused, not made
			delete_subtree(left.name)
		before = len(self.get_site_menus())

		self.run_migration("categories")
		made = len(self.get_site_menus())
		self.run_migration("categories")

		self.assertEqual((made, len(self.get_site_menus())), (before + 1, before + 1))
		migration.rollback(["categories"])
		self.assertEqual(len(self.get_site_menus()), before)

	def test_the_item_groups_are_never_moved(self):
		parents = dict(frappe.get_all("Item Group", fields=["name", "parent_item_group"], as_list=True))

		self.run_migration("categories")

		self.assertEqual(
			dict(frappe.get_all("Item Group", fields=["name", "parent_item_group"], as_list=True)), parents
		)

	def test_an_extra_group_of_the_website_item_files_the_product_there(self):
		extra = self.make_group("Extra Group")
		webshop_item = frappe.get_doc("Website Item", {"item_code": self.plain})
		webshop_item.append("website_item_groups", {"item_group": extra})
		webshop_item.save()

		self.run_migration("categories")

		collection = frappe.db.get_value("Commera Collection", {"title": extra})
		configurator = frappe.db.get_value(
			"Style Attribute Variant", self.get_pages(self.plain)[0].name, "configurator"
		)
		self.assertTrue(
			frappe.db.exists("Collection Product", {"parent": collection, "product": configurator})
		)

	def test_running_again_makes_no_second_menu(self):
		self.run_migration("categories")
		entries = self.count("Commera Menu")

		self.run_migration("categories")

		self.assertEqual(self.count("Commera Menu"), entries)

	def test_rolling_back_removes_the_menu_and_the_collections_it_made(self):
		for left in self.get_menu():  # one an earlier run left would be reused, not made
			delete_subtree(left.name)
		menus, collections = self.count("Commera Menu"), self.count("Commera Collection")
		self.run_migration("categories")

		migration.rollback(["categories"])

		self.assertEqual(self.count("Commera Menu"), menus)
		self.assertEqual(self.count("Commera Collection"), collections)


class TestPublication(MigrationCase):
	def setUp(self):
		super().setUp()
		self.unpriced = self.make_priced_plain_item()
		frappe.db.delete("Item Price", {"item_code": self.unpriced})
		self.publish(self.plain, self.unpriced)

	def test_ready_pages_go_live_and_the_others_stay_drafts_with_their_reason(self):
		self.run_migration("products")
		frappe.db.set_value("Item", self.unpriced, "custom_price_on_request", 0)

		report = self.run_migration("publication")

		self.assertTrue(all(page.is_published for page in self.get_pages(self.plain)))
		self.assertFalse(any(page.is_published for page in self.get_pages(self.unpriced)))
		self.assertEqual(report["publication"]["published"], 1)
		self.assertEqual(
			[row["item_template"] for row in report["publication"]["not_published"]], [self.unpriced]
		)

	def test_a_page_the_merchant_published_before_is_not_ours_to_unpublish(self):
		self.run_migration("products")
		self.run_migration("publication")

		report = migration.rollback(["publication"])

		self.assertFalse(any(page.is_published for page in self.get_pages(self.plain)))
		# The unpriced product came too, flagged price on request, and went live with the other.
		self.assertFalse(any(page.is_published for page in self.get_pages(self.unpriced)))
		self.assertEqual(report["publication"]["unpublished"], 2)


class TestEverythingTogether(MigrationCase):
	def test_the_whole_run_then_the_whole_rollback_leave_the_site_as_it_was(self):
		self.hide_the_other_gift_cards()
		self.publish(self.template, *self.variants)
		self.publish(self.plain, web_item_name="Oak Table")
		counts = {
			doctype: self.count(doctype)
			for doctype in (
				"Item",
				"Item Price",
				"Bin",
				"Style Attribute Variant",
				"Commera Collection",
				"Commera Menu",
			)
		}

		report = migration.run()
		self.assertEqual(report["publication"]["published"], 2)
		self.assertEqual(self.count("Item"), counts["Item"])
		self.assertEqual(self.count("Item Price"), counts["Item Price"])

		migration.rollback()

		self.assertEqual({doctype: self.count(doctype) for doctype in counts}, counts)

	def test_a_gift_card_the_run_priced_has_no_price_after_the_whole_rollback(self):
		card = self.give_the_old_shop_a_gift_card(priced=False)
		prices = self.count("Item Price")

		migration.run()
		priced = self.count("Item Price", item_code=card)
		migration.rollback()

		self.assertEqual((priced, self.count("Item Price")), (1, prices))

	def test_a_rollback_after_a_full_run_undoes_what_the_importer_hook_wrote(self):
		self.publish(
			self.plain,
			web_item_name="Oak Table",
			short_description="Solid oak",
			web_long_description="<p>Made to last</p>",
			neoffice_video_url="https://example.com/oak.mp4",
		)

		report = migration.run()

		self.assertEqual(
			frappe.db.get_value("Item", self.plain, "custom_long_description"), "<p>Made to last</p>"
		)
		self.assertEqual(self.count("Commera Product Block", parent=self.plain), 1)
		self.assertEqual(report["products"]["page_data"]["descriptions"], 2)

		migration.rollback()

		self.assertFalse(frappe.db.get_value("Item", self.plain, "custom_long_description"))
		self.assertFalse(frappe.db.get_value("Item", self.plain, "custom_short_description"))
		self.assertEqual(self.count("Commera Product Block", parent=self.plain), 0)


class TestRedirects(MigrationCase):
	def setUp(self):
		super().setUp()
		# //// Neoffice — upstream's importer keeps the address a Website Item had when it fits (140 characters),
		# //// and then nothing redirects: a limit under this one's length makes a page that moves.
		patcher = patch.object(webshop_migration, "MAX_ROUTE_LENGTH", 20)
		patcher.start()
		self.addCleanup(patcher.stop)
		frappe.db.delete("Commera Old Address")
		self.publish(self.plain, route="products/old-shop/plain-thing-x7k2q")

	def migrate(self):
		return self.run_migration("settings", "products", "categories", "pages", "publication", "redirects")

	def test_the_old_product_address_leads_to_its_new_page(self):
		report = self.migrate()

		page = frappe.db.get_value("Style Attribute Variant", {"item_style": self.plain}, "route")
		self.assertEqual(
			old_addresses.get_recorded("products/old-shop/plain-thing-x7k2q"), f"/products/{page}"
		)
		self.assertEqual(report["redirects"]["products"], 1)

	# //// Neoffice — the page keeps the address its Website Item had (upstream's importer): it answers there, so
	# //// no redirect is recorded and the product is not counted.
	def test_an_address_that_fits_stays_the_one_of_its_page_and_redirects_nothing(self):
		with patch.object(webshop_migration, "MAX_ROUTE_LENGTH", 140):
			report = self.migrate()

		page = frappe.db.get_value("Style Attribute Variant", {"item_style": self.plain}, "route")
		self.assertEqual(page, "old-shop/plain-thing-x7k2q")
		self.assertIsNone(old_addresses.get_recorded("products/old-shop/plain-thing-x7k2q"))
		self.assertEqual(report["redirects"]["products"], 0)

	def test_a_rerun_adds_nothing_and_a_rollback_removes_them(self):
		self.migrate()
		count = self.count("Commera Old Address")
		self.run_migration("redirects")
		self.assertEqual(self.count("Commera Old Address"), count)

		migration.rollback(["redirects"])

		self.assertIsNone(old_addresses.get_recorded("products/old-shop/plain-thing-x7k2q"))

	# //// Neoffice — the import wrote them in Website Settings too, and a rollback left them there.
	def test_the_run_writes_no_redirect_in_the_website_settings_and_the_journal_holds_ours(self):
		before = self.count("Website Route Redirect")

		self.migrate()

		self.assertEqual(self.count("Website Route Redirect"), before)
		ours = frappe.db.get_value(old_addresses.DOCTYPE, {"source": "products/old-shop/plain-thing-x7k2q"})
		self.assertIn(ours, migration.get_journal()["redirects"]["created"][old_addresses.DOCTYPE])

	def test_the_listing_the_feed_and_the_brand_pages_lead_to_commera(self):
		if not frappe.db.exists("Brand", "Zz Café & Co"):
			frappe.get_doc({"doctype": "Brand", "brand": "Zz Café & Co"}).insert(ignore_permissions=True)
		frappe.db.set_value("Item", self.plain, "brand", "Zz Café & Co")

		self.migrate()

		self.assertEqual(old_addresses.get_recorded("all-products"), "/products")
		self.assertEqual(old_addresses.get_recorded("feeds/google.xml"), "/feeds/google-merchant.xml")
		self.assertEqual(
			old_addresses.get_recorded("brands/zz-cafe-co"), "/products?brands=Zz+Caf%C3%A9+%26+Co"
		)

	def test_an_address_a_new_page_now_uses_is_not_redirected(self):
		self.migrate()
		page = frappe.db.get_value("Style Attribute Variant", {"item_style": self.plain}, "route")
		other = self.make_priced_plain_item()
		self.publish(other, route=f"products/{page}")
		# read last, so the other product's redirect comes after the one that frees the address
		frappe.db.set_value(
			"Website Item", {"item_code": other}, "modified", "2000-01-01", update_modified=False
		)

		self.run_migration("products", "pages", "publication", "redirects")
		self.assertTrue(frappe.db.exists("Style Attribute Variant", {"item_style": other, "is_published": 1}))

		self.assertIsNone(old_addresses.get_recorded(f"products/{page}"))

	def test_the_customer_pages_of_the_webshop_lead_to_the_account(self):
		self.migrate()

		for old, new in (
			("all-item-groups", "/products"),
			("shop-by-category", "/categories"),
			("wishlist", "/account/wishlist"),
			("checkout", "/cart/checkout"),
			("addresses", "/account/address"),
			("my-addresses", "/account/address"),
			("my_addresses", "/account/address"),
		):
			self.assertEqual(old_addresses.get_recorded(old), new, old)
