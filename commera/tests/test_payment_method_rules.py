# //// Neoffice — added file (no upstream equivalent). What each payment method is offered to, costs and asks.
"""The rules on a connector's settings: shops and customer groups, a surcharge, terms of its own, a minimum age."""

import contextlib
from unittest.mock import patch

import frappe
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from frappe.utils import add_years, nowdate
from frappe.utils.data import flt

from commera.checkout.charges import get_charge_lines
from commera.checkout.payments import open_checkout
from commera.commera_b2b import method_rules
from commera.tests.test_admin_markets import make_user
from commera.tests.test_offline_payments import (
	ACCOUNT,
	TRANSFER,
	OfflineCase,
	make_customer_group,
)

try:
	from frappe.tests.roles import as_role
except ImportError:  # upstream Frappe, which the second CI lane runs, has no personas

	def as_role(persona: str, **kwargs):
		return contextlib.nullcontext()


TRANSFER_SETTINGS = "Transfer Before Shipping Payment Settings"
ACCOUNT_SETTINGS = "On Account Payment Settings"
STRIPE_SETTINGS = "Stripe Gateway Settings"


class MethodRulesCase(OfflineCase):
	def setUp(self):
		self.clear_rules()
		super().setUp()
		for settings_doctype in (TRANSFER_SETTINGS, ACCOUNT_SETTINGS):
			self.set_method(
				settings_doctype,
				neo_shops=[],
				neo_customer_groups=[],
				neo_fee_percent=0,
				neo_terms=None,
				neo_minimum_age=0,
			)

	def clear_rules(self):
		"""Frappe 15 rolls back after the class, not after each test: the rows a test wrote bare stay for the next."""
		for settings_doctype in (TRANSFER_SETTINGS, ACCOUNT_SETTINGS, STRIPE_SETTINGS):
			for child in ("Commera Shop Link", "Commera Customer Group Link"):
				frappe.db.delete(child, {"parent": settings_doctype})
			for field in ("only_customer_group", "custom_only_customer_group"):
				if frappe.get_meta(settings_doctype).has_field(field):
					frappe.db.set_single_value(settings_doctype, field, None)
			# A surcharge left by the test before it makes the next save throw on a site without the theme.
			frappe.db.set_single_value(settings_doctype, method_rules.FEE_FIELD, 0)
			frappe.clear_document_cache(settings_doctype, settings_doctype)

	def approve_reseller(self, approved: bool = True):
		frappe.db.set_value(
			"Customer",
			self.customer,
			"commera_b2b_status",
			"Approved" if approved else "",
			update_modified=False,
		)

	def cart(self, shop: str | None = None):
		quotation = frappe.get_doc("Quotation", self.quotation.name)
		quotation.neo_website_profile = shop
		return quotation

	def use_engine(self, engine):
		patcher = patch.object(method_rules, "fee_engine", return_value=engine)
		patcher.start()
		self.addCleanup(patcher.stop)
		return engine


