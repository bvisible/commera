# //// Neoffice — added file (no upstream equivalent). Paying an invoice in several parts.
"""The old shop's invoice in instalments (note 116, lot 6), on the pieces Commera has: a plan is a payment terms
template, an amount range and a surcharge of its own, chosen on the checkout of paying on an invoice. The order and its
invoice fall due as the plan says, and the surcharge of the plan replaces the method's."""

import frappe
from frappe.utils import add_days, flt, getdate

from commera.api.admin.payments import get_payment_method_rules, save_payment_method_rules
from commera.checkout.payments import open_checkout, resolve_checkout_payment
from commera.checkout.totals import get_checkout_summary
from commera.commera_b2b import method_rules
from commera.commera_b2b.offline import ACCOUNT, TRANSFER
from commera.sdk.types import CheckoutSummary
from commera.tests.test_admin_markets import make_user
from commera.tests.test_offline_payments import invoices_of
from commera.tests.test_payment_method_rules import (
	ACCOUNT_SETTINGS,
	MethodRulesCase,
	fee_rows,
	make_fee_account,
)

PLAN_TERMS = "ZZ Three Parts"
PARTS = ((34, 30), (33, 60), (33, 90))


def make_plan_terms() -> str:
	"""Three parts, due 30, 60 and 90 days after the invoice."""
	if not frappe.db.exists("Payment Terms Template", PLAN_TERMS):
		frappe.get_doc(
			{
				"doctype": "Payment Terms Template",
				"template_name": PLAN_TERMS,
				"terms": [
					{
						"invoice_portion": portion,
						"due_date_based_on": "Day(s) after invoice date",
						"credit_days": days,
					}
					for portion, days in PARTS
				],
			}
		).insert()
	return PLAN_TERMS


def clear_plans():
	"""Frappe 15 rolls back after the class, not after each test: the plans of the last one are not inherited."""
	for child in ("Commera Installment Plan", "Commera Country Link"):
		if frappe.db.exists("DocType", child):
			frappe.db.delete(child, {"parent": ACCOUNT_SETTINGS})
	frappe.clear_document_cache(ACCOUNT_SETTINGS, ACCOUNT_SETTINGS)


def made_of(plan: dict) -> dict:
	return {
		"title": "In three parts",
		"payment_terms_template": PLAN_TERMS,
		"minimum_amount": 0,
		"maximum_amount": 0,
		"fee_percent": 0,
		"description": "",
		**plan,
	}


class PlanCase(MethodRulesCase):
	def setUp(self):
		clear_plans()
		super().setUp()
		make_plan_terms()
		self.approve_reseller()
		# osiris has "Automatically Fetch Payment Terms from Order/Quotation" on: the plans are tried the way it is there.
		self.fetch_terms_from_the_quote(1)

	def fetch_terms_from_the_quote(self, value: int):
		field = "automatically_fetch_payment_terms"
		previous = frappe.db.get_single_value("Accounts Settings", field)
		self.addCleanup(frappe.db.set_single_value, "Accounts Settings", field, previous)
		frappe.db.set_single_value("Accounts Settings", field, value)

	def cart(self, shop=None):
		return frappe.get_doc("Quotation", self.quotation.name)

	def total(self) -> float:
		return flt(self.cart().grand_total)

	def set_plans(self, *plans: dict) -> list[str]:
		"""The merchant's plans, and the identity of each."""
		self.set_method(ACCOUNT_SETTINGS, neo_installment_plans=[made_of(plan) for plan in plans])
		return [row.name for row in frappe.get_single(ACCOUNT_SETTINGS).get("neo_installment_plans")]

	def open_on(self, plan_id: str | None = None, method: str = ACCOUNT, **conditions):
		frappe.set_user(self.shopper)
		try:
			return open_checkout(self.cart(), method, installment_plan=plan_id, **conditions)
		finally:
			frappe.set_user("Administrator")

	def check_out_on(self, plan_id: str | None):
		"""The buyer's own two requests, as on any other method: start the checkout, confirm it."""
		self.open_on(plan_id)
		frappe.set_user(self.shopper)
		resolve_checkout_payment(self.quotation.name, ACCOUNT)
		frappe.set_user("Administrator")
		[order] = self.submitted_sales_orders(self.quotation.name)
		return frappe.get_doc("Sales Order", order)

	def assert_falls_due_as_planned(self, document, posted_on):
		total = flt(document.rounded_total or document.grand_total)
		self.assertEqual(document.payment_terms_template, PLAN_TERMS)
		self.assertEqual([flt(row.invoice_portion) for row in document.payment_schedule], [34, 33, 33])
		self.assertEqual(
			[getdate(row.due_date) for row in document.payment_schedule],
			[getdate(add_days(posted_on, days)) for _portion, days in PARTS],
		)
		self.assertAlmostEqual(
			sum(flt(row.payment_amount) for row in document.payment_schedule), total, delta=0.05
		)


