# //// Neoffice — added file (no upstream equivalent): a product made in Commera is the item of the ERP (no hidden
# //// variants), it has its Website Item, and the publish switch and that item's flag are one thing.

import re
from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from erpnext.setup.doctype.item_group.item_group import ItemGroup
from erpnext.stock.utils import get_stock_balance
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.model.base_document import get_controller
from frappe.utils import flt
from frappe.utils.nestedset import get_root_of

from commera.api.admin import analytics_dashboard, inventory, neo_analytics, neo_inventory
from commera.api.admin.catalog import (
	SIZE_ATTRIBUTE,
	create_category,
	create_product,
	delete_product,
	get_attributes,
	get_new_product_defaults,
	get_product,
	save_product_options,
	set_product_published,
	set_restock_level,
	set_variant_published,
	update_product,
)
from commera.api.admin.variant_pricing import set_variant_prices
from commera.catalog.category_tree import add_item_group, add_taxonomy_item_groups, get_item_group_index
from commera.catalog.option_rules import ensure_attribute_exists  # //// Neoffice — see above

# //// Neoffice — these three moved out of api/admin/catalog.py in the upstream split (#865).
from commera.catalog.options import get_template_attributes
from commera.catalog.product_page import get_available_sizes
from commera.catalog.product_taxonomy import get_taxonomy
from commera.catalog.variants import STORE_COLLECTIONS, get_ecommerce_stock
from commera.commera.report.items_without_stock import items_without_stock
from commera.emails import back_in_stock
from commera.events import catalog_events
from commera.importers.erpnext_items import get_kind, get_option_attribute
from commera.platform.roles import COMMERA_ADMIN, add_commera_roles
from commera.search.record_builder import sizes_for_variants
from commera.tests.test_product_onboarding import ProductOnboardingTestCase
from commera.webshop_catalog import preflight
from commera.webshop_catalog.follow import sync_product

MERCHANT = "like-erp-merchant@example.com"


class ProductLikeErpTestCase(ProductOnboardingTestCase):
	# False for a class that reads no Website Item: it plays on a site without the webshop too, the CI's.
	needs_webshop = True

	def setUp(self):
		super().setUp()
		if self.needs_webshop and not preflight.is_webshop_installed():
			self.skipTest("This site has no webshop app, so no Website Item")
		ensure_attribute_exists("Color", "Red", "RED")
		# Opening stock is booked in the company of the warehouse, and ERPNext wants the default company's.
		company = frappe.defaults.get_defaults().get("company")
		self.warehouse = frappe.db.get_value("Warehouse", {"is_group": 0, "company": company}, "name")
		# The store sells from it, whatever warehouse the site's settings name.
		frappe.db.set_single_value("Commera Settings", "ecommerce_warehouse", self.warehouse)
		# What a migrate grants the role, on a site with the webshop.
		add_commera_roles()
		create_user(MERCHANT, COMMERA_ADMIN)
		self.as_merchant()
		self.addCleanup(frappe.set_user, "Administrator")
		# What a job commits here (the product that follows its Website Item) would stay for every test after this one.
		commit = patch.object(frappe.db, "commit")
		commit.start()
		self.addCleanup(commit.stop)

	def as_merchant(self):
		frappe.set_user(MERCHANT)

	def add(self, **kwargs):
		kwargs.setdefault("title", f"Like Erp {frappe.generate_hash(length=6).upper()}")
		kwargs.setdefault("category", self.item_group)
		return create_product(**kwargs)["name"]

	def website_item(self, item_code) -> dict | None:
		return frappe.db.get_value(
			"Website Item",
			{"item_code": item_code},
			["name", "published", "web_item_name", "description"],
			as_dict=True,
		)

	def published(self, item_code) -> int:
		return self.website_item(item_code).published

	def variants_of(self, item_template) -> list:
		return frappe.get_all("Item", filters={"variant_of": item_template}, pluck="name", order_by="name")

	def pages_of(self, item_template) -> dict:
		return dict(
			frappe.get_all(
				"Style Attribute Variant",
				filters={"item_style": item_template},
				fields=["attribute_value", "name"],
				as_list=True,
			)
		)

	def save_website_item(self, item_code, **values):
		"""As someone editing the Website Item form in the ERP."""
		frappe.set_user("Administrator")
		website_item = frappe.get_doc("Website Item", self.website_item(item_code).name)
		website_item.update(values)
		website_item.save()
		self.as_merchant()