class TestMethodAudience(MethodRulesCase):
	def test_a_method_ticked_for_a_shop_is_offered_there_only(self):
		# The shop is the theme's Website Profile: its name alone is compared, so the row is written without it.
		settings = frappe.get_single(TRANSFER_SETTINGS)
		settings.append("neo_shops", {"website_profile": "ZZ Pro Shop"})
		for row in settings.neo_shops:
			row.db_insert()
		frappe.clear_document_cache(TRANSFER_SETTINGS, TRANSFER_SETTINGS)

		self.assertIn(TRANSFER, self.offered(self.cart("ZZ Pro Shop")))
		self.assertNotIn(TRANSFER, self.offered(self.cart("ZZ Retail Shop")))
		self.assertNotIn(TRANSFER, self.offered(self.cart(None)))

	def test_a_method_reaches_the_buyers_of_any_of_its_groups(self):
		first, second, third = (make_customer_group(name) for name in ("ZZ Cafés", "ZZ Hotels", "ZZ Walk-in"))
		self.set_method(
			TRANSFER_SETTINGS, neo_customer_groups=[{"customer_group": first}, {"customer_group": second}]
		)

		frappe.db.set_value("Customer", self.customer, "customer_group", second)
		self.assertIn(TRANSFER, self.offered())
		frappe.db.set_value("Customer", self.customer, "customer_group", third)
		self.assertNotIn(TRANSFER, self.offered())

	def test_with_nothing_ticked_an_invoice_is_for_resellers_only(self):
		self.approve_reseller(False)
		self.assertNotIn(ACCOUNT, self.offered())
		self.assertIn(TRANSFER, self.offered())

		self.approve_reseller()
		self.assertIn(ACCOUNT, self.offered())

	def test_a_ticked_group_pays_on_an_invoice_without_being_approved(self):
		group = make_customer_group("ZZ Cafés")
		self.set_method(ACCOUNT_SETTINGS, neo_customer_groups=[{"customer_group": group}])
		self.approve_reseller(False)
		frappe.db.set_value("Customer", self.customer, "customer_group", group)

		self.assertIn(ACCOUNT, self.offered())

	def test_a_new_reseller_pays_by_transfer_until_one_invoice_is_paid(self):
		group = make_customer_group("ZZ New Resellers")
		frappe.db.set_value("Customer Group", group, method_rules.FIRST_ORDER_FIELD, 1)
		frappe.db.set_value("Customer", self.customer, "customer_group", group)
		self.approve_reseller()

		self.assertNotIn(ACCOUNT, self.offered())
		self.assertIn(TRANSFER, self.offered())

		self.pay_an_invoice()
		self.assertIn(ACCOUNT, self.offered())

	def pay_an_invoice(self):
		"""The books as they stand before the buyer's next cart: the accountant bills and takes the money."""
		with as_role("accountant"):
			invoice = frappe.get_doc(
				{
					"doctype": "Sales Invoice",
					"customer": self.customer,
					"company": self.quotation.company,
					"currency": self.quotation.currency,
					"items": [{"item_code": self.item_code, "qty": 1, "rate": 100}],
				}
			)
			invoice.insert()
			invoice.submit()
			payment = get_payment_entry("Sales Invoice", invoice.name)
			payment.reference_no, payment.reference_date = "ZZ-1", nowdate()
			payment.insert()
			payment.submit()


class FakeFeeEngine:
	"""Stands for neoffice_theme.payment_fee, which this app's CI does not have: what Commera hands it."""

	DOCUMENT_PERCENT_FIELD = "neo_payment_fee_percent"

	def __init__(self, account: str | None = "ZZ Fees"):
		self.account = account
		self.calls = []

	def fee_account(self, company):
		return self.account

	def apply_payment_fee(self, doc, method=None, force=False):
		self.calls.append((flt(doc.get(self.DOCUMENT_PERCENT_FIELD)), force))
		doc.append(
			"taxes",
			{"charge_type": "Actual", "description": "Fee", "tax_amount": 1, "is_payment_fee": 1},
		)


class TestSurchargeHandover(MethodRulesCase):
	def test_the_percentage_of_the_chosen_method_goes_to_the_theme_and_leaves_with_it(self):
		engine = self.use_engine(FakeFeeEngine())
		self.set_method(TRANSFER_SETTINGS, neo_fee_percent=2)
		quotation = self.cart()

		self.assertTrue(method_rules.apply_method_fee(quotation, TRANSFER))
		self.assertEqual(engine.calls, [(2.0, True)])

		self.assertTrue(method_rules.apply_method_fee(quotation, ACCOUNT))
		self.assertEqual(flt(quotation.get(engine.DOCUMENT_PERCENT_FIELD)), 0)
		self.assertFalse([row for row in quotation.taxes if row.get("is_payment_fee")])

	def test_without_the_theme_no_surcharge_can_be_saved(self):
		self.use_engine(None)

		with self.assertRaises(frappe.ValidationError):
			self.set_method(TRANSFER_SETTINGS, neo_fee_percent=2)

	def test_a_surcharge_without_an_account_cannot_be_saved(self):
		self.use_engine(FakeFeeEngine(account=None))

		with self.assertRaises(frappe.ValidationError):
			self.set_method(TRANSFER_SETTINGS, neo_fee_percent=2)