class TestPlansOnTheCheckout(PlanCase):
	def test_a_cart_is_offered_the_plans_whose_range_holds_its_total(self):
		total = self.total()
		self.set_plans(
			{"title": "Fits", "minimum_amount": total - 1, "maximum_amount": total + 1},
			{"title": "Too big", "minimum_amount": total + 1000},
			{"title": "Too small", "maximum_amount": total - 1},
			{"title": "No range"},
		)

		offered = method_rules.get_installment_plans(self.cart())

		self.assertEqual([plan["title"] for plan in offered], ["Fits", "No range"])
		parts = offered[0]["schedule"]
		self.assertEqual([part["invoice_portion"] for part in parts], [34, 33, 33])
		self.assertAlmostEqual(sum(part["amount"] for part in parts), total, places=2)

	def test_the_summary_carries_the_keys_the_sdk_declares_and_no_other(self):
		"""The SDK names each key of the checkout summary: one added here without it turns its own test red in CI."""
		summary = get_checkout_summary(self.cart())

		declared = CheckoutSummary.__required_keys__ | CheckoutSummary.__optional_keys__
		self.assertLessEqual(set(summary), declared)
		self.assertLessEqual(CheckoutSummary.__required_keys__, set(summary))

	def test_the_order_and_its_invoice_fall_due_as_the_chosen_plan_says(self):
		[plan_id] = self.set_plans({})

		order = self.check_out_on(plan_id)

		self.assert_falls_due_as_planned(order, order.transaction_date)
		self.assertEqual(order.get("neo_installment_plan"), plan_id)
		[name] = invoices_of(order.name)
		invoice = frappe.get_doc("Sales Invoice", name)
		self.assert_falls_due_as_planned(invoice, invoice.posting_date)
		self.assertAlmostEqual(
			flt(invoice.outstanding_amount), flt(invoice.rounded_total or invoice.grand_total), delta=0.05
		)

	def test_an_invoice_with_no_plan_keeps_the_terms_of_the_method(self):
		self.set_plans({})
		self.set_method(ACCOUNT_SETTINGS, payment_terms_template=make_plan_terms())

		order = self.check_out_on(None)

		self.assertEqual(order.payment_terms_template, PLAN_TERMS)
		self.assertFalse(order.get("neo_installment_plan"))

	def test_the_terms_of_the_method_hold_when_erpnext_does_not_fetch_terms_from_the_quote(self):
		self.fetch_terms_from_the_quote(0)
		self.set_method(ACCOUNT_SETTINGS, payment_terms_template=make_plan_terms())

		order = self.check_out_on(None)

		self.assert_falls_due_as_planned(order, order.transaction_date)

	def test_a_plan_the_total_does_not_fit_is_refused(self):
		[plan_id] = self.set_plans({"minimum_amount": self.total() + 1000})

		with self.assertRaises(frappe.ValidationError):
			self.open_on(plan_id)

	def test_an_unknown_plan_is_refused(self):
		self.set_plans({})

		with self.assertRaises(frappe.ValidationError):
			self.open_on("no-such-plan")

	def test_a_plan_belongs_to_paying_on_an_invoice_alone(self):
		[plan_id] = self.set_plans({})

		with self.assertRaises(frappe.ValidationError):
			self.open_on(plan_id, TRANSFER)

	def test_a_plan_keeps_the_age_and_the_terms_of_its_method(self):
		[plan_id] = self.set_plans({})
		self.set_method(ACCOUNT_SETTINGS, neo_minimum_age=18)

		with self.assertRaises(frappe.ValidationError):
			self.open_on(plan_id)

	def test_leaving_the_plan_forgets_it(self):
		[plan_id] = self.set_plans({})
		self.open_on(plan_id)
		self.assertEqual(
			frappe.db.get_value("Quotation", self.quotation.name, "neo_installment_plan"), plan_id
		)

		self.open_on(None)

		self.assertFalse(frappe.db.get_value("Quotation", self.quotation.name, "neo_installment_plan"))

	def test_a_plan_deleted_after_the_choice_stops_the_order(self):
		[plan_id] = self.set_plans({})
		self.open_on(plan_id)
		self.set_method(ACCOUNT_SETTINGS, neo_installment_plans=[])

		frappe.set_user(self.shopper)
		with self.assertRaises(frappe.ValidationError):
			resolve_checkout_payment(self.quotation.name, ACCOUNT)
		frappe.set_user("Administrator")
		self.assertFalse(self.submitted_sales_orders(self.quotation.name))


