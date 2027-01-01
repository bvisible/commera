# //// Neoffice — added file (no upstream equivalent)
"""Every fee a buyer pays for delivery carries its VAT, as the store's ERP Shipping Rule writes it."""

from unittest.mock import patch

import frappe
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.utils.data import flt

from commera.api.admin.delivery_options import build_screen
from commera.api.admin.neo_delivery_options import get_rule_facts
from commera.b2b.quotes import set_quote_shipping_row
from commera.checkout.charges import add_cod_charge, apply_plugin_fees, set_delivery_charge_row
from commera.checkout.cod import COD_PAYMENT_MODE
from commera.checkout.delivery import (
	get_cart_shipping_options,
	get_delivery_options,
	get_quoted_options,
	is_delivery_unavailable,
)
from commera.checkout.gateways import get_checkout_payment_methods  # //// Neoffice — moved by upstream
from commera.checkout.refusals import CheckoutPriceChangedError  # //// Neoffice — moved by upstream
from commera.checkout.summary import get_charge_summary
from commera.checkout.totals import reprice_selected_option
from commera.shipping.pricing import get_enabled_services
from commera.shipping.providers import use_providers
from commera.shipping.testing import InMemoryShippingProvider
from commera.tests.test_shipping_rule_services import (
	RuleServiceTestCase,
	band,
	get_account,
	get_company,
	get_service,
	make_rule,
)

FEE = 10.81  # 10.00 and its 8.1 % VAT


def one_fee(quotation) -> list[dict]:
	return [{"description": "Gift wrap", "amount": FEE}]


