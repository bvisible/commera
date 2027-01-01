# //// Neoffice — added file (no upstream equivalent)
# Delivery options priced by an ERP Shipping Rule: weight, size, amount, countries and VAT as the rule has them.

import unittest
from unittest.mock import patch

import frappe
from erpnext.accounts.doctype.shipping_rule.shipping_rule import ShippingRule
from frappe.custom.doctype.custom_field.custom_field import create_custom_field
from frappe.tests import IntegrationTestCase
from frappe.utils import CallbackManager
from frappe.utils.data import flt

from commera.api.admin.delivery_options import get_delivery_options
from commera.checkout.charges import set_delivery_charge_row
from commera.checkout.delivery import (
	find_option,
	get_cart_parcels,
	get_quoted_options,
	is_delivery_unavailable,
)
from commera.checkout.refusals import CheckoutPriceChangedError  # //// Neoffice — moved by upstream
from commera.checkout.review import validate_delivery_available  # //// Neoffice — moved by upstream
from commera.checkout.summary import get_charge_summary
from commera.checkout.totals import (
	apply_delivery_option,
	drop_undeliverable_shipping_rule,
	reprice_selected_option,
)
from commera.shipping.item_specs import get_shipping_specs
from commera.shipping.pricing import get_enabled_services
from commera.shipping.providers import use_providers
from commera.shipping.rule_price import CONSTRAINT_METHOD, CONSTRAINTS, get_rule_rows
from commera.shipping.rule_services import create_missing_rule_services
from commera.webshop_catalog import migration

# Weight, size and price brackets are our ERPNext fork's: upstream ERPNext has no such mode.
HAS_CONSTRAINTS = hasattr(ShippingRule, "get_shipping_amount_from_multiple_constraints")


def get_company() -> str:
	return frappe.db.exists("Company", "Lifestyle Demo") or frappe.defaults.get_global_default("company")


def get_account(root_type: str, account_type: str | None = None) -> str:
	filters = {"company": get_company(), "is_group": 0, "root_type": root_type}
	if account_type:
		filters["account_type"] = account_type
	return frappe.db.get_value("Account", filters, "name")


def make_rule(calculate_based_on: str = "Net Total", conditions=(), countries=(), **fields):
	rule = frappe.new_doc("Shipping Rule")
	rule.update(
		{
			"label": f"_Test Rule {frappe.generate_hash(length=6)}",
			"shipping_rule_type": "Selling",
			"calculate_based_on": calculate_based_on,
			"company": get_company(),
			"account": get_account("Expense"),
			"cost_center": frappe.db.get_value("Cost Center", {"company": get_company(), "is_group": 0}),
			**fields,
		}
	)
	for condition in conditions:
		rule.append("conditions", condition)
	for country in countries:
		rule.append("countries", {"country": country})
	return rule.insert(ignore_permissions=True)


def get_service(rule) -> dict | None:
	return frappe.db.get_value(
		"Shipping Service", {"custom_shipping_rule": rule.name}, ["name", "enabled"], as_dict=True
	)


def band(from_value: float, to_value: float, amount: float) -> dict:
	return {"from_value": from_value, "to_value": to_value, "shipping_amount": amount}