class TestTheItemIsTheErps(ProductLikeErpTestCase):
	def test_a_simple_product_is_one_item_without_variants(self):
		item_code = self.add(price=12)

		self.assertEqual(frappe.db.get_value("Item", item_code, "has_variants"), 0)
		self.assertEqual(self.variants_of(item_code), [])
		self.assertEqual(get_template_attributes(item_code), [])
		[variant] = get_product(item_code)["variants"]
		self.assertEqual(len(variant["sizes"]), 1)

	def test_a_simple_product_takes_no_options(self):
		item_code = self.add(price=12)

		with self.assertRaises(frappe.ValidationError):
			save_product_options(item_code, add=[{"option": "Red", "size": "S"}], option_attribute="Color")

		self.assertEqual(self.variants_of(item_code), [])
		self.assertFalse(get_product(item_code)["can_edit_options"])

	def test_the_fields_of_the_window_reach_the_item(self):
		code = f"like-erp-{frappe.generate_hash(length=6).lower()}"
		uom = frappe.db.get_value("UOM", {"enabled": 1}, "name", order_by="name desc")

		item_code = self.add(
			item_code=code,
			description="A plain cup",
			is_stock_item=0,
			price=12,
			buying_price=5,
			stock_uom=uom,
		)

		item = frappe.get_doc("Item", item_code)
		self.assertEqual(item_code, code)
		self.assertNotEqual(item.item_name, code)
		self.assertEqual((item.is_stock_item, item.stock_uom), (0, uom))
		self.assertIn("A plain cup", get_product(item_code)["description"])
		self.assertEqual(flt(item.standard_rate), 12)
		self.assertEqual(
			flt(
				frappe.db.get_value(
					"Item Price",
					{"item_code": code, "price_list": self.default_price_list},
					"price_list_rate",
				)
			),
			12,
		)
		if not item.meta.has_field("buying_standard_rate"):
			return  # the field of the theme the ERP reads the purchase price from
		buying_list = frappe.db.get_single_value("Buying Settings", "buying_price_list")
		self.assertEqual(
			flt(
				frappe.db.get_value(
					"Item Price", {"item_code": code, "price_list": buying_list}, "price_list_rate"
				)
			),
			5,
		)

	def have_a_temporary_account(self):
		"""With one, ERPNext 16 counts an opening stock in by a Stock Reconciliation. The Swiss charts have none."""
		for company in frappe.get_all("Company", pluck="name"):
			kind = {"company": company, "account_type": "Temporary", "is_group": 0}
			if not frappe.db.exists("Account", kind):
				name = f"Temporary Opening {frappe.generate_hash(length=6)}"
				frappe.get_doc({"doctype": "Account", "name": name, "account_name": name, **kind}).db_insert()

	def test_a_stock_item_starts_with_its_opening_stock(self):
		self.have_a_temporary_account()
		item_code = self.add(
			is_stock_item=1, opening_stock=4, warehouse=self.warehouse, price=12, buying_price=5
		)

		self.assertEqual(flt(get_stock_balance(item_code, self.warehouse)), 4)
		# The stock is worth what it cost (5), not what it sells for (12).
		rates = frappe.get_all("Stock Ledger Entry", filters={"item_code": item_code}, pluck="incoming_rate")
		self.assertEqual([flt(rate) for rate in rates], [5.0])
		# Received by the document the merchant may create, whatever the chart of accounts of the company.
		vouchers = frappe.get_all(
			"Stock Ledger Entry", filters={"item_code": item_code}, pluck="voucher_type"
		)
		self.assertEqual(vouchers, ["Stock Entry"])

	def test_opening_stock_is_booked_against_the_stock_adjustment_account(self):
		"""Not against the purchase account the item's group carries."""
		company = frappe.db.get_value("Warehouse", self.warehouse, "company")
		adjustment = frappe.get_cached_value("Company", company, "stock_adjustment_account")
		purchases = frappe.db.get_value(
			"Account",
			{"company": company, "root_type": "Expense", "is_group": 0, "name": ["!=", adjustment]},
		)
		frappe.get_doc(
			{
				"doctype": "Item Default",
				"parent": self.item_group,
				"parenttype": "Item Group",
				"parentfield": "item_group_defaults",
				"company": company,
				"expense_account": purchases,
			}
		).db_insert()
		frappe.clear_document_cache("Item Group", self.item_group)

		item_code = self.add(opening_stock=2, warehouse=self.warehouse, price=12, buying_price=5)

		accounts = frappe.get_all("Stock Entry Detail", {"item_code": item_code}, pluck="expense_account")
		self.assertTrue(adjustment and purchases)
		self.assertEqual(accounts, [adjustment])

	def test_opening_stock_is_asked_what_it_cost_and_never_valued_at_the_price(self):
		title = f"Like Erp {frappe.generate_hash(length=6).upper()}"

		with self.assertRaises(frappe.ValidationError) as refused:
			self.add(title=title, opening_stock=4, warehouse=self.warehouse, price=12)

		self.assertIn(f"Enter what one {title} costs", str(refused.exception))
		self.assertFalse(frappe.db.exists("Item", title))
		for cost in (-3, float("nan"), float("inf")):
			with self.subTest(cost=cost), self.assertRaises(frappe.ValidationError):
				self.add(title=title, opening_stock=4, warehouse=self.warehouse, price=12, buying_price=cost)
			self.assertFalse(frappe.db.exists("Item", title))

	def test_an_amount_the_database_cannot_hold_is_refused_in_words(self):
		title = f"Like Erp {frappe.generate_hash(length=6).upper()}"
		stocked = {"opening_stock": 4, "warehouse": self.warehouse, "price": 12, "buying_price": 7}

		for amounts in (
			{"buying_price": "1e30"},
			{"price": 1e30},
			{"opening_stock": 1e30},
			{"opening_stock": 10000, "buying_price": 100000000},
		):
			with self.subTest(amounts=amounts):
				with self.assertRaisesRegex(frappe.ValidationError, "is too high"):
					self.add(title=title, **{**stocked, **amounts})
				self.assertFalse(frappe.db.exists("Item", title))

	def test_a_product_with_options_carries_only_the_chosen_attributes(self):
		item_code = self.add(options=[{"attribute": "Color", "values": ["Black", "White"]}], price=20)

		self.assertEqual(get_template_attributes(item_code), ["Color"])
		variants = self.variants_of(item_code)
		self.assertEqual(len(variants), 2)
		for variant in variants:
			self.assertEqual(
				frappe.get_all("Item Variant Attribute", filters={"parent": variant}, pluck="attribute"),
				["Color"],
			)

	def test_sizes_alone_add_no_hidden_option_to_the_item(self):
		item_code = self.add(options=[{"attribute": SIZE_ATTRIBUTE, "values": ["S", "M"]}], price=20)

		self.assertEqual(get_template_attributes(item_code), [SIZE_ATTRIBUTE])
		self.assertEqual(len(self.variants_of(item_code)), 2)

	def test_a_size_added_later_keeps_the_variant_already_sold(self):
		item_code = self.add(options=[{"attribute": "Color", "values": ["Black"]}], price=20)
		[first] = self.variants_of(item_code)

		save_product_options(item_code, add=[{"option": "Black", "size": "M"}])

		self.assertEqual(frappe.db.get_value("Item", first, "disabled"), 0)
		self.assertEqual(len(self.variants_of(item_code)), 2)
		for variant in self.variants_of(item_code):
			self.assertTrue(self.website_item(variant), variant)

	def test_a_code_already_taken_is_refused(self):
		code = f"like-erp-{frappe.generate_hash(length=6).lower()}"
		self.add(item_code=code)

		with self.assertRaises(frappe.DuplicateEntryError):
			self.add(item_code=code)