class TestPlanSurcharge(PlanCase):
	"""The surcharge of a plan on real documents: the theme works it out, a site without it has none to test."""

	def setUp(self):
		super().setUp()
		if not method_rules.fee_engine():
			self.skipTest("surcharges need the theme's fee calculation")
		company = self.quotation.company
		previous = frappe.db.get_value("Company", company, "default_payment_fee_account")
		self.addCleanup(frappe.db.set_value, "Company", company, "default_payment_fee_account", previous)
		frappe.db.set_value("Company", company, "default_payment_fee_account", make_fee_account(company))

	def test_the_surcharge_of_the_plan_replaces_the_one_of_the_method(self):
		self.set_method(ACCOUNT_SETTINGS, neo_fee_percent=1)
		[plan_id] = self.set_plans({"fee_percent": 3})
		before = self.total()

		order = self.check_out_on(plan_id)

		fee = flt(before * 0.03, 2)
		self.assertAlmostEqual(order.grand_total, before + fee, delta=0.05)
		self.assertAlmostEqual(flt(order.get("neo_payment_fee_percent")), 3)
		self.assertAlmostEqual(sum(row.tax_amount for row in fee_rows(order)), fee, delta=0.02)
		self.assert_falls_due_as_planned(order, order.transaction_date)
		[name] = invoices_of(order.name)
		invoice = frappe.get_doc("Sales Invoice", name)
		self.assertAlmostEqual(invoice.grand_total, order.grand_total, places=2)
		self.assertAlmostEqual(sum(row.tax_amount for row in fee_rows(invoice)), fee, delta=0.02)
		self.assert_falls_due_as_planned(invoice, invoice.posting_date)

	def test_a_plan_without_a_surcharge_leaves_the_one_of_the_method_off(self):
		self.set_method(ACCOUNT_SETTINGS, neo_fee_percent=1)
		[plan_id] = self.set_plans({"fee_percent": 0})
		before = self.total()

		order = self.check_out_on(plan_id)

		self.assertAlmostEqual(order.grand_total, before, delta=0.05)
		self.assertFalse(fee_rows(order))

	def test_the_buyer_reads_what_each_plan_costs_before_choosing(self):
		self.set_method(ACCOUNT_SETTINGS, neo_fee_percent=1)
		self.set_plans({"title": "Dear", "fee_percent": 5}, {"title": "Free", "fee_percent": 0})
		total = self.total()

		dear, free = method_rules.get_installment_plans(self.cart())

		self.assertAlmostEqual(dear["fee_amount"], flt(total * 0.05, 2), delta=0.05)
		self.assertAlmostEqual(dear["total"], total + dear["fee_amount"], delta=0.05)
		self.assertAlmostEqual(sum(part["amount"] for part in dear["schedule"]), dear["total"], places=2)
		self.assertEqual((free["fee_amount"], free["total"]), (0, total))

	def test_leaving_the_plan_takes_its_surcharge_off_the_cart(self):
		[plan_id] = self.set_plans({"fee_percent": 3})
		self.open_on(plan_id)
		self.assertTrue(fee_rows(self.cart()))

		self.open_on(None, TRANSFER)

		self.assertFalse(fee_rows(self.cart()))
		self.assertFalse(flt(self.cart().get("neo_payment_fee_percent")))