class RuleServiceTestCase(IntegrationTestCase):
	def setUp(self):
		self.enterContext(use_providers({}))
		self.addCleanup(get_enabled_services.clear_cache)
		# Only the options this test makes may answer for the cart.
		for name in frappe.get_all("Shipping Service", filters={"enabled": 1}, pluck="name"):
			frappe.db.set_value("Shipping Service", name, "enabled", 0)
		get_enabled_services.clear_cache()
		self.set_store_rule(None)

		self.customer = self.insert(
			{
				"doctype": "Customer",
				"customer_name": f"_Test Rule Customer {frappe.generate_hash(length=6)}",
				"customer_type": "Individual",
				# Named here: the site's default group is whatever the last test module left.
				"customer_group": frappe.db.get_value("Customer Group", {"is_group": 0}, "name"),
			}
		)
		address = frappe.get_doc(
			{
				"doctype": "Address",
				"address_title": "_Test Rule Address",
				"address_type": "Shipping",
				"address_line1": "Rue du Test 1",
				"city": "Sion",
				"country": "Switzerland",
				"pincode": "1950",
				"links": [{"link_doctype": "Customer", "link_name": self.customer}],
			}
		)
		self.address = address.insert(ignore_permissions=True).name
		self.item = self.make_item()

	def make_vat_account(self) -> str:
		# A site fresh from the wizard has no account of type Tax to put on a VAT template.
		parent = frappe.db.get_value("Account", get_account("Liability"), "parent_account")
		return self.insert(
			{
				"doctype": "Account",
				"account_name": f"_Test VAT {frappe.generate_hash(length=6)}",
				"parent_account": parent,
				"company": get_company(),
				"account_type": "Tax",
			}
		)

	def insert(self, values: dict) -> str:
		return frappe.get_doc(values).insert(ignore_permissions=True).name

	def set_store_rule(self, rule: str | None):
		previous = frappe.db.get_single_value("Commera Settings", "shipping_rule")
		frappe.db.set_single_value("Commera Settings", "shipping_rule", rule)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")
		return previous

	def make_item(self, **fields) -> str:
		name = self.insert(
			{
				"doctype": "Item",
				"item_code": f"_Test Rule Item {frappe.generate_hash(length=6)}",
				"item_group": frappe.get_all("Item Group", {"is_group": 0}, pluck="name", limit=1)[0],
				"stock_uom": "Nos",
				"is_stock_item": 0,
				**fields,
			}
		)
		self.give_webshop_page(name)
		return name

	def give_webshop_page(self, item_code: str):
		# A product sold on the site has its Website Item: the webshop app, where installed, refuses a cart without one.
		if "webshop" not in frappe.get_installed_apps():
			return
		from webshop.webshop.doctype.website_item.website_item import make_website_item

		make_website_item(frappe.get_doc("Item", item_code))

	def make_quotation(self, rate: float = 80, qty: float = 1, item: str | None = None):
		quotation = frappe.new_doc("Quotation")
		quotation.quotation_to = "Customer"
		quotation.party_name = self.customer
		quotation.company = get_company()
		quotation.order_type = "Shopping Cart"
		quotation.currency = frappe.get_cached_value("Company", get_company(), "default_currency")
		quotation.conversion_rate = 1
		quotation.shipping_address_name = self.address
		quotation.append("items", {"item_code": item or self.item, "qty": qty, "rate": rate})
		quotation.insert(ignore_permissions=True)
		return quotation

	def get_option(self, quotation, rule) -> dict | None:
		title = get_service(rule).name
		return next((option for option in get_quoted_options(quotation) if option["title"] == title), None)

	def choose(self, quotation, rule):
		apply_delivery_option(quotation, find_option(quotation, get_service(rule).name))

	def get_delivery_rows(self, quotation) -> list:
		return [row for row in quotation.taxes if row.get("commera_cart_charge") == "delivery"]