class TestEveryProductHasItsWebsiteItem(ProductLikeErpTestCase):
	def test_a_simple_product_has_one_that_is_not_online_yet(self):
		item_code = self.add(price=12)

		self.assertEqual(self.published(item_code), 0)

	def test_a_product_with_options_has_one_for_the_template_and_each_variant(self):
		item_code = self.add(options=[{"attribute": "Color", "values": ["Black", "White"]}], price=20)

		self.assertEqual(self.published(item_code), 0)
		for variant in self.variants_of(item_code):
			self.assertEqual(self.published(variant), 0, variant)

	def test_a_shop_cart_accepts_the_product(self):
		if "webshop" not in frappe.get_installed_apps():
			self.skipTest("The check is the webshop's own")
		from webshop.webshop.crud_events.quotation import validate_shopping_cart_items

		simple = self.add(price=12)
		options = self.add(options=[{"attribute": "Color", "values": ["Black"]}], price=20)
		rows = [
			frappe._dict(item_code=code, idx=idx)
			for idx, code in enumerate([simple, *self.variants_of(options)], 1)
		]

		validate_shopping_cart_items.execute(SimpleNamespace(order_type="Shopping Cart", items=rows))

	def test_deleting_the_product_takes_its_website_items(self):
		item_code = self.add(options=[{"attribute": "Color", "values": ["Black"]}], price=20)
		codes = [item_code, *self.variants_of(item_code)]

		frappe.set_user("Administrator")
		delete_product(item_code)

		self.assertEqual(frappe.get_all("Website Item", filters={"item_code": ["in", codes]}), [])
		self.assertFalse(frappe.db.exists("Item", item_code))

	def test_a_new_title_and_description_reach_the_website_item(self):
		item_code = self.add(price=12, description="Old words")
		title = f"Renamed {frappe.generate_hash(length=6)}"

		update_product(item_code, title=title, description="New words")

		website_item = self.website_item(item_code)
		self.assertEqual(website_item.web_item_name, title)
		self.assertIn("New words", get_product(item_code)["description"])

	def test_an_item_imported_from_erpnext_gets_one(self):
		from commera.importers import erpnext_items as erpnext_import

		frappe.set_user("Administrator")
		item = frappe.new_doc("Item")
		item.item_code = item.item_name = f"like-erp-import-{frappe.generate_hash(length=6).lower()}"
		item.item_group = self.item_group
		item.stock_uom = "Nos"
		item.insert()
		log = erpnext_import.create_configurator_log()

		erpnext_import.import_items([item.name], log.name, add_website_items=True)

		self.assertEqual(self.published(item.name), 0)