class TestCountriesOfPayingOnAnInvoice(PlanCase):
	def give_the_cart_an_address_in(self, country: str):
		address = frappe.get_doc(
			{
				"doctype": "Address",
				"address_title": f"ZZ {country}",
				"address_type": "Billing",
				"address_line1": "1 Test Street",
				"city": "Test",
				"country": country,
				"links": [{"link_doctype": "Customer", "link_name": self.customer}],
			}
		).insert()
		frappe.db.set_value(
			"Quotation",
			self.quotation.name,
			{"customer_address": address.name, "shipping_address_name": address.name},
		)

	def allow(self, *countries: str):
		with self.set_user(make_user("Commera Admin")):
			save_payment_method_rules("on_account", {"allowed_countries": list(countries)})

	def test_it_is_open_to_the_countries_listed_and_closed_to_the_others(self):
		self.give_the_cart_an_address_in("Switzerland")

		self.allow("Switzerland")
		self.assertIn(ACCOUNT, self.offered(self.cart()))

		self.allow("Germany")
		self.assertNotIn(ACCOUNT, self.offered(self.cart()))
		with self.assertRaises(frappe.ValidationError):
			method_rules.check_method_conditions(self.cart(), ACCOUNT)

	def test_it_is_open_to_every_country_when_none_is_listed(self):
		self.give_the_cart_an_address_in("Switzerland")

		self.allow()

		self.assertIn(ACCOUNT, self.offered(self.cart()))

	def test_a_cart_without_an_address_is_not_offered_a_list_of_countries(self):
		self.quotation.db_set({"customer_address": None, "shipping_address_name": None})
		self.allow("Switzerland")

		self.assertNotIn(ACCOUNT, self.offered(self.cart()))


class TestPlansOfTheMerchant(PlanCase):
	"""The merchant's API: plans and countries, names and numbers only."""

	def setUp(self):
		super().setUp()
		self.admin = make_user("Commera Admin")

	def read(self) -> dict:
		with self.set_user(self.admin):
			return get_payment_method_rules("on_account")

	def save(self, rules: dict, slug: str = "on_account") -> dict:
		with self.set_user(self.admin):
			return save_payment_method_rules(slug, rules)

	def test_the_merchant_writes_and_reads_the_plans_and_the_countries(self):
		saved = self.save(
			{
				"installment_plans": [
					made_of({"title": "In three parts", "fee_percent": 0, "maximum_amount": 5000})
				],
				"allowed_countries": ["Switzerland", "Germany"],
			}
		)

		self.assertEqual(saved["allowed_countries"], ["Switzerland", "Germany"])
		[plan] = saved["installment_plans"]
		self.assertEqual(
			{key: plan[key] for key in ("title", "payment_terms_template", "maximum_amount")},
			{"title": "In three parts", "payment_terms_template": PLAN_TERMS, "maximum_amount": 5000},
		)
		self.assertIn(PLAN_TERMS, saved["options"]["payment_terms_templates"])
		self.assertEqual(self.read()["installment_plans"], saved["installment_plans"])

	def test_a_plan_keeps_its_identity_while_its_title_stays(self):
		[first] = self.save({"installment_plans": [made_of({})]})["installment_plans"]

		[again] = self.save({"installment_plans": [made_of({"maximum_amount": 9000})]})["installment_plans"]

		self.assertEqual(again["id"], first["id"])

	def test_a_plan_that_is_not_one_is_refused(self):
		for plan in (
			made_of({"title": ""}),
			made_of({"minimum_amount": 100, "maximum_amount": 50}),
			made_of({"fee_percent": 101}),
			made_of({"payment_terms_template": ""}),
		):
			with self.subTest(plan=plan), self.assertRaises(frappe.ValidationError):
				self.save({"installment_plans": [plan]})
		with self.assertRaises(frappe.ValidationError):
			self.save({"installment_plans": [made_of({}), made_of({})]})
		with self.assertRaises(frappe.DoesNotExistError):
			self.save({"installment_plans": [made_of({"payment_terms_template": "No Such Terms"})]})
		with self.assertRaises(frappe.DoesNotExistError):
			self.save({"allowed_countries": ["Nowhereland"]})

	def test_only_paying_on_an_invoice_has_plans(self):
		with self.assertRaises(frappe.ValidationError):
			self.save({"installment_plans": [made_of({})]}, slug="transfer_before_shipping")