class TestRuleServices(RuleServiceTestCase):  # role-check: ok the shop writes the cart, not the shopper
	def test_a_new_selling_rule_is_offered_as_a_delivery_option(self):
		rule = make_rule("Fixed", shipping_amount=9)

		service = get_service(rule)

		self.assertEqual(service.name, rule.label)
		self.assertEqual(service.enabled, 1)

	def test_the_merchant_reads_the_price_of_a_fixed_rule_and_of_no_other(self):
		paid, free = make_rule("Fixed", shipping_amount=9), make_rule("Fixed", shipping_amount=0)
		by_amount = make_rule(conditions=[band(0, 1000, 9)])
		currency = frappe.get_cached_value("Company", get_company(), "default_currency")

		prices = {option["name"]: option["fixed_price"] for option in get_delivery_options()["options"]}

		self.assertEqual(prices[get_service(paid).name], {"amount": 9, "currency": currency})
		self.assertEqual(prices[get_service(free).name], {"amount": 0, "currency": currency})
		self.assertIsNone(prices[get_service(by_amount).name])

	def test_a_rule_of_another_company_is_no_option_of_the_shop(self):
		other = frappe.db.get_value("Company", {"name": ["!=", get_company()]}, "name")
		if not other:
			self.skipTest("the site has one company")
		previous = frappe.db.get_single_value("Commera Settings", "company")
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")
		self.addCleanup(frappe.db.set_single_value, "Commera Settings", "company", previous)
		frappe.db.set_single_value("Commera Settings", "company", other)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

		rule = make_rule(conditions=[band(0, 1000, 9)])

		self.assertIsNone(get_service(rule))

	def test_a_buying_rule_gets_no_delivery_option(self):
		rule = make_rule("Fixed", shipping_amount=9, shipping_rule_type="Buying")

		self.assertIsNone(get_service(rule))

	def test_a_rule_whose_bands_price_other_options_is_no_option_itself(self):
		other = make_rule("Fixed", shipping_amount=9)

		table = make_rule(conditions=[{**band(0, 100, 5), "shipping_service": get_service(other).name}])

		self.assertIsNone(get_service(table))

	def test_unticking_the_rule_takes_its_option_off_checkout(self):
		rule = make_rule("Fixed", shipping_amount=9)
		quotation = self.make_quotation()
		self.assertIsNotNone(self.get_option(quotation, rule))

		rule.custom_offer_in_shop = 0
		rule.save(ignore_permissions=True)

		self.assertEqual(get_service(rule).enabled, 0)
		self.assertIsNone(self.get_option(quotation, rule))

	def test_deleting_a_rule_is_not_blocked_by_its_option(self):
		rule = make_rule("Fixed", shipping_amount=9)
		title = get_service(rule).name

		frappe.delete_doc("Shipping Rule", rule.name, ignore_permissions=True)

		self.assertEqual(frappe.db.get_value("Shipping Service", title, "enabled"), 0)

	def test_a_rule_made_again_under_the_same_name_takes_its_option_back(self):
		label = f"_Test Again {frappe.generate_hash(length=6)}"
		first = make_rule("Fixed", shipping_amount=9, label=label)
		title = get_service(first).name

		for amount in (10, 11, 12):
			frappe.delete_doc("Shipping Rule", first.name, ignore_permissions=True)
			self.assertFalse(frappe.db.get_value("Shipping Service", title, "enabled"))
			first = make_rule("Fixed", shipping_amount=amount, label=label)

			self.assertEqual(get_service(first), {"name": title, "enabled": 1})
			self.assertEqual(flt(self.get_option(self.make_quotation(), first)["amount"]), amount)
		self.assertEqual(frappe.db.count("Shipping Service", {"title": ["like", f"{label}%"]}), 1)

	def test_the_text_of_the_deleted_rule_goes_and_the_shops_own_stays(self):
		if not frappe.get_meta("Shipping Rule").has_field("description"):
			self.skipTest("the Shipping Rule of this site has no text")
		label = f"_Test Words {frappe.generate_hash(length=6)}"
		rule = make_rule("Fixed", shipping_amount=9, label=label, description="Free above 100")
		title = get_service(rule).name
		frappe.delete_doc("Shipping Rule", rule.name, ignore_permissions=True)
		rule = make_rule("Fixed", shipping_amount=9, label=label)
		self.assertFalse(frappe.db.get_value("Shipping Service", title, "description"))

		frappe.db.set_value("Shipping Service", title, "description", "Two working days")
		frappe.delete_doc("Shipping Rule", rule.name, ignore_permissions=True)
		make_rule("Fixed", shipping_amount=9, label=label)

		self.assertEqual(frappe.db.get_value("Shipping Service", title, "description"), "Two working days")

	def test_an_option_the_shop_made_itself_is_not_taken(self):
		label = f"_Test Own {frappe.generate_hash(length=6)}"
		own = {"doctype": "Shipping Service", "title": label, "enabled": 0, "backup_charge": 7}
		self.insert(own)
		self.insert({**own, "title": f"{label} - {get_company()}"})

		rule = make_rule("Fixed", shipping_amount=9, label=label)

		self.assertEqual(get_service(rule), {"name": f"{label} - {get_company()} 2", "enabled": 1})
		self.assertEqual(
			frappe.db.get_value("Shipping Service", label, ["enabled", "custom_shipping_rule"]), (0, None)
		)

	def test_an_option_the_shop_prices_by_bands_is_not_taken(self):
		label = f"_Test Band {frappe.generate_hash(length=6)}"
		self.insert({"doctype": "Shipping Service", "title": label, "enabled": 0})
		make_rule(conditions=[{**band(0, 100, 5), "shipping_service": label}])

		rule = make_rule("Fixed", shipping_amount=9, label=label)

		self.assertEqual(get_service(rule).name, f"{label} - {get_company()}")
		self.assertFalse(frappe.db.get_value("Shipping Service", label, "enabled"))

	def test_an_option_taken_back_is_not_said_to_be_made(self):
		label = f"_Test Back {frappe.generate_hash(length=6)}"
		rule = make_rule("Fixed", shipping_amount=9, label=label)
		title = get_service(rule).name
		frappe.db.set_value("Shipping Service", title, {"enabled": 0, "custom_shipping_rule": None})

		self.assertNotIn(title, create_missing_rule_services())

		self.assertEqual(get_service(rule), {"name": title, "enabled": 1})

	def test_a_list_read_before_the_change_is_final_does_not_outlive_it(self):
		for outcome in ("after_commit", "after_rollback"):
			with self.subTest(outcome=outcome):
				finished = CallbackManager()
				with patch.object(frappe.db, outcome, finished):
					rule = make_rule("Fixed", shipping_amount=9)
				title = get_service(rule).name
				# A visitor reads the options while the change is still open, and the list is kept for an hour.
				self.assertIn(title, [service["name"] for service in get_enabled_services()])
				frappe.db.set_value("Shipping Service", title, "enabled", 0)

				finished.run()

				self.assertNotIn(title, [service["name"] for service in get_enabled_services()])