class TestOnlineIsOneThing(ProductLikeErpTestCase):
	def test_publishing_in_commera_publishes_the_website_item(self):
		item_code = self.add(price=12)

		set_product_published(item_code, 1)
		self.assertEqual(self.published(item_code), 1)

		set_product_published(item_code, 0)
		self.assertEqual(self.published(item_code), 0)

	def test_one_colour_online_publishes_the_template_and_that_colour_only(self):
		item_code = self.add(options=[{"attribute": "Color", "values": ["Black", "White"]}], price=20)
		black, white = (self.pages_of(item_code)[colour] for colour in ("Black", "White"))
		variant_of_page = dict(
			frappe.get_all(
				"Color Size Item",
				filters={"parent": ["in", [black, white]]},
				fields=["parent", "item_code"],
				as_list=True,
			)
		)

		set_variant_published(black, 1)

		self.assertEqual(self.published(item_code), 1)
		self.assertEqual(self.published(variant_of_page[black]), 1)
		self.assertEqual(self.published(variant_of_page[white]), 0)

	def test_a_variant_taken_off_sale_is_no_longer_online(self):
		item_code = self.add(options=[{"attribute": "Color", "values": ["Black", "White"]}], price=20)
		set_product_published(item_code, 1)
		white = self.pages_of(item_code)["White"]
		[sold] = frappe.get_all("Color Size Item", filters={"parent": white}, pluck="item_code")
		self.assertEqual(self.published(sold), 1)

		save_product_options(item_code, options=[{"attribute": "Color", "values": ["Black"]}])

		self.assertEqual(frappe.db.get_value("Item", sold, "disabled"), 1)
		self.assertEqual(self.published(sold), 0)
		self.assertEqual(self.published(item_code), 1)

	def test_ticking_the_website_item_publishes_the_pages(self):
		item_code = self.add(price=12)
		[page] = self.pages_of(item_code).values()

		self.save_website_item(item_code, published=1)
		self.assertEqual(frappe.db.get_value("Style Attribute Variant", page, "is_published"), 1)

		self.save_website_item(item_code, published=0)
		self.assertEqual(frappe.db.get_value("Style Attribute Variant", page, "is_published"), 0)

	def test_a_product_without_a_price_stays_offline_both_sides(self):
		item_code = self.add()
		[page] = self.pages_of(item_code).values()

		self.save_website_item(item_code, published=1)

		self.assertEqual(frappe.db.get_value("Style Attribute Variant", page, "is_published"), 0)
		self.assertEqual(self.published(item_code), 0)

	def test_an_empty_website_item_leaves_the_products_own_content(self):
		item_code = self.add(price=12)
		set_product_published(item_code, 1)
		frappe.set_user("Administrator")
		item = frappe.get_doc("Item", item_code)
		item.description = "Wash by hand"
		item.save()

		with patch.object(frappe.db, "commit"):
			sync_product(item_code)

		self.assertIn("Wash by hand", get_product(item_code)["description"])