class TestSurchargeForTheBuyer(MethodRulesCase):
	def vat_account(self) -> str:
		"""A tax account to read: the standard chart ships the group, not a leaf under it."""
		leaf = frappe.db.get_value("Account", {"account_type": "Tax", "is_group": 0}, "name")
		if leaf:
			return leaf
		group = frappe.db.get_value(
			"Account", {"account_type": "Tax", "is_group": 1}, ["name", "company"], as_dict=True
		)
		if not group:
			self.skipTest("the site has no group of tax accounts to put a VAT account under")
		return (
			frappe.get_doc(
				{
					"doctype": "Account",
					"account_name": "ZZ Test VAT",
					"company": group.company,
					"parent_account": group.name,
					"account_type": "Tax",
					"is_group": 0,
				}
			)
			.insert()
			.name
		)

	def test_the_vat_of_a_surcharge_is_read_with_the_vat_of_the_goods(self):
		vat = self.vat_account()
		rows = [
			frappe._dict(description="Fee", account_head=None, tax_amount=2, is_payment_fee=1),
			frappe._dict(description="VAT on the fee", account_head=vat, tax_amount=0.16, is_payment_fee=1),
		]

		lines = get_charge_lines(rows, None)

		self.assertEqual([row["amount"] for row in lines["plugin_fees"]], [2.16])
		self.assertEqual([row["amount"] for row in lines["taxes"] if row.get("included")], [0.16])

	def test_the_checkout_reads_the_vat_in_the_total_with_the_surcharge(self):
		vat = self.vat_account()

		class EngineWithVat(FakeFeeEngine):
			def apply_payment_fee(self, doc, method=None, force=False):
				super().apply_payment_fee(doc, method, force)
				doc.append("taxes", {"account_head": vat, "tax_amount": 0.16, "is_payment_fee": 1})

		self.use_engine(EngineWithVat())
		self.set_method(TRANSFER_SETTINGS, neo_fee_percent=2)
		quotation = self.cart()

		summaries = method_rules.get_method_fee_summaries(quotation, 0)

		self.assertEqual(list(summaries), [TRANSFER])
		self.assertEqual(summaries[TRANSFER]["included_tax"]["total"], 0.16)


class TestMethodSurcharge(MethodRulesCase):
	"""The surcharge on real documents. The theme works it out: a site without it has no surcharge to test."""

	def setUp(self):
		super().setUp()
		if not method_rules.fee_engine():
			self.skipTest("surcharges need the theme's fee calculation")
		company = self.quotation.company
		previous = frappe.db.get_value("Company", company, "default_payment_fee_account")
		self.addCleanup(frappe.db.set_value, "Company", company, "default_payment_fee_account", previous)
		frappe.db.set_value("Company", company, "default_payment_fee_account", make_fee_account(company))
		self.approve_reseller()

	def test_the_order_and_its_invoice_carry_the_surcharge_the_buyer_chose(self):
		self.set_method(ACCOUNT_SETTINGS, neo_fee_percent=2)
		before = flt(frappe.get_doc("Quotation", self.quotation.name).grand_total)

		# An account order is billed as it is placed.
		_result, order = self.check_out(ACCOUNT)

		fee = flt(before * 0.02, 2)
		self.assertAlmostEqual(order.grand_total, before + fee, delta=0.05)
		self.assertAlmostEqual(sum(row.tax_amount for row in fee_rows(order)), fee, delta=0.02)
		invoice_name = frappe.db.get_value("Sales Invoice Item", {"sales_order": order.name}, "parent")
		invoice = frappe.get_doc("Sales Invoice", invoice_name)
		self.assertAlmostEqual(invoice.grand_total, order.grand_total, places=2)
		self.assertAlmostEqual(sum(row.tax_amount for row in fee_rows(invoice)), fee, delta=0.02)

	def test_another_method_carries_no_surcharge(self):
		self.set_method(ACCOUNT_SETTINGS, neo_fee_percent=2)
		before = flt(frappe.get_doc("Quotation", self.quotation.name).grand_total)

		_result, order = self.check_out(TRANSFER)

		self.assertAlmostEqual(order.grand_total, before, places=2)
		self.assertFalse(fee_rows(order))

	def test_the_fee_of_the_payment_terms_does_not_add_to_the_surcharge(self):
		self.set_method(ACCOUNT_SETTINGS, payment_terms_template=make_fee_terms(), neo_fee_percent=2)
		before = flt(frappe.get_doc("Quotation", self.quotation.name).grand_total)

		_result, order = self.check_out(ACCOUNT)

		self.assertAlmostEqual(order.grand_total, before + flt(before * 0.02, 2), delta=0.05)

	def test_a_surcharge_left_on_the_cart_goes_with_the_next_choice(self):
		self.set_method(TRANSFER_SETTINGS, neo_fee_percent=2)
		with self.set_user(self.shopper):
			open_checkout(frappe.get_doc("Quotation", self.quotation.name), TRANSFER)
			open_checkout(frappe.get_doc("Quotation", self.quotation.name), ACCOUNT)

		self.assertFalse(fee_rows(frappe.get_doc("Quotation", self.quotation.name)))


