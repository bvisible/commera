# //// Neoffice — added file (no upstream equivalent). An accepted wholesale quote is paid like a cart.
"""A reseller accepting a quote is offered the same methods as on a cart, transfer and invoice included."""

from unittest.mock import patch

import frappe
from bwh_payments_core.connectors.stripe.stub import StubStripeClient
from erpnext.controllers.accounts_controller import get_taxes_and_charges
from erpnext.stock.doctype.stock_entry.stock_entry_utils import make_stock_entry
from frappe.tests import IntegrationTestCase
from frappe.utils import add_days, flt, nowdate

from commera.api.admin import b2b as admin_b2b
from commera.api.admin.payments import save_payment_integration
from commera.api.storefront import wholesale as b2b_api
from commera.b2b.quotes import get_buyer_quote_payment_context
from commera.checkout.payments import resolve_checkout_payment
from commera.commera_b2b import method_rules
from commera.commera_b2b.offline import ACCOUNT, TRANSFER
from commera.commera_payment_gateways.doctype.gateway_payment_request.test_gateway_payment_request import (
	GATEWAY,
	configure_stripe_gateway,
)
from commera.localization.languages import StorefrontLanguages
from commera.sdk import cart as cart_sdk
from commera.shipping.pricing import get_enabled_services
from commera.tests import (
	test_b2b_quotes,
	test_cart_checkout,
	test_cart_tax_rules,
	test_market_taxes,
	test_shipping_rule_services,
)
from commera.tests.test_admin_orders import ensure_fiscal_year, make_shipping_rule
from commera.tests.test_installment_plans import PLAN_TERMS, clear_plans, made_of, make_plan_terms
from commera.tests.test_markets import make_market, use_markets
from commera.tests.test_offline_payments import OfflineCase
from commera.tests.test_order_access import make_staff_user
from commera.tests.test_payment_method_rules import (
	ACCOUNT_SETTINGS,
	STRIPE_SETTINGS,
	TRANSFER_SETTINGS,
	fee_rows,
	make_fee_account,
)
from commera.tests.test_return_credit_notes import get_credit_notes, invoice, return_items, ship
from commera.tests.test_swiss_payments import ensure_bank_account


def clear_translations():
	from frappe.translate import clear_cache

	clear_cache()