class TestTheListOfOptions(RuleServiceTestCase):  # role-check: ok nobody acts, the list is read
	"""The options are kept an hour in Redis. One left behind names a rule that is gone, and every cart then fails."""

	def names(self) -> set[str]:
		return {service["custom_shipping_rule"] for service in get_enabled_services()}

	def read_by_another_request(self, services: list[dict]):
		"""It still sees the options as they were before the change is kept, and puts them back for an hour."""
		frappe.cache.delete_keys("commera.shipping.pricing.get_enabled_services")
		with patch("commera.shipping.audience.attach_audience", return_value=services):
			get_enabled_services()

	def test_a_deleted_rule_leaves_the_list_once_its_deletion_is_kept(self):
		rule = make_rule("Fixed", shipping_amount=9).name
		before = get_enabled_services()
		frappe.db.after_commit.reset()

		frappe.delete_doc("Shipping Rule", rule, ignore_permissions=True)
		self.read_by_another_request(before)
		frappe.db.after_commit.run()

		self.assertNotIn(rule, self.names())

	def test_a_renamed_rule_is_read_under_its_new_name_once_the_change_is_kept(self):
		rule = make_rule("Fixed", shipping_amount=9).name
		before = get_enabled_services()
		frappe.db.after_commit.reset()

		new = frappe.rename_doc(
			"Shipping Rule", rule, f"{rule} new", force=True, show_alert=False, rebuild_search=False
		)
		self.read_by_another_request(before)
		frappe.db.after_commit.run()

		self.assertIn(new, self.names())
		self.assertNotIn(rule, self.names())

	def test_a_rule_that_is_gone_prices_nothing_and_says_nothing_to_the_buyer(self):
		quotation = self.make_quotation()
		self.addCleanup(frappe.clear_messages)
		frappe.clear_messages()
		frappe.msgprint("Kept for the buyer")

		self.assertIsNone(get_rule_rows(quotation, "_Test Rule nobody has"))

		self.assertEqual([row.message for row in frappe.local.message_log], ["Kept for the buyer"])


class TestRuleText(
	RuleServiceTestCase
):  # role-check: ok a rule is synced by the system as the merchant saves it: the test saves it as Administrator
	"""The text a rule carries is read under its option at checkout, as the old shop showed it."""

	@classmethod
	def setUpClass(cls):
		# Before the transaction of the tests starts: a column commits.
		if not frappe.get_meta("Shipping Rule").has_field("description"):
			field = {"fieldname": "description", "label": "Description", "fieldtype": "Small Text"}
			create_custom_field("Shipping Rule", field)
		super().setUpClass()

	def text_of(self, rule) -> str | None:
		return frappe.db.get_value("Shipping Service", {"custom_shipping_rule": rule.name}, "description")

	def test_the_text_of_a_rule_goes_under_its_option(self):
		rule = make_rule("Fixed", shipping_amount=9, description="By post, two days")

		self.assertEqual(self.text_of(rule), "By post, two days")

	def test_a_rule_without_text_gives_its_option_none(self):
		rule = make_rule("Fixed", shipping_amount=9)

		self.assertFalse(self.text_of(rule))

	def test_a_new_text_of_the_rule_follows_to_its_option(self):
		rule = make_rule("Fixed", shipping_amount=9, description="By post")

		rule.description = "By post, tracked"
		rule.save()

		self.assertEqual(self.text_of(rule), "By post, tracked")

	def test_the_text_the_shop_wrote_on_the_option_is_kept(self):
		rule = make_rule("Fixed", shipping_amount=9, description="By post")
		frappe.db.set_value("Shipping Service", rule.label, "description", "Our own words")

		rule.description = "By post, tracked"
		rule.save()

		self.assertEqual(self.text_of(rule), "Our own words")

	def test_an_option_made_before_the_text_was_carried_gets_it_with_the_shipping_step(self):
		rule = make_rule("Fixed", shipping_amount=9, description="By post")
		kept = make_rule("Fixed", shipping_amount=9, description="Collect in store")
		frappe.db.set_value("Shipping Service", rule.label, "description", None)
		frappe.db.set_value("Shipping Service", kept.label, "description", "Our own words")

		report = migration.run_shipping({}, [], {})

		self.assertEqual(self.text_of(rule), "By post")
		self.assertEqual(self.text_of(kept), "Our own words")
		self.assertGreaterEqual(report["texts"], 1)