class TestNoWriteBesideTheErp(ProductLikeErpTestCase):
	def get_vat_type(self) -> str:
		"""A VAT type of the site's categories (neoffice_wizard) that carries accounts."""
		if not frappe.get_meta("Item Group").has_field("default_tax"):
			self.skipTest("This site's categories have no VAT type")
		vat_type = frappe.db.get_value("Item Default", {"parenttype": "Easy Tax and Accounting"}, "parent")
		if not vat_type:
			self.skipTest("No VAT type with accounts on this site")
		return vat_type

	def accounts_of(self, item_group) -> list:
		return frappe.get_all(
			"Item Default",
			filters={"parent": item_group, "parenttype": "Item Group"},
			fields=["company", "income_account", "expense_account"],
			order_by="company",
		)

	def test_a_category_under_another_takes_its_vat_type_and_accounts(self):
		vat_type = self.get_vat_type()
		frappe.set_user("Administrator")
		parent = frappe.new_doc("Item Group")
		parent.item_group_name = f"Like Erp Parent {frappe.generate_hash(length=6)}"
		parent.parent_item_group = get_root_of("Item Group")
		parent.is_group = 1
		parent.default_tax = vat_type
		parent.insert()
		self.as_merchant()

		child = add_item_group(
			f"Like Erp Child {frappe.generate_hash(length=6)}", parent.name, parent.name, False
		)

		self.assertEqual(frappe.db.get_value("Item Group", child, "default_tax"), vat_type)
		self.assertTrue(self.accounts_of(child))
		self.assertEqual(self.accounts_of(child), self.accounts_of(parent.name))
		self.assertTrue(frappe.db.exists("Item Tax", {"parent": child, "parenttype": "Item Group"}))

	def test_a_category_of_the_store_takes_the_vat_type_above_it(self):
		self.get_vat_type()

		name = create_category(f"Like Erp Category {frappe.generate_hash(length=6)}")["name"]

		above = frappe.db.get_value("Item Group", STORE_COLLECTIONS, "default_tax")
		if not above:
			self.skipTest("The store's categories have no VAT type on this site")
		self.assertEqual(frappe.db.get_value("Item Group", name, "default_tax"), above)
		self.assertEqual(self.accounts_of(name), self.accounts_of(STORE_COLLECTIONS))

	def test_a_category_that_gets_sub_categories_is_saved_as_in_the_erp(self):
		taken = get_item_group_index().groups_by_path
		categories = get_taxonomy().categories
		for leaf in categories.values():
			middle = categories.get(leaf.parent)
			if middle and middle.parent and not {middle.path.casefold(), leaf.path.casefold()} & set(taken):
				break
		frappe.set_user("Administrator")
		group = add_taxonomy_item_groups(middle.id)
		self.assertEqual(frappe.db.get_value("Item Group", group, "is_group"), 0)

		with patch.object(ItemGroup, "on_update", autospec=True) as on_update:
			add_taxonomy_item_groups(leaf.id)

		self.assertIn(group, [call.args[0].name for call in on_update.call_args_list])
		self.assertEqual(frappe.db.get_value("Item Group", group, "is_group"), 1)

	def add_two_shades(self) -> tuple[str, dict]:
		item_template = self.add(price=10, options=[{"attribute": "Color", "values": ["Red", "Blue"]}])
		codes = {
			row.attribute_value: row.parent
			for row in frappe.get_all(
				"Item Variant Attribute",
				filters={"parent": ["in", self.variants_of(item_template)], "attribute": "Color"},
				fields=["parent", "attribute_value"],
			)
		}
		return item_template, codes

	def test_saving_options_leaves_off_what_the_erp_disabled(self):
		ensure_attribute_exists("Color", "Green", "GRN")
		item_template, codes = self.add_two_shades()
		frappe.set_user("Administrator")
		disabled = frappe.get_doc("Item", codes["Red"])
		disabled.disabled = 1
		disabled.save()
		self.as_merchant()

		save_product_options(item_template, add=[{"option": "Green", "size": "One Size"}])

		self.assertEqual(frappe.db.get_value("Item", codes["Red"], "disabled"), 1)

	@contextmanager
	def saved_documents(self, doctype):
		"""The names of the documents validated while inside: a write beside the document validates none."""
		controller = get_controller(doctype)
		saved = []
		validate = controller.validate

		def record(document):
			saved.append(document.name)
			validate(document)

		with patch.object(controller, "validate", record):
			yield saved

	def price_of(self, item_code) -> str:
		# The shop's list: the ERP keeps its own price of the item, on the list of its Selling Settings.
		return frappe.db.get_value(
			"Item Price", {"item_code": item_code, "price_list": self.default_price_list}, "name"
		)

	def test_a_price_for_all_variants_is_saved_on_the_price_document(self):
		item_template, codes = self.add_two_shades()

		with self.saved_documents("Item Price") as saved:
			set_variant_prices(item_template, default_rate=15, overwrite_existing=1)

		self.assertIn(self.price_of(codes["Red"]), saved)
		self.assertEqual(
			flt(frappe.db.get_value("Item Price", self.price_of(codes["Red"]), "price_list_rate")), 15
		)

	def test_a_price_of_one_variant_is_saved_on_the_price_document(self):
		item_template, codes = self.add_two_shades()
		page = self.pages_of(item_template)["Red"]

		with self.saved_documents("Item Price") as saved:
			variant = frappe.get_doc("Style Attribute Variant", page)
			variant.save_size_prices([{"item_code": codes["Red"], "default_rate": 17}])

		self.assertIn(self.price_of(codes["Red"]), saved)
		self.assertEqual(
			flt(frappe.db.get_value("Item Price", self.price_of(codes["Red"]), "price_list_rate")), 17
		)

	def test_a_restock_level_is_saved_on_each_item(self):
		item_template, codes = self.add_two_shades()

		with self.saved_documents("Item") as saved:
			set_restock_level(item_template, 4)

		self.assertEqual(flt(frappe.db.get_value("Item", codes["Red"], "safety_stock")), 4)
		self.assertIn(codes["Red"], saved)


class TestStockComesInThroughTheErp(ProductLikeErpTestCase):
	def in_the_shop(self, item_code) -> float:
		warehouse = frappe.db.get_single_value("Commera Settings", "ecommerce_warehouse")
		return flt(frappe.db.get_value("Bin", {"item_code": item_code, "warehouse": warehouse}, "actual_qty"))

	def make_supplier(self) -> str:
		frappe.set_user("Administrator")
		supplier = frappe.new_doc("Supplier")
		supplier.supplier_name = f"Like Erp Supplier {frappe.generate_hash(length=6)}"
		supplier.supplier_group = frappe.db.get_value("Supplier Group", {"is_group": 0})
		supplier.insert()
		self.as_merchant()
		return supplier.name

	def entry_rate(self, result) -> float:
		[entry] = result["stock_entries"]
		self.assertEqual(frappe.db.get_value("Stock Entry", entry, "docstatus"), 1)
		return flt(frappe.db.get_value("Stock Entry Detail", {"parent": entry}, "basic_rate"))

	def test_stock_never_comes_in_at_zero(self):
		item_code = self.add(price=10)

		with self.assertRaisesRegex(frappe.ValidationError, "zero"):
			inventory.receive_stock({item_code: 3})

		self.assertEqual(self.in_the_shop(item_code), 0)

	def test_without_a_supplier_a_stock_entry_takes_the_typed_cost(self):
		item_code = self.add(price=10)

		result = inventory.receive_stock({item_code: 3}, {item_code: 4})

		self.assertEqual(self.entry_rate(result), 4)
		self.assertEqual(self.in_the_shop(item_code), 3)

	def test_a_cost_not_typed_is_the_buying_price(self):
		item_code = self.add(price=10)
		price_list = frappe.db.get_single_value("Buying Settings", "buying_price_list")
		if not price_list:
			self.skipTest("No buying price list on this site")
		frappe.set_user("Administrator")
		price = frappe.new_doc("Item Price")
		price.update({"item_code": item_code, "price_list": price_list, "price_list_rate": 6})
		price.insert()
		self.as_merchant()

		self.assertEqual(flt(inventory.get_receive_costs([item_code]).get(item_code)), 6)
		self.assertEqual(self.entry_rate(inventory.receive_stock({item_code: 1})), 6)

	def test_goods_from_a_supplier_come_in_on_a_purchase_receipt(self):
		item_code = self.add(price=10)
		supplier = self.make_supplier()

		found = inventory.search_suppliers("Like Erp Supplier")
		result = inventory.receive_stock({item_code: 2}, {item_code: 4}, supplier=supplier)

		self.assertIn(supplier, [row["value"] for row in found])
		receipt = frappe.db.get_value(
			"Purchase Receipt", result["purchase_receipt"], ["docstatus", "supplier"], as_dict=True
		)
		self.assertEqual((receipt.docstatus, receipt.supplier), (1, supplier))
		row_filters = {"parent": result["purchase_receipt"]}
		self.assertEqual(flt(frappe.db.get_value("Purchase Receipt Item", row_filters, "rate")), 4)
		self.assertEqual(self.in_the_shop(item_code), 2)


