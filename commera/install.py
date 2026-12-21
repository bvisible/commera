import frappe
from frappe.utils.data import getdate
from frappe.utils.nestedset import get_root_of

from commera.migrate import create_payment_modes
from commera.onboarding import run_frappe_setup, seed_commera_settings

TEST_COMPANY = "Lifestyle Demo"
TEST_ABBR = "LSD"
TEST_CURRENCY = "INR"
TEST_ITEM_GROUP = "Interior Accessories"
SALE_PRICE_LIST = "Sale Price List"


def before_tests():
	"""Seed the ERPNext setup a bare CI site never gets, so the suite has a company to bill against."""
	complete_setup_wizard()
	seed_erpnext_test_defaults()
	seed_storefront_item_group()
	seed_test_commera_settings()

	frappe.db.commit()  # nosemgrep: frappe-manual-commit -- persist seed data before the test run begins


def complete_setup_wizard():
	# Frappe seeds via the wizard only on a single-app site, so our four-app CI site gets none. The
	# fiscal-year dates are explicit: without them Fiscal Year validation aborts Company creation.
	if frappe.is_setup_complete():
		return

	today = getdate()
	run_frappe_setup(
		{
			"language": "English",
			"email": "test@lifestyle.local",
			"full_name": "Test User",
			"password": "test",
			"country": "India",
			"timezone": "Asia/Kolkata",
			"currency": TEST_CURRENCY,
			"company_name": TEST_COMPANY,
			"company_abbr": TEST_ABBR,
			"chart_of_accounts": "Standard",
			"fy_start_date": today.replace(month=1, day=1).isoformat(),
			"fy_end_date": today.replace(month=12, day=31).isoformat(),
		}
	)


def seed_erpnext_test_defaults():
	if "erpnext" not in frappe.get_installed_apps():
		return

	from erpnext.setup.utils import enable_all_roles_and_domains, set_defaults_for_tests

	enable_all_roles_and_domains()
	set_defaults_for_tests()

	# set_defaults_for_tests() points both defaults at the tree roots, which are group nodes — every
	# Customer the suite inserts without naming a group would be refused by validate_customer_group().
	for doctype in ("Customer Group", "Territory"):
		leaf = frappe.db.get_value(doctype, {"is_group": 0}, "name", order_by="lft")
		if leaf:
			key = frappe.scrub(doctype)
			frappe.db.set_single_value("Selling Settings", key, leaf)
			frappe.db.set_default(key, leaf)


def seed_storefront_item_group():
	# commera makes `custom_displayname` mandatory on Item Group, so the wizard's own stock groups
	# never insert and the site is left with nothing but the root.
	if frappe.db.exists("Item Group", TEST_ITEM_GROUP):
		return

	frappe.get_doc(
		{
			"doctype": "Item Group",
			"item_group_name": TEST_ITEM_GROUP,
			"custom_displayname": TEST_ITEM_GROUP,
			"parent_item_group": get_root_of("Item Group"),
			"is_group": 0,
		}
	).insert(ignore_permissions=True)


def seed_test_commera_settings():
	seed_commera_settings(TEST_COMPANY)
	create_payment_modes()
	# Not mandatory, but the cart and search suites read it straight off this Single to build fixtures.
	frappe.db.set_single_value("Commera Settings", "sale_price_list", seed_sale_price_list())
	# Storefront suites render as Guest, and a new store starts private.
	frappe.db.set_single_value("Commera Settings", "storefront_published", 1)
	seed_store_shipping_rule()  # //// Neoffice
	# //// Neoffice — a site built from scratch closes signups; the sign-up suites open accounts.
	frappe.db.set_single_value("Website Settings", "disable_signup", 0)


# //// Neoffice — a fee the shop prices itself carries the VAT of the store's rule, and is refused without
# one (shipping/fee_vat). The test shop and the suites' rules carry it at 0 %, so the upstream totals hold.
def get_test_rule_vat(company: str) -> dict:
	"""The VAT field a test's Shipping Rule needs for the shop's own fees to be charged."""
	if not frappe.get_meta("Shipping Rule").has_field("taxable_account"):
		return {}
	title = "_Test Zero VAT"
	template = frappe.db.get_value("Item Tax Template", {"title": title, "company": company})
	if template:
		return {"taxable_account": template}

	account = frappe.db.get_value("Account", {"company": company, "account_type": "Tax", "is_group": 0})
	if not account:
		parent = frappe.db.get_value("Account", {"company": company, "root_type": "Liability", "is_group": 1})
		account = (
			frappe.get_doc(
				{
					"doctype": "Account",
					"account_name": title,
					"parent_account": parent,
					"company": company,
					"account_type": "Tax",
				}
			)
			.insert(ignore_permissions=True)
			.name
		)
	template = frappe.get_doc(
		{
			"doctype": "Item Tax Template",
			"title": title,
			"company": company,
			"taxes": [{"tax_type": account, "tax_rate": 0}],
		}
	).insert(ignore_permissions=True)
	return {"taxable_account": template.name}


def seed_store_shipping_rule():
	vat = get_test_rule_vat(TEST_COMPANY)
	if not vat or frappe.db.get_single_value("Commera Settings", "shipping_rule"):
		return

	rule = frappe.get_doc(
		{
			"doctype": "Shipping Rule",
			"label": "_Test Store Delivery",
			"shipping_rule_type": "Selling",
			"calculate_based_on": "Fixed",
			"shipping_amount": 0,
			# Only the source of the VAT: offered, it would be a free delivery option for every cart.
			"custom_offer_in_shop": 0,
			"company": TEST_COMPANY,
			"account": frappe.db.get_value(
				"Account", {"company": TEST_COMPANY, "root_type": "Expense", "is_group": 0}
			),
			"cost_center": frappe.db.get_value("Cost Center", {"company": TEST_COMPANY, "is_group": 0}),
			**vat,
		}
	).insert(ignore_permissions=True)
	frappe.db.set_single_value("Commera Settings", "shipping_rule", rule.name)


def seed_sale_price_list() -> str:
	"""A second selling list, so a discounted fixture can undercut the default one."""
	if not frappe.db.exists("Price List", SALE_PRICE_LIST):
		frappe.get_doc(
			{
				"doctype": "Price List",
				"price_list_name": SALE_PRICE_LIST,
				"selling": 1,
				"currency": TEST_CURRENCY,
			}
		).insert(ignore_permissions=True)

	return SALE_PRICE_LIST