class TestQuotePaidWithoutAGateway(IntegrationTestCase):
	create_shopper = test_cart_checkout.TestCartCheckout.create_shopper
	create_item = test_cart_checkout.TestCartCheckout.create_item
	publish_variant = test_b2b_quotes.TestB2BQuotes.publish_variant
	set_price = test_b2b_quotes.TestB2BQuotes.set_price
	set_settings = test_b2b_quotes.TestB2BQuotes.set_settings
	make_approved_buyer = test_b2b_quotes.TestB2BQuotes.make_approved_buyer
	make_address = test_b2b_quotes.TestB2BQuotes.make_address
	set_method = OfflineCase.set_method

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		settings = frappe.get_cached_doc("Commera Settings")
		cls.default_price_list = settings.get_default_price_list()
		cls.sale_price_list = settings.get_sale_price_list()
		cls.warehouse = settings.ecommerce_warehouse
		cls.company = settings.company or frappe.db.get_single_value("Global Defaults", "default_company")
		cls.currency = frappe.db.get_value("Price List", cls.default_price_list, "currency")
		ensure_fiscal_year()

	def setUp(self):
		clear_plans()
		test_b2b_quotes.TestB2BQuotes.setUp(self)
		self.addCleanup(setattr, frappe.flags, "mute_emails", frappe.flags.mute_emails)
		frappe.flags.mute_emails = True
		ensure_bank_account()
		for settings_doctype in (TRANSFER_SETTINGS, ACCOUNT_SETTINGS):
			self.set_method(settings_doctype, neo_fee_percent=0, neo_terms="", neo_minimum_age=0)
		for slug in ("transfer_before_shipping", "on_account"):
			save_payment_integration(slug, 1, {})

	def quoted(
		self, shipping_charge: float = 0, *, street="99 Depot Rd", country=None, addressed=True, edit=None
	) -> str:
		"""A quote the merchant sent, read by the approved reseller who may accept it. `edit` is what the merchant
		changes on it at the desk before sending; without `addressed`, the buyer gives the address when paying."""
		buyer, customer = self.make_approved_buyer()
		if addressed:
			self.addresses = self.write_addresses(customer, street, country)
		frappe.set_user(buyer)
		cart_sdk.add_lines([{"item_code": self.item, "qty": 2}])
		created = b2b_api.request_quote(**(self.addresses if addressed else {}))
		frappe.set_user("Administrator")
		if edit:
			edit(created["name"])
		self.merchant = make_staff_user("Commera Admin")
		frappe.set_user(self.merchant)
		admin_b2b.send_quote(
			created["name"],
			items=[{"name": created["items"][0]["name"], "qty": 2, "rate": 60}],
			shipping_charge=shipping_charge,
			valid_till=add_days(nowdate(), 10),
		)
		if not addressed:
			self.addresses = self.write_addresses(customer, street, country)
		frappe.set_user(buyer)
		return created["name"]

	def write_addresses(self, customer: str, street: str, country: str | None) -> dict:
		frappe.set_user("Administrator")
		# Written there, not moved there: a Swiss site gives an address abroad its tax category when it is saved.
		with patch.object(test_cart_checkout, "COUNTRY", country or test_cart_checkout.COUNTRY):
			billing = self.make_address(customer, "HQ Billing", "1 Finance St", billing=True)
			shipping = self.make_address(customer, "Dock", street, shipping=True)
		return {"billing_address": billing, "shipping_address": shipping}

	def get_tax_category_of(self, country: str) -> str | None:
		"""What this site gives an address there: erpnextswiss has a category for the sales abroad, ERPNext none."""
		address = {"address_title": "ZZ", "address_type": "Shipping", "address_line1": "1", "city": "ZZ"}
		name = self.insert({"doctype": "Address", **address, "country": country})
		return frappe.db.get_value("Address", name, "tax_category")

	def pay(self, method: str):
		return self.accept(self.quoted(), method)

	def accept(self, name: str, method: str, **choice):
		offered = get_buyer_quote_payment_context(frappe.get_doc("Quotation", name))["payment_methods"]
		self.assertIn(method, [mode["id"] for mode in offered])

		started = b2b_api.start_quote_payment(name, method, **choice)
		self.assertIn("payment_mode=", started["order_url"])
		# The request's own commit is not the point: the confirmation page asks again.
		with patch.object(frappe.db, "commit"):
			result = resolve_checkout_payment(name, method)
		self.assertEqual(result["status"], "Paid")

		order = frappe.db.get_value("Quotation", name, "commera_b2b_sales_order")
		self.assertTrue(order)
		return frappe.get_doc("Sales Order", order)

	def expect_surcharges(self):
		"""A company that books the fee; a site without the theme has no surcharge to test."""
		if not method_rules.fee_engine():
			self.skipTest("surcharges need the theme's fee calculation")
		previous = frappe.db.get_value("Company", self.company, "default_payment_fee_account")
		self.addCleanup(frappe.db.set_value, "Company", self.company, "default_payment_fee_account", previous)
		frappe.db.set_value(
			"Company", self.company, "default_payment_fee_account", make_fee_account(self.company)
		)

	def test_a_quote_is_accepted_and_paid_by_transfer(self):
		order = self.pay(TRANSFER)

		self.assertEqual((order.custom_ecommerce_payment_mode, order.status), (TRANSFER, "On Hold"))

	def test_a_quote_is_accepted_and_paid_on_account(self):
		order = self.pay(ACCOUNT)

		self.assertEqual(order.custom_ecommerce_payment_mode, ACCOUNT)
		self.assertNotEqual(order.status, "On Hold")

	def test_a_quote_whose_delivery_fee_holds_its_vat_is_accepted_at_its_total(self):
		"""Upstream taxes a quote again before it is paid: our fee and its VAT must come out the same. The buyer lives
		in Switzerland: the delivery of a sale abroad bears no VAT."""
		if not frappe.get_meta("Shipping Rule").has_field("taxable_account"):
			self.skipTest("this ERPNext's Shipping Rule carries no VAT template")
		self.set_settings(shipping_rule=self.make_delivery_rule_with_vat())
		name = self.quoted(shipping_charge=10.81, country="Switzerland")
		sent = frappe.get_doc("Quotation", name)
		# "tax_template" marks the VAT of the goods.
		charges = [
			row for row in sent.taxes if row.get("commera_cart_charge") not in (None, "", "tax_template")
		]
		fee = [flt(row.tax_amount, 2) for row in charges]
		self.assertEqual(fee, [10.0, 0.81])

		order = self.accept(name, ACCOUNT)

		self.assertEqual(flt(order.grand_total, 2), flt(sent.grand_total, 2))

	def test_a_quote_sent_in_another_language_than_its_buyers_is_accepted(self):
		"""The address template speaks the reader's language: the text of the quote was not edited for all that."""
		label = f"ZZ phone {frappe.generate_hash(length=6)}"
		for language, word in (("fr", "Téléphone"), ("de", "Telefon")):
			self.insert(
				{
					"doctype": "Translation",
					"language": language,
					"source_text": label,
					"translated_text": f"ZZ {word}",
				}
			)
		self.addCleanup(clear_translations)
		template = "{{ address_line1 }}, {{ city }} {{ _('" + label + "') }} {{ phone }}"
		for name in frappe.get_all("Address Template", pluck="name"):
			frappe.db.set_value("Address Template", name, "template", template)
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		frappe.db.set_single_value("System Settings", "language", "en")

		frappe.local.lang = "fr"
		name = self.quoted()
		frappe.db.set_value("User", self.merchant, "language", "fr")
		self.assertIn("ZZ Téléphone", frappe.db.get_value("Quotation", name, "shipping_address"))

		frappe.local.lang = "de"
		order = self.accept(name, ACCOUNT)
		self.assertEqual(order.custom_ecommerce_payment_mode, ACCOUNT)

	def test_a_quote_whose_address_holds_an_ampersand_is_accepted(self):
		name = self.quoted(street="99 Depot & Sons")
		self.assertIn("&amp;", frappe.db.get_value("Quotation", name, "shipping_address"))

		self.assertTrue(self.accept(name, ACCOUNT))

	def test_a_quote_whose_address_was_edited_since_is_refused(self):
		name = self.quoted()
		address = frappe.db.get_value("Quotation", name, "shipping_address_name")
		frappe.db.set_value("Address", address, "address_line1", "1 Another Road")
		frappe.clear_document_cache("Address", address)

		with self.assertRaisesRegex(frappe.ValidationError, "address has changed"):
			b2b_api.start_quote_payment(name, ACCOUNT)

	def desk_template(self, rate: float):
		"""A tax template the merchant puts on the quote at the desk, that no rule of the shop gives."""
		template = test_market_taxes.MarketTaxTestCase.make_template(self, rate)

		def choose(quote):
			quotation = frappe.get_doc("Quotation", quote)
			quotation.taxes_and_charges = template
			quotation.set("taxes", get_taxes_and_charges(test_market_taxes.TEMPLATE_DOCTYPE, template))
			quotation.save()

		return choose

	def test_a_quote_keeps_the_tax_template_the_merchant_chose_at_the_desk(self):
		self.account = test_market_taxes.make_tax_account(self.company)
		for addressed in (True, False):
			with self.subTest(addressed=addressed):
				name = self.quoted(shipping_charge=14, addressed=addressed, edit=self.desk_template(15))
				sent = frappe.get_doc("Quotation", name)
				self.assertEqual(bool(sent.shipping_address_name), addressed)
				self.assertIn(self.account, [row.account_head for row in sent.taxes])

				order = self.accept(name, ACCOUNT, **({} if addressed else self.addresses))

				self.assertEqual(flt(order.grand_total, 2), flt(sent.grand_total, 2))
				self.assertIn(self.account, [row.account_head for row in order.taxes])

	def test_a_buyers_address_taxed_otherwise_still_needs_a_revised_quote(self):
		"""The template chosen at the desk is kept for the address it was chosen for, not for any other. The delivery is
		not the subject: it costs the same everywhere."""
		self.set_settings(shipping_rule=make_shipping_rule(0).name)
		self.account = test_market_taxes.make_tax_account(self.company)
		abroad = test_market_taxes.MarketTaxTestCase.make_template(self, 20)
		test_cart_tax_rules.TestCartTaxRules.make_tax_rule(
			self, abroad, shipping_country="Egypt", tax_category=self.get_tax_category_of("Egypt")
		)
		name = self.quoted(country="Egypt", addressed=False, edit=self.desk_template(15))

		with self.assertRaisesRegex(frappe.ValidationError, "revised quote"):
			b2b_api.start_quote_payment(name, ACCOUNT, **self.addresses)

		same = self.quoted(country="Egypt", addressed=False, edit=self.desk_template(20))
		self.assertTrue(self.accept(same, ACCOUNT, **self.addresses))

	def test_a_quote_sent_to_another_markets_address_can_be_paid(self):
		"""The merchant quoted that address: neither the request nor the sending refused it."""
		use_markets(self)
		make_market("Egypt", ["Egypt"], StorefrontLanguages.load().default.code, handle="egypt")
		self.set_settings(shipping_rule=None)

		order = self.accept(self.quoted(country="Egypt"), ACCOUNT)

		self.assertEqual(order.custom_ecommerce_payment_mode, ACCOUNT)

	def test_a_quote_is_paid_where_no_delivery_option_of_the_shop_goes(self):
		"""The merchant typed what that delivery costs. The cart's own check hid every method, and nobody could pay."""
		home = frappe.db.get_value("Company", self.company, "country")
		for name in frappe.get_all("Shipping Service", filters={"enabled": 1}, pluck="name"):
			frappe.db.set_value("Shipping Service", name, "enabled", 0)
		get_enabled_services.clear_cache()
		self.addCleanup(get_enabled_services.clear_cache)
		self.set_settings(shipping_rule=None)
		test_shipping_rule_services.make_rule("Fixed", shipping_amount=9, countries=[home])
		self.assertNotEqual(home, test_cart_checkout.COUNTRY)
		name = self.quoted(shipping_charge=50)
		sent = frappe.get_doc("Quotation", name)

		order = self.accept(name, ACCOUNT)

		self.assertEqual(flt(order.grand_total, 2), flt(sent.grand_total, 2))

	def test_a_quote_revised_after_a_surcharge_is_offered_without_it_and_accepted(self):
		self.expect_surcharges()
		self.set_method(ACCOUNT_SETTINGS, neo_fee_percent=2)
		name = self.quoted(shipping_charge=14)
		total = flt(frappe.db.get_value("Quotation", name, "grand_total"))
		buyer = frappe.session.user
		b2b_api.start_quote_payment(name, ACCOUNT)

		frappe.set_user(self.merchant)
		revised = admin_b2b.revise_quote(name)
		self.assertAlmostEqual(flt(revised["grand_total"]), total, places=2)
		admin_b2b.send_quote(revised["name"], shipping_charge=14)
		self.assertFalse(fee_rows(frappe.get_doc("Quotation", revised["name"])))
		frappe.set_user(buyer)
		order = self.accept(revised["name"], ACCOUNT)

		self.assertAlmostEqual(order.grand_total, total * 1.02, delta=0.05)

	def make_delivery_rule_with_vat(self) -> str:
		liabilities = {"company": self.company, "root_type": "Liability", "is_group": 1}
		account = self.insert(
			{
				"doctype": "Account",
				"account_name": f"ZZ Quote VAT {frappe.generate_hash(length=6)}",
				"parent_account": frappe.db.get_value(
					"Account", {**liabilities, "parent_account": ["is", "set"]}, "name"
				),
				"company": self.company,
				"account_type": "Tax",
			}
		)
		template = self.insert(
			{
				"doctype": "Item Tax Template",
				"title": f"ZZ Quote VAT {frappe.generate_hash(length=6)}",
				"company": self.company,
				"taxes": [{"tax_type": account, "tax_rate": 8.1}],
			}
		)
		expense = {"company": self.company, "root_type": "Expense", "is_group": 0}
		return self.insert(
			{
				"doctype": "Shipping Rule",
				"label": f"ZZ Quote Delivery {frappe.generate_hash(length=6)}",
				"shipping_rule_type": "Selling",
				"company": self.company,
				"account": frappe.db.get_value("Account", expense, "name"),
				"cost_center": frappe.get_cached_value("Company", self.company, "cost_center"),
				"calculate_based_on": "Fixed",
				"shipping_amount": 0,
				"taxable_account": template,
				"countries": [{"country": "Switzerland"}],
			}
		)

	def insert(self, values: dict) -> str:
		return frappe.get_doc(values).insert(ignore_permissions=True).name

	def test_a_method_the_buyer_did_not_choose_orders_nothing(self):
		name = self.quoted()
		b2b_api.start_quote_payment(name, TRANSFER)

		with self.assertRaises(frappe.ValidationError), patch.object(frappe.db, "commit"):
			resolve_checkout_payment(name, ACCOUNT)

		self.assertFalse(frappe.db.get_value("Quotation", name, "commera_b2b_sales_order"))

	def test_the_terms_of_a_method_are_asked_on_a_quote_too(self):
		terms = frappe.get_doc(
			{
				"doctype": "Terms and Conditions",
				"title": f"Quote terms {frappe.generate_hash(length=6)}",
				"selling": 1,
			}
		).insert(ignore_permissions=True)
		self.set_method(TRANSFER_SETTINGS, neo_terms=terms.name)
		name = self.quoted()

		with self.assertRaises(frappe.ValidationError):
			b2b_api.start_quote_payment(name, TRANSFER)
		started = b2b_api.start_quote_payment(name, TRANSFER, accepted_method_terms=True)

		self.assertIn("payment_mode=", started["order_url"])

	def plan_of_the_merchant(self, **plan) -> str:
		self.set_method(ACCOUNT_SETTINGS, neo_installment_plans=[made_of(plan)])
		return frappe.get_single(ACCOUNT_SETTINGS).get("neo_installment_plans")[0].name

	def test_a_quote_is_accepted_in_parts_on_the_plan_the_buyer_chose(self):
		make_plan_terms()
		plan_id = self.plan_of_the_merchant()
		name = self.quoted()

		context = get_buyer_quote_payment_context(frappe.get_doc("Quotation", name))
		offered = {mode["id"]: mode for mode in context["payment_methods"]}
		self.assertEqual([plan["id"] for plan in offered[ACCOUNT]["installment_plans"]], [plan_id])
		self.assertEqual(offered[TRANSFER]["installment_plans"], [])
		order = self.accept(name, ACCOUNT, installment_plan=plan_id)

		self.assertEqual(order.payment_terms_template, PLAN_TERMS)
		self.assertEqual([flt(row.invoice_portion) for row in order.payment_schedule], [34, 33, 33])
		total = flt(order.rounded_total or order.grand_total)
		self.assertAlmostEqual(
			sum(flt(row.payment_amount) for row in order.payment_schedule), total, delta=0.05
		)

	def test_a_quote_the_plan_does_not_fit_is_not_paid_in_parts(self):
		make_plan_terms()
		plan_id = self.plan_of_the_merchant(minimum_amount=100000)
		name = self.quoted()

		context = get_buyer_quote_payment_context(frappe.get_doc("Quotation", name))
		offered = {mode["id"]: mode for mode in context["payment_methods"]}
		self.assertEqual(offered[ACCOUNT]["installment_plans"], [])
		with self.assertRaises(frappe.ValidationError):
			b2b_api.start_quote_payment(name, ACCOUNT, installment_plan=plan_id)

	def test_a_quote_in_parts_carries_the_surcharge_of_its_plan(self):
		self.expect_surcharges()
		make_plan_terms()
		self.set_method(ACCOUNT_SETTINGS, neo_fee_percent=1)
		plan_id = self.plan_of_the_merchant(fee_percent=4)
		name = self.quoted()
		before = flt(frappe.db.get_value("Quotation", name, "grand_total"))

		order = self.accept(name, ACCOUNT, installment_plan=plan_id)

		self.assertAlmostEqual(order.grand_total, before * 1.04, delta=0.05)
		self.assertTrue(fee_rows(order))
		self.assertEqual(order.payment_terms_template, PLAN_TERMS)
		total = flt(order.rounded_total or order.grand_total)
		self.assertAlmostEqual(
			sum(flt(row.payment_amount) for row in order.payment_schedule), total, delta=0.05
		)

	def test_a_quote_paid_on_account_carries_the_surcharge(self):
		self.expect_surcharges()
		self.set_method(ACCOUNT_SETTINGS, neo_fee_percent=2)
		name = self.quoted()
		before = flt(frappe.db.get_value("Quotation", name, "grand_total"))

		order = self.accept(name, ACCOUNT)

		self.assertAlmostEqual(order.grand_total, before * 1.02, delta=0.05)
		self.assertTrue(fee_rows(order))

	def test_a_gateway_is_charged_the_surcharge_and_the_order_carries_it(self):
		self.expect_surcharges()
		StubStripeClient.reset()
		configure_stripe_gateway()
		self.make_gateway_mode()
		self.set_method(STRIPE_SETTINGS, neo_fee_percent=2)
		name = self.quoted()
		before = flt(frappe.db.get_value("Quotation", name, "grand_total"))

		started = b2b_api.start_quote_payment(name, GATEWAY)
		frappe.set_user("Administrator")
		request = frappe.get_doc("Gateway Payment Request", started["reference_id"])
		# The gateway is asked for the rounded total: the whole unit in rupees, 0.05 in francs.
		self.assertAlmostEqual(request.amount, before * 1.02, delta=0.5)
		self.assertGreater(request.amount, before)

		request.status = "Paid"
		request.save(ignore_permissions=True)  # role-check: ok what the gateway's webhook does

		orders = frappe.get_all("Sales Order", filters={"commera_b2b_quote": name}, pluck="name")
		self.assertEqual(len(orders), 1)
		order = frappe.get_doc("Sales Order", orders[0])
		self.assertAlmostEqual(order.rounded_total or order.grand_total, request.amount, places=2)
		self.assertTrue(fee_rows(order))

	def test_what_comes_back_of_a_paid_quote_is_credited_by_the_shop(self):
		"""The merchant made the quote, the buyer ordered it on the shop. An order typed at the desk is credited by ERPNext's
		box alone: this one is the shop's, however it was paid."""
		make_stock_entry(item_code=self.item, qty=10, to_warehouse=self.warehouse, rate=10)
		StubStripeClient.reset()
		configure_stripe_gateway()
		self.make_gateway_mode()
		for paid, place in (("online", self.pay_online), ("on account", lambda: self.pay(ACCOUNT))):
			with self.subTest(paid=paid):
				order = place()
				frappe.set_user("Administrator")
				lines = {"sales_order": order.name, "docstatus": 1}
				bills = set(frappe.get_all("Sales Invoice Item", filters=lines, pluck="parent"))
				[bill] = bills or {invoice(order).name}

				return_items(ship(order), 1)

				[credit] = get_credit_notes(frappe.get_doc("Sales Invoice", bill))
				self.assertEqual((credit.items[0].qty, credit.net_total), (-1, -60))

	def pay_online(self):
		started = b2b_api.start_quote_payment(self.quoted(), GATEWAY)
		frappe.set_user("Administrator")
		request = frappe.get_doc("Gateway Payment Request", started["reference_id"])
		request.status = "Paid"
		request.save(ignore_permissions=True)  # role-check: ok what the gateway's webhook does
		self.assertEqual(request.ref_doctype, "Sales Order")  # the payment names the order it placed
		return frappe.get_doc("Sales Order", request.ref_docname)

	def make_gateway_mode(self):
		if frappe.db.exists("Mode of Payment", GATEWAY):
			return
		account = frappe.get_cached_value("Company", self.company, "default_cash_account")
		frappe.get_doc(
			{
				"doctype": "Mode of Payment",
				"mode_of_payment": GATEWAY,
				"enabled": 1,
				"type": "Bank",
				"accounts": [{"company": self.company, "default_account": account}],
			}
		).insert(ignore_permissions=True)