class TestDeliveryFeeVat(RuleServiceTestCase):  # role-check: ok the shop writes the cart, not the shopper
	def setUp(self):
		super().setUp()
		# The VAT template of a Shipping Rule is our ERPNext fork's.
		if not frappe.get_meta("Shipping Rule").has_field("taxable_account"):
			self.skipTest("this ERPNext's Shipping Rule carries no VAT template")
		self.vat_account = self.make_vat_account()
		template = self.insert(
			{
				"doctype": "Item Tax Template",
				"title": f"_Test Fee VAT {frappe.generate_hash(length=6)}",
				"company": get_company(),
				"taxes": [{"tax_type": self.vat_account, "tax_rate": 8.1}],
			}
		)
		self.store_rule = make_rule("Fixed", shipping_amount=0, taxable_account=template)
		self.set_store_rule(self.store_rule.name)
		# Where a plugin's fee goes when it names no account.
		frappe.db.set_single_value("Commera Settings", "charge_account_head", self.store_rule.account)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def rows_of(self, quotation, kind: str) -> list[tuple]:
		return [
			(row.account_head, flt(row.tax_amount, 2))
			for row in quotation.taxes
			if row.get("commera_cart_charge") == kind or (kind == "plugin" and row.get("commera_plugin_fee"))
		]

	def test_a_delivery_fee_of_the_shop_carries_the_vat_of_its_rule(self):
		quotation = self.make_quotation(rate=80)

		before = flt(quotation.grand_total)  # a real site has VAT on the goods
		set_delivery_charge_row(quotation, FEE, "Courier")

		self.assertEqual(
			self.rows_of(quotation, "delivery"), [(self.store_rule.account, 10.0), (self.vat_account, 0.81)]
		)
		self.assertEqual(flt(quotation.grand_total - before, 2), FEE)
		self.assertEqual(flt(get_charge_summary(quotation)["shipping"], 2), FEE)

	def test_a_cash_on_delivery_fee_carries_the_vat_too(self):
		quotation = self.make_quotation(rate=80)

		before = flt(quotation.grand_total)  # a real site has VAT on the goods
		add_cod_charge(quotation, FEE, self.store_rule.account)

		self.assertEqual(
			self.rows_of(quotation, "cod"), [(self.store_rule.account, 10.0), (self.vat_account, 0.81)]
		)
		self.assertEqual(flt(quotation.grand_total - before, 2), FEE)
		self.assertEqual(flt(get_charge_summary(quotation)["cod_charge"], 2), FEE)

	def test_a_plugin_fee_carries_the_vat_and_reads_as_one_line(self):
		quotation = self.make_quotation(rate=80)
		fees = [f"{__name__}.one_fee"]
		quotation.flags.strict_plugin_fees = True  # a failing hook fails the test

		before = flt(quotation.grand_total)  # a real site has VAT on the goods
		with patch("commera.checkout.charges.get_handlers", return_value=fees):
			apply_plugin_fees(quotation)
			apply_plugin_fees(quotation)

		self.assertEqual([amount for _account, amount in self.rows_of(quotation, "plugin")], [10.0, 0.81])
		self.assertEqual(flt(quotation.grand_total - before, 2), FEE)
		self.assertEqual(
			get_charge_summary(quotation)["plugin_fees"], [{"description": "Gift wrap", "amount": FEE}]
		)

	def test_a_store_rule_without_a_vat_template_leaves_another_app_s_fee_whole(self):
		self.set_store_rule(make_rule("Fixed", shipping_amount=0).name)
		quotation = self.make_quotation(rate=80)

		with patch("commera.checkout.charges.get_handlers", return_value=[f"{__name__}.one_fee"]):
			apply_plugin_fees(quotation)

		self.assertEqual([amount for _account, amount in self.rows_of(quotation, "plugin")], [FEE])

	def test_the_delivery_fee_of_a_quote_carries_the_vat_of_the_shop_s_rule(self):
		quotation = self.make_quotation(rate=80)
		before = flt(quotation.grand_total)

		set_quote_shipping_row(quotation, FEE)
		quotation.calculate_taxes_and_totals()

		rows = self.rows_of(quotation, "shipping_rule")
		self.assertEqual(rows, [(self.store_rule.account, 10.0), (self.vat_account, 0.81)])
		self.assertEqual(flt(quotation.grand_total - before, 2), FEE)
		self.assertEqual(flt(get_charge_summary(quotation)["shipping"], 2), FEE)

	def test_the_delivery_fee_of_a_quote_takes_the_goods_vat_without_a_rule_of_the_shop(self):
		self.set_store_rule(None)
		quotation = self.make_quotation(rate=80)
		quotation.set("taxes", [])
		goods_vat = {"charge_type": "On Net Total", "account_head": self.vat_account, "rate": 8.1}
		quotation.append("taxes", {**goods_vat, "description": "VAT 8.1%", "included_in_print_rate": 1})
		quotation.calculate_taxes_and_totals()
		before = flt(quotation.grand_total)

		set_quote_shipping_row(quotation, FEE)
		quotation.calculate_taxes_and_totals()

		rows = self.rows_of(quotation, "shipping_rule")
		self.assertEqual(rows, [(self.store_rule.account, 10.0), (self.vat_account, 0.81)])
		self.assertEqual(flt(quotation.grand_total - before, 2), FEE)

	def test_the_buyer_reads_the_vat_a_delivery_fee_holds(self):
		quotation = self.make_quotation(rate=80)

		def included_tax() -> float:
			group = get_charge_summary(quotation)["tax_summary"]["included"]
			return flt(group["total"], 2) if group else 0.0

		before = included_tax()
		set_delivery_charge_row(quotation, FEE, "Courier")

		self.assertEqual(flt(included_tax() - before, 2), 0.81)
		self.assertEqual(flt(get_charge_summary(quotation)["shipping"], 2), FEE)


def paid_and_free_quotes(quotation) -> list[dict]:
	return [{"title": "_Test Courier", "amount": 9.0}, {"title": "_Test Free Courier", "amount": 0.0}]


def paid_quotes(quotation) -> list[dict]:
	return [{"title": "_Test Courier", "amount": 9.0}]