class TestRulePrices(RuleServiceTestCase):  # role-check: ok the shop writes the cart, not the shopper
	def test_the_option_is_priced_by_its_rule(self):
		rule = make_rule(conditions=[band(0, 500, 12), band(500.01, 0, 20)])

		self.assertEqual(self.get_option(self.make_quotation(rate=80), rule)["amount"], 12)
		self.assertEqual(self.get_option(self.make_quotation(rate=600), rule)["amount"], 20)

	def test_a_rule_that_does_not_cover_the_cart_is_not_offered(self):
		rule = make_rule(conditions=[band(100, 200, 10)])

		self.assertIsNone(self.get_option(self.make_quotation(rate=80), rule))

	def test_a_free_rule_is_offered_free(self):
		rule = make_rule("Fixed", shipping_amount=0)

		option = self.get_option(self.make_quotation(), rule)

		self.assertTrue(option["is_free"])
		self.assertEqual(option["amount"], 0)

	def test_a_rule_for_other_countries_is_not_offered(self):
		rule = make_rule("Fixed", shipping_amount=9, countries=["France"])

		self.assertIsNone(self.get_option(self.make_quotation(), rule))

	def test_choosing_the_option_posts_the_fee_on_the_rules_account(self):
		rule = make_rule(conditions=[band(0, 500, 12)])
		quotation = self.make_quotation(rate=80)
		before = flt(quotation.grand_total)  # a real site has VAT on the goods

		self.choose(quotation, rule)

		rows = self.get_delivery_rows(quotation)
		self.assertEqual([(row.account_head, flt(row.tax_amount)) for row in rows], [(rule.account, 12)])
		self.assertEqual(flt(quotation.custom_delivery_charge), 12)
		self.assertEqual(flt(quotation.grand_total - before, 2), 12)
		self.assertEqual(flt(get_charge_summary(quotation)["shipping"]), 12)

	def test_a_discounted_fee_still_posts_on_the_rules_account(self):
		rule = make_rule(conditions=[band(0, 500, 12)])
		quotation = self.make_quotation(rate=80)
		self.choose(quotation, rule)

		set_delivery_charge_row(quotation, 6, get_service(rule).name)

		rows = self.get_delivery_rows(quotation)
		self.assertEqual([(row.account_head, flt(row.tax_amount)) for row in rows], [(rule.account, 6)])

	def test_saving_a_rule_keeps_an_option_the_shop_switched_off(self):
		rule = make_rule("Fixed", shipping_amount=9)
		title = get_service(rule).name
		frappe.db.set_value("Shipping Service", title, "enabled", 0)

		rule.shipping_amount = 10
		rule.save(ignore_permissions=True)

		self.assertEqual(frappe.db.get_value("Shipping Service", title, "enabled"), 0)

	def test_a_guest_cart_read_as_a_summary_is_judged_too(self):
		make_rule(conditions=[band(0, 100, 12)])
		quotation = self.make_quotation(rate=900)
		summary = frappe._dict(
			name=quotation.name,
			currency=quotation.currency,
			custom_is_store_pickup=0,
			custom_delivery_option=None,
			shipping_address_name=self.address,
		)

		self.assertTrue(is_delivery_unavailable(summary))

	def test_a_weight_in_grams_reaches_the_parcel(self):
		if not frappe.db.exists("UOM", "Gramme"):
			self.insert({"doctype": "UOM", "uom_name": "Gramme"})
		item = self.make_item(weight_per_unit=500, weight_uom="Gramme")

		self.assertEqual(get_shipping_specs([item])[item]["weight"], 0.5)

	def test_a_chosen_option_the_cart_outgrew_is_refused_not_kept_at_its_old_price(self):
		rule = make_rule(conditions=[band(0, 500, 12)])
		quotation = self.make_quotation(rate=80)
		self.choose(quotation, rule)
		quotation.items[0].rate = 900
		quotation.save(ignore_permissions=True)

		with self.assertRaises(CheckoutPriceChangedError):
			reprice_selected_option(quotation)

	def test_a_cart_no_rule_delivers_cannot_be_placed(self):
		make_rule(conditions=[band(0, 100, 12)])
		quotation = self.make_quotation(rate=900)

		self.assertTrue(is_delivery_unavailable(quotation))
		with self.assertRaises(frappe.ValidationError):
			validate_delivery_available(quotation)

	def test_a_cart_is_not_placed_without_choosing_among_the_rule_options(self):
		make_rule("Fixed", shipping_amount=9)
		quotation = self.make_quotation()

		self.assertFalse(is_delivery_unavailable(quotation))
		with self.assertRaises(frappe.ValidationError):
			validate_delivery_available(quotation)

	def test_a_cart_with_no_address_yet_is_not_judged_undeliverable(self):
		make_rule("Fixed", shipping_amount=9)
		quotation = self.make_quotation()
		quotation.shipping_address_name = None

		self.assertFalse(is_delivery_unavailable(quotation))


