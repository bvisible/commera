# //// Neoffice — added file (no upstream equivalent): what somebody looks for in the shop is found however it is written.
"""Every field one types a name into, but the search of the shop itself (search/test_search_in_every_spelling.py): the merchant's lists
and pickers, the quick order, the catalogues of the resellers and their programs (asked on 25.12.2026: « a bit everywhere »)."""

from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import now_datetime
from frappe.utils.nestedset import get_root_of

from commera import erpnext_import, google_taxonomy, quick_order, site_menu_links
from commera.api.admin import (
	abandoned_checkouts,
	automations,
	bulk_products,
	catalog,
	customers,
	discounts,
	gift_cards,
	inventory,
	neo_carts,
	orders,
	product_sheet,
	stock_sources,
	translations,
)
from commera.b2b import quotes
from commera.catalog.listing import read_pricing_rows
from commera.commera_b2b.partner_api import catalogue as partner_catalogue
from commera.commera_b2b.reseller_catalogues import choice
from commera.commera_loyalty.register import Register
from commera.localization import resources
from commera.search.catalogue_fixtures import (
	BLUE_STYLE_ITEM,
	ITEM_GROUP,
	ITEM_GROUP_BLUE,
	STYLE_ITEM,
	SearchCatalogue,
)
from commera.search.spelling_fixtures import OWNER, EverySpelling, at, make_owner, put
from commera.shop_themes import preview_entries
from commera.tests.test_admin_theme import STARTER_THEME as THEME
from commera.tests.test_dashboard_refuses_the_others import acting_as

PERSON, DISH, GROUP = "Zzmüller", "Zzrösti", "Zzcrème"
TYPED = {PERSON: ("zzmueller", "zzmuller"), DISH: ("zzroesti", "zzrosti"), GROUP: ("zzcreme",)}