class TestFeeWithoutVatIsRefused(RuleServiceTestCase):  # role-check: ok the shop writes the cart
	"""A fee no ERP rule priced is not charged while the store's Shipping Rule has no VAT template."""

	def setUp(self):
		super().setUp()
		if not frappe.get_meta("Shipping Rule").has_field("taxable_account"):
			self.skipTest("this ERPNext's Shipping Rule carries no VAT template")
		self.store_rule = make_rule("Fixed", shipping_amount=0)
		self.set_store_rule(self.store_rule.name)

	def give_the_store_rule_its_vat(self):
		template = self.insert(
			{
				"doctype": "Item Tax Template",
				"title": f"_Test Fee VAT {frappe.generate_hash(length=6)}",
				"company": get_company(),
				"taxes": [{"tax_type": self.make_vat_account(), "tax_rate": 8.1}],
			}
		)
		frappe.db.set_value("Shipping Rule", self.store_rule.name, "taxable_account", template)
		frappe.clear_document_cache("Shipping Rule", self.store_rule.name)

	def titles(self, options: list[dict]) -> list[str]:
		return [option["title"] for option in options]

	def test_a_paid_option_of_the_shop_is_offered_only_with_the_vat_of_a_rule(self):
		quotation = self.make_quotation(rate=80)

		with patch("commera.checkout.delivery.get_quoted_options", paid_and_free_quotes):
			without = self.titles(get_delivery_options(quotation))
			self.set_store_rule(None)
			no_rule = self.titles(get_delivery_options(quotation))
			self.set_store_rule(self.store_rule.name)
			self.give_the_store_rule_its_vat()
			with_vat = self.titles(get_delivery_options(quotation))

		self.assertEqual(without, ["_Test Free Courier"])
		self.assertEqual(no_rule, ["_Test Free Courier"])
		self.assertEqual(with_vat, ["_Test Courier", "_Test Free Courier"])

	def test_an_option_an_erp_rule_priced_stays(self):
		rule = make_rule("Fixed", shipping_amount=9)
		quotation = self.make_quotation(rate=80)

		self.assertIn(get_service(rule).name, self.titles(get_delivery_options(quotation)))

	def test_a_chosen_option_that_lost_its_vat_is_refused_at_payment(self):
		quotation = self.make_quotation(rate=80)
		quotation.custom_delivery_option = "_Test Courier"
		quotation.custom_delivery_charge = 9

		with patch("commera.checkout.delivery.get_quoted_options", paid_quotes):
			with self.assertRaises(CheckoutPriceChangedError):
				reprice_selected_option(quotation)

	def test_a_cart_whose_only_options_cannot_be_charged_is_not_delivered(self):
		quotation = self.make_quotation(rate=80)

		with (
			patch("commera.checkout.delivery.get_quoted_options", paid_quotes),
			patch("commera.checkout.delivery.has_delivery_options", return_value=True),
		):
			self.assertTrue(is_delivery_unavailable(quotation))
			self.assertEqual(get_cart_shipping_options(quotation), {"options": [], "unavailable": True})

	def test_cash_on_delivery_with_a_fee_waits_for_the_vat(self):
		frappe.db.set_single_value("Commera Settings", "cod_enabled", 1)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		quotation = self.make_quotation(rate=80)

		with patch("commera.checkout.charges.get_cod_configuration", return_value=(100000, 5.0)):
			without = get_checkout_payment_methods(quotation)
			self.give_the_store_rule_its_vat()
			with_vat = get_checkout_payment_methods(quotation)

		self.assertNotIn(COD_PAYMENT_MODE, without)
		self.assertIn(COD_PAYMENT_MODE, with_vat)

	def test_a_guest_s_cart_read_as_a_summary_lists_the_payment_methods(self):
		frappe.db.set_single_value("Commera Settings", "cod_enabled", 1)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		quotation = self.make_quotation(rate=80)
		# What the SDK reads for a guest: a few fields, no document.
		summary = frappe._dict(
			{
				"name": quotation.name,
				"currency": quotation.currency,
				"custom_is_store_pickup": 0,
				"custom_delivery_option": None,
				"shipping_address_name": quotation.shipping_address_name,
			}
		)

		with patch("commera.checkout.charges.get_cod_configuration", return_value=(100000, 5.0)):
			without = get_checkout_payment_methods(summary)
			self.give_the_store_rule_its_vat()
			with_vat = get_checkout_payment_methods(summary)

		self.assertNotIn(COD_PAYMENT_MODE, without)
		self.assertIn(COD_PAYMENT_MODE, with_vat)

	def make_own_option(self, **values) -> str:
		"""An option of the shop that no ERP rule prices."""
		title = f"_Test Own {frappe.generate_hash(length=6)}"
		return self.insert({"doctype": "Shipping Service", "title": title, "enabled": 1, **values})

	def price_in_the_store_rule(self, option: str, *steps: dict):
		"""The price of the option by amount of the cart, as the delivery screen writes it."""
		rule = make_rule(conditions=[{**step, "shipping_service": option} for step in steps])
		self.set_store_rule(rule.name)
		return rule

	def assert_told_when_hidden(self, hidden: bool, rule: str | None):
		"""The screen warns when, and only when, a buyer is not offered a price the shop asks."""
		quotation = self.make_quotation(rate=80)
		asked = {option["title"] for option in get_quoted_options(quotation) if flt(option["amount"]) > 0}
		offered = set(self.titles(get_delivery_options(quotation)))
		self.assertEqual(bool(asked - offered), hidden)
		self.assertEqual(build_screen()["fee_vat_gap"], {"rule": rule} if hidden else None)

	def test_the_shop_admin_is_told_which_rule_to_complete(self):
		self.make_own_option(backup_charge=9)
		before = build_screen()["fee_vat_gap"]
		self.give_the_store_rule_its_vat()

		self.assertEqual(before, {"rule": self.store_rule.name})
		self.assertIsNone(build_screen()["fee_vat_gap"])
		self.assert_told_when_hidden(False, None)

	def test_no_warning_while_erp_rules_price_every_paid_option(self):
		"""A shop taken over from the former one: each of its options comes from a rule of the ERP."""
		make_rule("Fixed", shipping_amount=9)
		make_rule("Fixed", shipping_amount=0)

		self.assert_told_when_hidden(False, None)
		self.set_store_rule(None)
		self.assert_told_when_hidden(False, None)

	def test_a_warning_for_a_price_of_the_shop_beside_those_of_the_erp(self):
		make_rule("Fixed", shipping_amount=9)
		self.make_own_option(backup_charge=7)

		self.assert_told_when_hidden(True, self.store_rule.name)
		self.set_store_rule(None)
		self.assert_told_when_hidden(True, None)

	def test_a_price_by_amount_waits_for_the_vat_and_a_free_one_does_not(self):
		option = self.make_own_option()
		free = self.price_in_the_store_rule(option, band(0, 0, 0))
		self.assert_told_when_hidden(False, None)
		frappe.db.set_value("Shipping Rule", free.name, "disabled", 1)

		paid = self.price_in_the_store_rule(option, band(0, 100, 9), band(100, 0, 0))
		self.assert_told_when_hidden(True, paid.name)

	def test_no_warning_for_an_option_nobody_is_offered(self):
		self.make_own_option(backup_charge=9, enabled=0)
		self.assert_told_when_hidden(False, None)
		self.make_own_option()  # it has no price at all
		self.assert_told_when_hidden(False, None)

	def test_a_free_option_keeps_a_price_it_never_asks(self):
		"""Its rule covers every cart, so the price typed for the others is never asked."""
		option = self.make_own_option(backup_charge=9)
		self.price_in_the_store_rule(option, band(0, 0, 0))
		self.assert_told_when_hidden(False, None)

		some = self.price_in_the_store_rule(option, band(500, 0, 0))
		self.assert_told_when_hidden(True, some.name)

	def test_a_carrier_asks_its_own_price(self):
		"""Its price is only known with a cart: the warning does not wait for one."""
		option = frappe.new_doc("Shipping Service")
		option.update(
			{"title": "_Test Live", "enabled": 1, "provider": "_Test Carrier", "service_code": "ZZ"}
		)
		option.name = option.title
		option.db_insert()
		get_enabled_services.clear_cache()
		self.assert_told_when_hidden(False, None)  # the carrier is switched off

		rate = {"service_code": "ZZ", "service_name": "ZZ", "amount": 9}
		origin = {"country": "CH", "pincode": "1950"}
		with (
			use_providers({"_Test Carrier": InMemoryShippingProvider(rates=[rate])}),
			patch("commera.shipping.rates.get_default_origin", return_value=origin),
		):
			self.assert_told_when_hidden(True, self.store_rule.name)

	def get_told_of(self, tax_status: str = "erp_rules") -> set[str]:
		with patch("commera.taxes.service.get_tax_status", return_value=tax_status):
			return {option["name"] for option in build_screen()["options"] if option.get("without_vat")}

	def test_the_shop_admin_is_told_of_each_erp_rule_that_asks_a_price_without_vat(self):
		self.give_the_store_rule_its_vat()
		fixed = make_rule("Fixed", shipping_amount=9)
		by_weight = make_rule("Net Weight", conditions=[band(0, 5, 0), band(5, 0, 12)])
		template = frappe.db.get_value("Shipping Rule", self.store_rule.name, "taxable_account")
		make_rule("Fixed", shipping_amount=9, taxable_account=template)
		make_rule("Fixed", shipping_amount=0)
		make_rule(conditions=[band(0, 0, 0)])
		make_rule(conditions=[{**band(0, 0, 9), "free_shipping": 1}])
		switched_off = get_service(make_rule("Fixed", shipping_amount=9)).name
		frappe.db.set_value("Shipping Service", switched_off, "enabled", 0)

		self.assertEqual(self.get_told_of(), {get_service(fixed).name, get_service(by_weight).name})

	def test_a_rule_that_only_delivers_abroad_needs_no_vat(self):
		home = frappe.get_cached_value("Company", get_company(), "country")
		abroad = frappe.db.get_value("Country", {"name": ["!=", home]}, "name")
		make_rule("Fixed", shipping_amount=9, countries=[abroad])
		both = make_rule("Fixed", shipping_amount=9, countries=[home, abroad])

		self.assertEqual(self.get_told_of(), {get_service(both).name})

	def test_the_rule_of_the_store_is_told_of_too_when_it_is_an_option(self):
		rule = make_rule("Fixed", shipping_amount=9)
		self.set_store_rule(rule.name)

		self.assertEqual(self.get_told_of(), {get_service(rule).name})

	def test_only_who_may_change_a_rule_is_led_to_it(self):
		option = get_service(make_rule("Fixed", shipping_amount=9)).name
		self.addCleanup(frappe.set_user, frappe.session.user)

		may_open = {}
		for role in ("Commera Admin", "Accounts Manager"):
			frappe.set_user("Administrator")
			create_user(email := f"{frappe.scrub(role)}@delivery-vat.test", role)
			frappe.set_user(email)
			with patch("commera.taxes.service.get_tax_status", return_value="erp_rules"):
				may_open[role] = get_rule_facts([frappe.get_doc("Shipping Service", option)])[option]

		self.assertEqual(
			{role: (facts["without_vat"], facts.get("may_change_rule")) for role, facts in may_open.items()},
			{"Commera Admin": (True, False), "Accounts Manager": (True, True)},
		)

	def test_a_company_without_vat_is_told_of_no_rule(self):
		service = get_service(make_rule("Fixed", shipping_amount=9)).name

		self.assertEqual(self.get_told_of(), {service})
		self.assertEqual(self.get_told_of(tax_status="off"), set())

	def test_a_sale_abroad_bears_no_vat_so_needs_no_template(self):
		if not frappe.get_meta("Tax Category").has_field("vat_foreign"):
			self.skipTest("this ERPNext's Tax Category does not say a sale is abroad")
		category = self.insert(
			{
				"doctype": "Tax Category",
				"title": f"_Test Abroad {frappe.generate_hash(length=6)}",
				"vat_foreign": 1,
			}
		)
		quotation = self.make_quotation(rate=80)
		quotation.tax_category = category

		with patch("commera.checkout.delivery.get_quoted_options", paid_quotes):
			self.assertEqual(self.titles(get_delivery_options(quotation)), ["_Test Courier"])