class TestMethodRulesApi(MethodRulesCase):
	"""The merchant sets a method's rules, gateways included, and never reads or writes a key."""

	def setUp(self):
		super().setUp()
		self.admin = make_user("Commera Admin")
		self.addCleanup(frappe.clear_document_cache, STRIPE_SETTINGS, STRIPE_SETTINGS)

	def read(self, slug: str = "stripe", user=None) -> dict:
		from commera.api.admin.payments import get_payment_method_rules

		with self.set_user(user or self.admin):
			return get_payment_method_rules(slug)

	def save(self, rules: dict, slug: str = "stripe", user=None) -> dict:
		from commera.api.admin.payments import save_payment_method_rules

		with self.set_user(user or self.admin):
			return save_payment_method_rules(slug, rules)

	def test_a_shop_admin_ticks_the_groups_of_a_gateway_and_sees_rules_only(self):
		first, second = make_customer_group("ZZ Cafés"), make_customer_group("ZZ Hotels")

		saved = self.save({"customer_groups": [first, second], "shops": []})

		self.assertEqual(saved["customer_groups"], [first, second])
		self.assertEqual(self.read()["customer_groups"], [first, second])
		self.assertEqual(
			set(saved),
			{
				"name",
				"first_name",
				"position",
				"shops",
				"customer_groups",
				"fee_percent",
				"terms",
				"minimum_age",
				"surcharge_available",
				"options",
			},
		)
		self.assertIn(first, saved["options"]["customer_groups"])

	def test_the_screen_is_told_how_many_customers_a_group_holds_and_who_may_write_the_terms(self):
		group = make_customer_group("ZZ Cafés")
		frappe.db.set_value("Customer", self.customer, "customer_group", group)
		frappe.local.request_cache.clear()

		options = self.read()["options"]

		self.assertEqual(options["customers"][group], 1)
		self.assertNotIn(make_customer_group("ZZ Empty"), options["customers"])
		with self.set_user(self.admin):
			may_write = bool(frappe.has_permission("Terms and Conditions", ptype="write"))
		self.assertEqual(options["can_edit_terms"], may_write)

	def test_one_read_gives_the_rules_of_every_method(self):
		from commera.api.admin.payments import get_payment_methods_rules

		group = make_customer_group("ZZ Cafés")
		self.save({"customer_groups": [group]})

		with self.set_user(self.admin):
			rules = get_payment_methods_rules()

		self.assertEqual(rules["stripe"]["customer_groups"], [group])
		for slug in ("stripe", "on_account", "transfer_before_shipping"):
			self.assertEqual(rules[slug], self.read(slug))
		for user in ("Guest", make_user()):
			with patch.dict(frappe.local.flags, {"in_test": False}), self.set_user(user):
				self.assertRaises(frappe.PermissionError, get_payment_methods_rules)

	def test_unticking_every_group_also_drops_the_single_group_of_before(self):
		group = make_customer_group("ZZ Cafés")
		frappe.db.set_single_value(STRIPE_SETTINGS, "custom_only_customer_group", group)
		self.assertEqual(self.read()["customer_groups"], [group])

		saved = self.save({"customer_groups": []})

		self.assertEqual(saved["customer_groups"], [])
		self.assertFalse(frappe.db.get_single_value(STRIPE_SETTINGS, "custom_only_customer_group"))

	def test_nobody_else_reads_or_changes_the_rules(self):
		for user in ("Guest", make_user()):
			for act in (lambda: self.read(user=user), lambda: self.save({"shops": []}, user=user)):
				with patch.dict(frappe.local.flags, {"in_test": False}):
					self.assertRaises(frappe.PermissionError, act)

	def test_an_unknown_group_or_another_setting_is_refused(self):
		with self.assertRaises(frappe.DoesNotExistError):
			self.save({"customer_groups": ["ZZ Nobody"]})
		with self.assertRaises(frappe.ValidationError):
			self.save({"publishable_key": "pk_test_zz"})

	def test_a_surcharge_saved_here_is_checked_like_any_other(self):
		self.use_engine(None)
		with self.assertRaises(frappe.ValidationError):
			self.save({"fee_percent": 2})

		self.use_engine(FakeFeeEngine())
		self.assertEqual(self.save({"fee_percent": 2})["fee_percent"], 2)