class TestWhatTheScreenTestFound(ProductLikeErpTestCase):
	def shop_warehouse(self) -> str:
		return frappe.db.get_single_value("Commera Settings", "ecommerce_warehouse")

	def make_default_of_the_erp(self, company, warehouse):
		"""ERPNext 15 keeps its default warehouse in the Stock Settings, ERPNext 16 on the company."""
		place = ("Company", company)
		if frappe.get_meta("Stock Settings").has_field("default_warehouse"):
			place = ("Stock Settings", "Stock Settings")
		before = frappe.db.get_value(*place, "default_warehouse")
		frappe.db.set_value(*place, "default_warehouse", warehouse)
		self.addCleanup(frappe.db.set_value, *place, "default_warehouse", before)

	def test_a_new_product_starts_in_the_warehouse_the_store_sells_from(self):
		shop = self.shop_warehouse()
		company = frappe.db.get_value("Warehouse", shop, "company")
		other = frappe.db.get_value("Warehouse", {"is_group": 0, "company": company, "name": ["!=", shop]})
		self.make_default_of_the_erp(company, other)

		offered = get_new_product_defaults()["warehouse"]
		item_code = self.add(price=10, opening_stock=3, buying_price=4)

		self.assertEqual(offered, shop)
		self.assertEqual(get_stock_balance(item_code, shop), 3)

	def add_red_in_two_sizes(self) -> tuple[str, str, str, str]:
		options = [
			{"attribute": "Color", "values": ["Red"]},
			{"attribute": SIZE_ATTRIBUTE, "values": ["S", "M"]},
		]
		item_template = self.add(price=10, options=options)
		set_product_published(item_template, 1)
		page = self.pages_of(item_template)["Red"]
		small, medium = [row["item_code"] for row in sizes_for_variants([page])[page]]
		return item_template, page, small, medium

	def offered(self, page) -> set:
		sizes = get_available_sizes(frappe.get_doc("Style Attribute Variant", page), self.shop_warehouse())
		return {row["item_code"] for row in sizes}

	def test_a_size_unticked_in_the_erp_leaves_the_store(self):
		item_template, page, small, medium = self.add_red_in_two_sizes()

		self.save_website_item(small, published=0)
		save_product_options(item_template, add=[{"option": "Blue", "size": "S"}])

		self.assertEqual(self.published(small), 0)
		self.assertEqual(self.offered(page), {medium})
		self.assertEqual([row["item_code"] for row in sizes_for_variants([page])[page]], [medium])

		self.save_website_item(small, published=1)

		self.assertEqual(self.offered(page), {small, medium})

	def test_a_size_added_to_an_online_page_is_offered(self):
		item_template, page, small, medium = self.add_red_in_two_sizes()

		save_product_options(item_template, add=[{"option": "Red", "size": "L"}])

		[large] = set(self.variants_of(item_template)) - {small, medium}
		self.assertEqual(self.published(large), 1)
		self.assertEqual(self.offered(page), {small, medium, large})

	def test_a_size_disabled_in_the_erp_is_not_offered(self):
		_template, page, small, medium = self.add_red_in_two_sizes()
		frappe.set_user("Administrator")
		item = frappe.get_doc("Item", small)
		item.disabled = 1
		item.save()

		self.assertEqual(self.offered(page), {medium})

	def test_a_form_left_open_does_not_write_the_former_address_back(self):
		item_code = self.add(price=10)
		frappe.set_user("Administrator")
		website_item = frappe.get_doc("Website Item", self.website_item(item_code).name)
		website_item.published = 1
		website_item.save()
		with patch.object(frappe.db, "commit"):
			sync_product(item_code)
		address = frappe.db.get_value("Website Item", website_item.name, "route")

		website_item.published = 0  # the same form, still holding the address it was opened with
		website_item.save()

		self.assertTrue(address.startswith("products/"))
		self.assertEqual(frappe.db.get_value("Website Item", website_item.name, "route"), address)
		self.assertFalse(frappe.db.exists("Website Route Redirect", {"source": re.escape(address)}))

	def title_of_the_page(self, item_template) -> str:
		[page] = self.pages_of(item_template).values()
		return frappe.db.get_value("Style Attribute Variant", page, "display_name")

	def test_a_title_changed_offline_is_the_one_the_page_shows(self):
		item_code = self.add(price=10)
		title = f"Like Erp Renamed {frappe.generate_hash(length=6)}"

		update_product(item_code, title=title)

		self.assertEqual(self.title_of_the_page(item_code), title)

	def test_a_title_written_on_the_page_stays(self):
		item_code = self.add(price=10)
		[page] = self.pages_of(item_code).values()
		frappe.db.set_value("Style Attribute Variant", page, "display_name", "Written On The Page")

		update_product(item_code, title=f"Like Erp Renamed {frappe.generate_hash(length=6)}")

		self.assertEqual(self.title_of_the_page(item_code), "Written On The Page")