@unittest.skipUnless(HAS_CONSTRAINTS, "weight and size brackets are our ERPNext fork's")
class TestConstraintRulePrices(RuleServiceTestCase):  # role-check: ok the shop writes the cart
	"""The parcel rules of a shop: brackets of weight and size, priced VAT included."""

	def setUp(self):
		super().setUp()
		# A site fresh from the wizard has neither unit.
		for unit in ("Cm", "Centimètre", "Gramme"):
			if not frappe.db.exists("UOM", unit):
				self.insert({"doctype": "UOM", "uom_name": unit})
		# Without a factor our ERPNext reads a weight unconverted, with no error: 0.9 kg is priced as 0.9 g.
		for from_uom, to_uom, value in (("Kg", "Gramme", 1000), ("Cm", "Centimètre", 1)):
			self.make_uom_factor(from_uom, to_uom, value)
		self.parcel = self.make_item(
			weight_per_unit=0.3, weight_uom="Kg", length=10, width=10, height=5, dimensions_uom="Cm"
		)
		self.vat = self.insert(
			{
				"doctype": "Item Tax Template",
				"title": f"_Test Ship VAT {frappe.generate_hash(length=6)}",
				"company": get_company(),
				"taxes": [{"tax_type": self.make_vat_account(), "tax_rate": 8.1}],
			}
		)
		self.rule = make_rule(
			"Multiple Constraints",
			weight_uom="Gramme",
			dimensions_uom="Centimètre",
			taxable_account=self.vat,
			tax_is_included=1,
			condition_multiple_constraints=[
				{
					"condition_group": "Small",
					"constraint_type": "Weight",
					"min_value": 0,  # our fork's ERPNext requires it
					"max_value": 500,
					"shipping_amount": 8.5,
				},
				{
					"condition_group": "Small",
					"constraint_type": "Length",
					"min_value": 0,
					"max_value": 60,
					"shipping_amount": 8.5,
				},
				{
					"condition_group": "Large",
					"constraint_type": "Weight",
					"min_value": 500.01,
					"max_value": 2000,
					"shipping_amount": 11.5,
				},
			],
		)

	def make_uom_factor(self, from_uom: str, to_uom: str, value: float):
		if frappe.db.exists("UOM Conversion Factor", {"from_uom": from_uom, "to_uom": to_uom}):
			return
		if not frappe.db.exists("UOM Category", "_Test Ship"):
			self.insert({"doctype": "UOM Category", "category_name": "_Test Ship"})
		self.insert(
			{
				"doctype": "UOM Conversion Factor",
				"category": "_Test Ship",
				"from_uom": from_uom,
				"to_uom": to_uom,
				"value": value,
			}
		)

	def test_the_bracket_is_chosen_by_weight_and_the_vat_is_split_as_on_the_invoice(self):
		quotation = self.make_quotation(item=self.parcel)
		self.assertEqual(self.get_option(quotation, self.rule)["amount"], 8.5)

		self.choose(quotation, self.rule)

		rows = self.get_delivery_rows(quotation)
		self.assertEqual([flt(row.tax_amount) for row in rows], [7.86, 0.64])
		self.assertEqual(rows[0].account_head, self.rule.account)
		self.assertEqual(flt(quotation.custom_delivery_charge), 8.5)
		self.assertEqual(flt(get_charge_summary(quotation)["shipping"]), 8.5)

	def test_a_discounted_fee_keeps_the_split_of_the_vat(self):
		quotation = self.make_quotation(item=self.parcel)
		self.choose(quotation, self.rule)

		set_delivery_charge_row(quotation, 5, get_service(self.rule).name)

		rows = self.get_delivery_rows(quotation)
		self.assertEqual(len(rows), 2)
		self.assertEqual(flt(sum(row.tax_amount for row in rows), 2), 5)

	def test_the_item_sizes_of_the_erp_make_the_parcel(self):
		parcel = get_cart_parcels(self.make_quotation(item=self.parcel))[0]

		self.assertEqual((parcel["length"], parcel["width"], parcel["height"]), (10, 10, 5))

	def test_a_heavier_cart_takes_the_next_bracket(self):
		quotation = self.make_quotation(item=self.parcel, qty=3)

		self.assertEqual(self.get_option(quotation, self.rule)["amount"], 11.5)

	def test_a_cart_over_every_bracket_is_not_offered_the_rule(self):
		quotation = self.make_quotation(item=self.parcel, qty=10)

		self.assertIsNone(self.get_option(quotation, self.rule))