class TestASearchFindsEverySpelling(EverySpelling, SearchCatalogue, IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.addClassCleanup(frappe.clear_cache)
		shop = frappe.get_cached_doc("Commera Settings")
		cls.default_price_list, cls.sale_price_list = shop.default_price_list, shop.sale_price_list
		cls.price_names = {}
		cls.company = shop.get("company") or frappe.defaults.get_global_default("company")
		cls.warehouse = shop.ecommerce_warehouse
		cls.build_catalogue()
		cls.make_variant(
			cls.configurator, color=DISH, display_name=DISH, sizes=[("8", "ZZ-SPELL-8", 10, None)]
		)
		cls.make_the_records()

	@classmethod
	def ensure_item_group(cls):
		"""Under the root of this site, whatever its language."""
		for group in (ITEM_GROUP, ITEM_GROUP_BLUE, DISH, GROUP):
			frappe.get_doc(
				doctype="Item Group",
				item_group_name=group,
				custom_displayname=group,
				parent_item_group=get_root_of("Item Group"),
				show_in_website=1,
			).insert(ignore_permissions=True)

	@classmethod
	def make_the_records(cls):
		now, company = now_datetime(), cls.company
		for doctype, field in (
			("Customer", "customer_name"),
			("Supplier", "supplier_name"),
			("Brand", "brand"),
		):
			frappe.get_doc({"doctype": doctype, field: PERSON}).insert(ignore_permissions=True)
		frappe.db.set_value("Item", "ZZ-RED-S", "brand", PERSON)
		frappe.db.set_value("Item", BLUE_STYLE_ITEM, {"item_group": DISH, "item_name": f"{DISH} blue"})
		make_owner()
		put("Warehouse", PERSON, warehouse_name=PERSON, company=company)
		put("Customer Group", PERSON, customer_group_name=PERSON, lft=9001, rgt=9002)
		put("Email Template", PERSON, subject="Zz")
		put("Shop Web Page", PERSON, route="zz-spelling", content="Zz", published=1)
		put(
			"Product Review", "ZZ-REVIEW", variant=cls.red, item_style=STYLE_ITEM, rating=5, review_title=DISH
		)
		put("File", "zz-photo", file_name=f"{DISH}.png", file_url="/files/zz-photo.png", file_type="PNG")
		frappe.db.set_value(
			"File", "zz-photo", "owner", OWNER
		)  # Frappe lists somebody the files that are theirs
		put("Commera Menu", "zz-menu", title=PERSON, menu_type="Header", enabled=1, lft=9001, rgt=9002)
		put("Commera Collection", GROUP, title=GROUP, enabled=1, route_slug="zzcreme")
		put("Item", "ZZ-NOT-ONLINE", item_name=DISH, item_code="ZZ-NOT-ONLINE", is_sales_item=1)
		put("Pricing Rule", "ZZ-RULE", title=DISH, custom_applied_by_shop=1)
		put("Coupon Code", "ZZ-CARD", coupon_code="ZZCARD000001", coupon_type="Gift Card", customer=PERSON)
		put(
			"Commera Abandoned Checkout",
			"ABCH-ZZ001",
			status="Open",
			email="essais+ci-commera-buyer@neoemail.ch",
			customer_name=PERSON,
			last_activity_at=now,
		)
		bought = {
			"customer_name": PERSON,
			"company": company,
			"transaction_date": now.date(),
			"grand_total": 10,
		}
		put(
			"Quotation",
			"ZZ-QUOTE",
			quotation_to="Customer",
			party_name=PERSON,
			commera_is_b2b_quote=1,
			**bought,
		)
		put("Sales Order", "ZZ-ORDER", customer=PERSON, order_type="Shopping Cart", **bought)
		put(
			"Stock Ledger Entry",
			"ZZ-MOVE",
			item_code="ZZ-BLUE-S",
			warehouse=cls.warehouse,
			company=company,
			actual_qty=1,
			posting_date=now.date(),
			posting_datetime=now,
		)

	def check(self, searches: dict):
		"""Each search finds the name written another way, and not under the name of somebody else."""
		for place, (name, ask) in searches.items():
			with self.subTest(place):
				for typed in (name, *TYPED[name]):
					self.assertIn(name, str(ask(typed)), typed)
				self.assertNotIn(name, str(ask("zzmeier")), "another word finds it")

	# -- what a buyer, a reseller and a reseller's program look for -------------------------------------

	def test_the_buyers(self):
		self.check(
			{
				"the quick order": (
					DISH,
					lambda text: [
						DISH
						for style in quick_order.find_styles(text, 5)
						if style in (STYLE_ITEM, BLUE_STYLE_ITEM)
					],
				),
				"the products of a catalogue": (DISH, choice.search),
				"two words of a catalogue": (DISH, lambda text: choice.search(f"{text} zz-spell")),
				"a program": (
					PERSON,
					lambda text: [PERSON for row in partner_catalogue.find({"search": text}, 1, 5)[1]],
				),
			}
		)

	# -- what the merchant looks for --------------------------------------------------------------------

	def test_the_people(self):
		def by_card(text):
			cards = Register()
			return cards.select(cards.table.customer).where(cards.matches(text)).run()

		with acting_as(OWNER):
			self.check(
				{
					"the customers": (PERSON, customers.get_customers),
					"whose gift card": (PERSON, gift_cards.find_card_customers),
					"whose discount": (PERSON, lambda text: at("discounts.search_targets")("Customer", text)),
					"a delivery's supplier": (PERSON, inventory.search_suppliers),
					"a stock's supplier": (
						PERSON,
						lambda text: stock_sources.get_stock_link_options("Supplier", text),
					),
					"the checkouts left": (
						PERSON,
						lambda text: abandoned_checkouts.get_abandoned_checkouts(search=text),
					),
					"the quotes": (PERSON, lambda text: quotes.list_admin_quotes(search=text)),
					"the orders": (PERSON, lambda text: orders.get_orders(search=text)),
				}
			)
		self.check({"the gift cards": (PERSON, by_card)})

	def test_the_carts(self):
		cart = frappe._dict(key="zz", buyer=PERSON, email="essais+ci-commera-buyer@neoemail.ch")
		with (
			acting_as(OWNER),
			patch.object(neo_carts, "read_rows", return_value=[cart]),
			patch.object(neo_carts, "describe", side_effect=lambda rows: rows),
		):
			self.check({"the carts": (PERSON, neo_carts.list_carts)})

	def test_the_products_and_their_groups(self):
		with acting_as(OWNER):
			self.check(
				{
					"the products": (DISH, catalog.get_products),
					"the prices": (DISH, read_pricing_rows),
					"the prices, by the product": (DISH, lambda text: read_pricing_rows(f"{text} blue")),
					"the stock": (DISH, lambda text: inventory.get_inventory(search=text)),
					"the stock's movements": (DISH, lambda text: inventory.get_stock_movements(search=text)),
					"a product beside another": (DISH, product_sheet.search_sheet_products),
					"a discount's product": (DISH, lambda text: at("discounts.search_targets")("Item", text)),
					"what is not online yet": (DISH, erpnext_import.get_importable_items),
					"the categories": (DISH, catalog.get_categories),
					"the category of a product": (DISH, catalog.get_category_choices),
					"the category, by its accent": (GROUP, catalog.get_category_choices),
					"a discount's category": (
						DISH,
						lambda text: at("discounts.search_targets")("Item Group", text),
					),
					"a menu's category": (
						DISH,
						lambda text: at("navigation.get_link_options")("Item Group", text),
					),
					"a menu's product": (
						DISH,
						lambda text: at("navigation.get_link_options")("Style Attribute Configurator", text),
					),
					"a site menu's category": (DISH, site_menu_links.search_categories),
					"the collections": (GROUP, catalog.list_collections),
					"a menu's collection": (
						GROUP,
						lambda text: at("navigation.get_link_options")("Commera Collection", text),
					),
					"the products of a collection": (
						DISH,
						lambda text: catalog.get_collection_detail(GROUP, search=text),
					),
					"the discounts": (DISH, self.find_discounts),
				}
			)

	def find_discounts(self, text):
		rule = frappe.qb.DocType("Pricing Rule")
		narrowed = discounts.get_narrowing_condition(rule, text, None)
		return frappe.qb.from_(rule).select(rule.title).where(narrowed).run()

	def test_the_brands_and_the_pickers(self):
		with acting_as(OWNER):
			self.check(
				{
					"a product's brand": (PERSON, product_sheet.get_brand_choices),
					"the brand of many products": (PERSON, bulk_products.get_brand_choices),
					"a discount's brand": (
						PERSON,
						lambda text: at("discounts.search_targets")("Brand", text),
					),
					"a menu's brand": (PERSON, lambda text: at("navigation.get_link_options")("Brand", text)),
					"a site menu's brand": (PERSON, site_menu_links.search_brands),
					"a stock": (PERSON, lambda text: stock_sources.get_stock_link_options("Warehouse", text)),
					"a setting": (PERSON, lambda text: at("settings.get_link_options")("Warehouse", text)),
					"a provider's setting": (
						PERSON,
						lambda text: at("integrations.get_link_options")("Customer Group", text),
					),
					"an e-mail": (PERSON, at("customer_emails.get_email_template_options")),
					"a photo": (DISH, at("files.get_image_files")),
				}
			)

	def test_the_pages_the_menus_and_the_words(self):
		self.publish_languages("en", "fr")
		entry = frappe._dict(source=PERSON, value="", status="missing")
		with acting_as(OWNER):
			self.check(
				{
					"the pages": (PERSON, at("pages.get_pages")),
					"a menu's page": (
						PERSON,
						lambda text: at("navigation.get_link_options")("Shop Web Page", text),
					),
					"a theme's page": (
						PERSON,
						lambda text: at("theme_layout.get_preview_entries")(THEME, "page", text)["entries"],
					),
					"the menus": (PERSON, lambda text: at("menus.list_menus")(search=text)),
					"the reviews": (
						DISH,
						lambda text: at("reviews.get_reviews")(tab="unpublished", search=text),
					),
					"the translations": (DISH, lambda text: translations.search_translations("fr", text)),
					"a word of the shop": (
						PERSON,
						lambda text: PERSON if resources.matches_entry(entry, text, None) else "",
					),
				}
			)

	def test_the_lists_compared_in_python(self):
		collection = {"handle": "zz", "title": GROUP, "image": None}
		flow = {"title": PERSON, "enabled": 1}
		with (
			patch.object(preview_entries.catalog, "list_collections", return_value=[collection]),
			patch.object(google_taxonomy, "get_categories", return_value={"1": f"Zz > {GROUP}"}),
			patch.object(automations, "AUTOMATION_DOCTYPES", ("Customer",)),
			patch.object(automations, "_", return_value=PERSON),
			acting_as(OWNER),
		):
			self.check(
				{
					"a theme's collection": (
						GROUP,
						lambda text: at("theme_layout.get_preview_entries")(THEME, "products", text)[
							"entries"
						],
					),
					"Google's categories": (GROUP, google_taxonomy.search),
					"two words of Google's": (GROUP, lambda text: google_taxonomy.search(f"{text} zz")),
					"the automations": (
						PERSON,
						lambda text: automations.filter_flows([flow], tab="all", search=text, conditions=[]),
					),
				}
			)
			if frappe.db.exists("DocType", "Automation Flow"):  # Frappe 16
				self.check({"what an automation is about": (PERSON, self.find_automation_doctypes)})

	def find_automation_doctypes(self, text):
		return [PERSON for row in automations.search_automation_doctypes("DocType", text, "name", 0, 20)]