class TestAGroupOfWarehousesAsTheStores(ProductLikeErpTestCase):
	"""The store sells what every warehouse under its group holds, as the shop page counts it."""

	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		self.company = frappe.db.get_value("Warehouse", self.warehouse, "company")
		tag = frappe.generate_hash(length=6)
		self.group = self.make_warehouse(f"Like Erp Shop {tag}", is_group=1)
		self.front = self.make_warehouse(f"Like Erp Front {tag}", parent_warehouse=self.group)
		self.back = self.make_warehouse(f"Like Erp Back {tag}", parent_warehouse=self.group)
		frappe.db.set_single_value("Commera Settings", "ecommerce_warehouse", self.group)
		self.as_merchant()

	def make_warehouse(self, warehouse_name, **values) -> str:  # role-check: ok the warehouses of the test
		doc = frappe.get_doc(
			{"doctype": "Warehouse", "warehouse_name": warehouse_name, "company": self.company, **values}
		)
		return doc.insert(ignore_permissions=True).name

	def add_with_stock(self, front=2, back=3) -> str:
		item_code = self.add(price=10)
		for warehouse, qty in ((self.front, front), (self.back, back)):
			self.book(item_code, warehouse, qty)
		return item_code

	def book(self, item_code, warehouse, qty):  # role-check: ok stock already in the two warehouses
		frappe.set_user("Administrator")
		entry = frappe.get_doc(
			{
				"doctype": "Stock Entry",
				"stock_entry_type": "Material Receipt",
				"company": self.company,
				"items": [{"item_code": item_code, "t_warehouse": warehouse, "qty": qty, "basic_rate": 4}],
			}
		)
		entry.insert()
		entry.submit()
		self.as_merchant()

	def booked_in(self, item_code) -> set:
		return set(frappe.get_all("Stock Ledger Entry", filters={"item_code": item_code}, pluck="warehouse"))

	def test_the_product_screens_add_up_the_warehouses_under_the_group(self):
		item_code = self.add_with_stock()

		self.assertEqual(get_ecommerce_stock([item_code]), {item_code: 5})
		[variant] = get_product(item_code)["variants"]
		self.assertEqual([size["stock"] for size in variant["sizes"]], [5])

	def test_the_inventory_adds_up_the_warehouses_under_the_group(self):
		item_code = self.add_with_stock()

		[row] = inventory.get_inventory(search=item_code)["rows"]
		self.assertEqual(row["stock"], 5)
		self.assertEqual(inventory.get_inventory(search=item_code, availability="out")["rows"], [])

	def test_the_reports_add_up_the_warehouses_under_the_group(self):
		item_code = self.add_with_stock()

		stocks = {row[0]: row[4] for row in neo_analytics.read_stock_rows()}
		self.assertEqual(stocks[item_code], 5)
		# Offline with stock in hand: the report names it, with what the two warehouses hold.
		set_product_published(item_code, 0)
		reported = {row["item_style"]: row["available_qty"] for row in items_without_stock.get_data()}
		self.assertEqual(reported.get(item_code), 5)

	def test_the_movements_are_those_of_the_warehouses_under_the_group(self):
		item_code = self.add_with_stock()

		moved = [row for row in inventory.get_stock_movements()["rows"] if row["sku"] == item_code]
		self.assertEqual(len(moved), 2)
		today = frappe.utils.today()
		self.assertEqual(analytics_dashboard.get_stock_movement(today, today)["on_hand"][-1], 5)

	def test_opening_stock_goes_into_a_warehouse_of_the_group(self):
		offered = get_new_product_defaults()["warehouse"]
		item_code = self.add(price=10, opening_stock=3, buying_price=4)

		self.assertIn(offered, (self.front, self.back))
		self.assertEqual(self.booked_in(item_code), {offered})
		self.assertEqual(get_ecommerce_stock([item_code]), {item_code: 3})

	def test_a_delivery_is_received_into_a_warehouse_of_the_group(self):
		item_code = self.add(price=10)

		inventory.receive_stock({item_code: 4}, {item_code: 6})

		self.assertTrue(self.booked_in(item_code) <= {self.front, self.back})
		self.assertEqual(get_ecommerce_stock([item_code]), {item_code: 4})

	def test_a_movement_under_the_group_is_the_stores(self):
		entry = SimpleNamespace(
			warehouse=self.back,
			item_code="X",
			voucher_type="Stock Entry",
			voucher_no="X",
			actual_qty=1,
			is_cancelled=0,
		)

		with patch.object(catalog_events, "add_changed_items") as announced:
			catalog_events.on_stock_ledger_entry_insert(entry)
		restocked = set()
		with patch.object(back_in_stock, "get_transaction_batch", return_value=restocked):
			back_in_stock.send_product_back_in_stock_email(entry, None)

		announced.assert_called_once_with(["X"])
		self.assertEqual(restocked, {"X"})

	def test_goods_held_under_the_group_for_another_stocks_line_are_counted(self):
		item_code = self.add(price=10)
		outside = frappe.db.get_value(
			"Warehouse", {"is_group": 0, "name": ["not in", (self.front, self.back)]}
		)
		# The two rows alone: the reader joins them, and no order is needed to say what it counts.
		line = frappe.new_doc("Sales Order Item")
		line.update({"name": frappe.generate_hash(length=12), "item_code": item_code, "warehouse": outside})
		line.db_insert()
		held = frappe.new_doc("Stock Reservation Entry")
		held.update(
			{
				"name": frappe.generate_hash(length=12),
				"item_code": item_code,
				"warehouse": self.back,
				"voucher_type": "Sales Order",
				"voucher_detail_no": line.name,
				"reserved_qty": 2,
				"status": "Reserved",
				"docstatus": 1,
			}
		)
		held.db_insert()

		self.assertEqual(neo_inventory.read_held_for_other_lines([item_code]), {item_code: 2})