class TestShippingMigration(RuleServiceTestCase):
	def test_the_rules_the_shop_already_had_become_options_once(self):
		rule = make_rule("Fixed", shipping_amount=9)
		frappe.db.delete("Shipping Service", {"custom_shipping_rule": rule.name})
		journal = {}

		migration.run_shipping(journal, [], {})
		title = get_service(rule).name
		frappe.db.set_value("Shipping Service", title, "enabled", 0)
		again = migration.run_shipping(journal, [], {})

		self.assertEqual(again["options"], 0)
		self.assertEqual(frappe.db.get_value("Shipping Service", title, "enabled"), 0)
		migration.undo_shipping(journal)
		self.assertIsNone(get_service(rule))


class TestRuleTheErpRefusesToPrice(unittest.TestCase):
	"""The ERP refuses a rule it cannot compute (a unit with no factor). Nothing of the site is read or written."""

	def setUp(self):
		self.quotation = frappe.new_doc("Quotation")
		self.rule = frappe._dict(name="_Test Refused Rule", calculate_based_on=CONSTRAINTS)
		self.rule[CONSTRAINT_METHOD] = lambda quotation: frappe.throw(
			"No conversion factor between Kg and Gram"
		)
		self.messages = list(frappe.local.message_log)
		log_error = patch.object(frappe, "log_error")
		self.log_error = log_error.start()
		self.addCleanup(log_error.stop)

	def test_its_option_is_not_offered_and_the_buyer_is_not_told_why(self):
		with patch("commera.shipping.rule_price.get_shop_rule", return_value=self.rule):
			self.assertIsNone(get_rule_rows(self.quotation, self.rule.name))

		self.assertEqual(frappe.local.message_log, self.messages)
		self.log_error.assert_called_once()

	def test_the_store_rule_leaves_the_cart_so_the_cart_still_saves(self):
		self.quotation.shipping_rule = self.rule.name

		with patch.object(frappe, "get_cached_doc", return_value=self.rule):
			drop_undeliverable_shipping_rule(self.quotation)

		self.assertIsNone(self.quotation.shipping_rule)
		self.assertEqual(frappe.local.message_log, self.messages)

	def test_the_cart_of_the_store_rule_is_not_payable(self):
		with (
			patch("commera.checkout.delivery.has_fee_vat", return_value=True),
			patch("commera.checkout.delivery.get_store_shipping_rule", return_value=self.rule.name),
			patch.object(frappe, "get_cached_doc", return_value=self.rule),
		):
			self.assertTrue(is_delivery_unavailable(self.quotation))