class TestMethodConditions(MethodRulesCase):
	def set_birthday(self, years: int | None):
		frappe.db.set_value(
			"Contact",
			self.contact_person,
			"birthday",
			years and add_years(nowdate(), -years),
			update_modified=False,
		)

	def test_a_method_is_not_offered_to_a_buyer_under_its_age(self):
		self.set_method(TRANSFER_SETTINGS, neo_minimum_age=18)
		self.set_birthday(16)
		self.assertNotIn(TRANSFER, self.offered())
		self.set_birthday(30)
		self.assertIn(TRANSFER, self.offered())

	def test_an_unknown_age_is_asked_before_the_order(self):
		self.set_method(TRANSFER_SETTINGS, neo_minimum_age=18)
		self.set_birthday(None)

		with self.set_user(self.shopper), self.assertRaises(frappe.ValidationError):
			open_checkout(frappe.get_doc("Quotation", self.quotation.name), TRANSFER)
		with self.set_user(self.shopper):
			open_checkout(
				frappe.get_doc("Quotation", self.quotation.name),
				TRANSFER,
				birth_date=add_years(nowdate(), -40),
			)

		self.assertTrue(frappe.db.get_value("Contact", self.contact_person, "birthday"))

	def test_a_guest_states_their_age_and_nothing_is_written_on_the_contact(self):
		# The cart of a guest names whoever typed that e-mail.
		self.set_method(TRANSFER_SETTINGS, neo_minimum_age=18)
		self.set_birthday(None)
		quotation = self.cart()
		quotation.custom_guest_cart_key = "ZZ guest"

		with self.assertRaises(frappe.ValidationError):
			method_rules.check_method_conditions(quotation, TRANSFER)
		method_rules.check_method_conditions(quotation, TRANSFER, birth_date=add_years(nowdate(), -40))

		self.assertFalse(frappe.db.get_value("Contact", self.contact_person, "birthday"))

	def test_the_terms_of_a_method_are_accepted_before_it_is_used(self):
		terms = make_terms("ZZ Invoice Terms")
		self.set_method(TRANSFER_SETTINGS, neo_terms=terms)

		with self.set_user(self.shopper):
			with self.assertRaises(frappe.ValidationError):
				open_checkout(frappe.get_doc("Quotation", self.quotation.name), TRANSFER)
			result = open_checkout(
				frappe.get_doc("Quotation", self.quotation.name), TRANSFER, accepted_method_terms=True
			)

		self.assertIn("order_url", result)


def fee_rows(doc) -> list:
	return [row for row in doc.taxes if row.get("is_payment_fee")]


def make_fee_terms() -> str:
	name = "ZZ Terms With A Fee"
	if not frappe.db.exists("Payment Terms Template", name):
		term = {"invoice_portion": 100, "credit_days": 30, "due_date_based_on": "Day(s) after invoice date"}
		frappe.get_doc(
			{
				"doctype": "Payment Terms Template",
				"template_name": name,
				"apply_percentage_fee": 1,
				"fee_percentage": 5,
				"terms": [term],
			}
		).insert(ignore_permissions=True)
	return name


def make_terms(title: str) -> str:
	if not frappe.db.exists("Terms and Conditions", title):
		frappe.get_doc(
			{"doctype": "Terms and Conditions", "title": title, "selling": 1, "terms": "Pay within 30 days."}
		).insert(ignore_permissions=True)
	return title


def make_fee_account(company: str) -> str:
	abbr = frappe.db.get_value("Company", company, "abbr")
	name = f"ZZ Payment Fees - {abbr}"
	if not frappe.db.exists("Account", name):
		parent = frappe.db.get_value("Account", {"company": company, "is_group": 1, "root_type": "Income"})
		frappe.get_doc(
			{
				"doctype": "Account",
				"account_name": "ZZ Payment Fees",
				"parent_account": parent,
				"company": company,
			}
		).insert(ignore_permissions=True)
	return name