def list_values(attribute: str, values: list) -> None:
	"""List these values in this order: a site may already have the attribute, with other values."""
	doc = frappe.get_doc("Item Attribute", attribute)
	listed = {row.attribute_value for row in doc.item_attribute_values}
	for value, abbr in values:
		if value not in listed:
			doc.append("item_attribute_values", {"attribute_value": value, "abbr": abbr})
	doc.save()


class TestAShopNamesItsSizesInItsLanguage(ProductLikeErpTestCase):
	"""An attribute designated as the sizes is one, whatever the shop calls it."""

	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		ensure_attribute_exists("Couleur", "Rouge", "ROU")
		tag = frappe.generate_hash(length=5)
		# The attribute lists the small one first: the order every screen shows them in.
		self.small, self.large = f"Petit {tag}", f"Grand {tag}"
		ensure_attribute_exists("Taille", self.small, f"P{tag}")
		list_values("Taille", [(self.small, f"P{tag}"), (self.large, f"G{tag}")])
		# The shop says what its attributes are: a name says nothing.
		frappe.db.set_value("Item Attribute", "Taille", "custom_shop_option_kind", "Size")
		frappe.db.set_value("Item Attribute", "Couleur", "custom_shop_option_kind", "Colour")
		self.as_merchant()

	def add_in_sizes(self, *colours) -> str:
		options = [{"attribute": "Taille", "values": [self.large, self.small]}]
		if colours:
			options.insert(0, {"attribute": "Couleur", "values": list(colours)})
		return self.add(price=10, options=options)

	def test_a_product_in_sizes_only_has_one_page(self):
		template = self.add_in_sizes()

		self.assertEqual(list(self.pages_of(template)), ["Standard"])
		self.assertEqual(get_template_attributes(template), ["Taille"])

	def test_the_sizes_are_listed_in_the_order_of_their_attribute(self):
		template = self.add_in_sizes()

		self.assertEqual(get_product(template)["size_order"], [self.small, self.large])

	def test_its_options_are_edited_from_the_store(self):
		template = self.add_in_sizes("Rouge")

		self.assertTrue(get_product(template)["can_edit_options"])
		save_product_options(template, remove=[{"option": "Rouge", "size": self.large}])

		self.assertEqual(
			frappe.db.get_value("Item", {"variant_of": template, "disabled": 1}, "variant_of"), template
		)

	def test_the_attribute_is_offered_as_a_size_not_as_the_pages(self):
		rows = {row["name"]: row for row in get_attributes()}

		self.assertTrue(rows["Taille"]["is_size"])
		self.assertFalse(rows["Taille"]["is_option"])
		self.assertFalse(rows["Couleur"]["is_size"])

	def test_an_item_of_the_erp_is_imported_with_a_page_per_colour(self):
		kind = get_kind(True, ["Taille", "Couleur"])

		self.assertEqual(kind, "colour_size")
		self.assertEqual(get_option_attribute(kind, ["Taille", "Couleur"]), "Couleur")
		self.assertEqual(get_kind(True, ["Taille"]), "size_only")
