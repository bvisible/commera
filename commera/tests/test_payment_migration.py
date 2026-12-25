# //// Neoffice — added file (no upstream equivalent). The "payments" step of the webshop migration.
"""The old shop's ways to pay become Commera's, with their keys; what cannot come over is named."""

import json
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils.password import remove_encrypted_password

from commera.api.admin.integrations import save_profile
from commera.api.admin.payments import get_payment_integration
from commera.commera_b2b import method_rules
from commera.commera_payment_gateways.connectors import PROFILE_DOCTYPE, clear_available_payment_modes
from commera.tests import webshop_stand_ins
from commera.tests.test_offline_payments import TERMS, make_customer_group, make_payment_terms, make_terms
from commera.tests.test_swiss_payments import SwissGatewayCase, ensure_bank_account
from commera.webshop_catalog import migration, payment_methods

SECRET = "sk_test_ZZ_migration_secret_value"
PUBLIC = "pk_test_ZZ_migration_public_value"
LIVE_PUBLIC = "pk_live_ZZ_migration_public_value"
LIVE_SECRET = "sk_live_ZZ_migration_secret_value"
QR_MODES = "commera.commera_b2b.offline.get_qr_modes"
# slug -> (Commera settings doctype, profile name)
METHODS = {
	"stripe": ("Stripe Gateway Settings", "Stripe"),
	"paypal": ("PayPal Gateway Settings", "PayPal"),
	"payrexx": ("Payrexx Gateway Settings", "Payrexx"),
	"wallee": ("Wallee Gateway Settings", "Wallee"),
	"twint": ("Twint Gateway Settings", "TWINT"),
	"transfer_before_shipping": ("Transfer Before Shipping Payment Settings", "Transfer Before Shipping"),
	"on_account": ("On Account Payment Settings", "On Account"),
}
OLD_INVOICE = payment_methods.OLD_INVOICE
RULE_TABLES = (
	"Commera Shop Link",
	"Commera Customer Group Link",
	"Commera Country Link",
	"Commera Installment Plan",
)


class PaymentMigrationCase(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.created_stand_ins = webshop_stand_ins.ensure()
		ensure_bank_account()
		cls.terms = make_payment_terms()
		make_terms()
		cls.sale_terms = TERMS

	@classmethod
	def tearDownClass(cls):
		super().tearDownClass()
		webshop_stand_ins.drop(cls.created_stand_ins)

	def setUp(self):
		super().setUp()
		patcher = patch.object(frappe.db, "commit")
		patcher.start()
		self.addCleanup(patcher.stop)
		self.addCleanup(clear_available_payment_modes)
		self.journal = {}
		self.group = make_customer_group("ZZ Association")
		self.start_commera_clean()
		self.start_old_shop_empty()

	def start_commera_clean(self):
		"""Frappe 15 rolls back after the class, not after each test: every method starts off, empty and unkeyed."""
		for doctype, label in METHODS.values():
			if frappe.db.exists(PROFILE_DOCTYPE, label):
				frappe.db.set_value(PROFILE_DOCTYPE, label, "enabled", 0)
			frappe.db.set_single_value(doctype, "enabled", 0)
			for table in RULE_TABLES:
				frappe.db.delete(table, {"parent": doctype})
			meta = frappe.get_meta(doctype)
			for fieldname in (
				"payment_terms_template",
				"mode_of_payment",
				"only_customer_group",
				"public_key",
			):
				if meta.has_field(fieldname):
					frappe.db.set_single_value(doctype, fieldname, None)
			for fieldname in (method_rules.TERMS_FIELD, method_rules.MIN_AGE_FIELD):
				frappe.db.set_single_value(doctype, fieldname, None)
			if meta.has_field("private_key"):
				remove_encrypted_password(doctype, doctype, "private_key")
				frappe.db.set_single_value(doctype, "mode", "Test")
			frappe.clear_document_cache(doctype, doctype)
		clear_available_payment_modes()

	def start_old_shop_empty(self):
		webshop = frappe.get_doc("Webshop Settings")
		webshop.set("payment_methods", [])
		webshop.flags.ignore_links = True
		webshop.save()
		for fieldname in ("display_specific_conditions", "age_control", "min_age", "introduction_text"):
			frappe.db.set_single_value(OLD_INVOICE, fieldname, None)
		frappe.db.set_single_value(OLD_INVOICE, "terms_and_conditions", None)
		for table in ("WebshopSI Invoice Installments", "WebshopSI Country"):
			frappe.db.delete(table, {"parent": OLD_INVOICE})

	def old_way(self, gateway, settings=None, controller=None, **row):
		"""One way to pay of the old shop: its gateway, its account, and its row in the shop's settings."""
		account = f"{gateway} account"  # a gateway is named by its first word: Payrexx, Stripe, PayPal
		values = {"gateway_settings": settings, "gateway_controller": controller}
		if frappe.db.exists("Payment Gateway", gateway):
			frappe.db.set_value("Payment Gateway", gateway, values)
		else:
			frappe.get_doc({"doctype": "Payment Gateway", "name": gateway, **values}).db_insert()
		if not frappe.db.exists("Payment Gateway Account", account):
			values = {"doctype": "Payment Gateway Account", "name": account, "payment_gateway": gateway}
			frappe.get_doc(values).db_insert()
		self.add_row(account, **row)
		return account

	def add_row(self, account, **row):
		webshop = frappe.get_doc("Webshop Settings")
		webshop.append("payment_methods", {"payment_gateway_account": account, **row})
		webshop.flags.ignore_links = True
		webshop.flags.ignore_mandatory = True
		webshop.save()

	def make_stripe_account(self, name, public=PUBLIC, secret=SECRET):
		"""A Stripe account of the old shop (its keys are the test values of this file)."""
		if frappe.db.exists("Stripe Settings", name):
			frappe.delete_doc("Stripe Settings", name, force=True, ignore_permissions=True)
		values = {"doctype": "Stripe Settings", "gateway_name": name, "publishable_key": public}
		frappe.get_doc({**values, "secret_key": secret}).insert(
			ignore_permissions=True, ignore_mandatory=True
		)

	def old_stripe(self, public=PUBLIC, secret=SECRET, name="ZZ Stripe account", gateway="Stripe ZZ"):
		"""The old shop's Stripe account and the way to pay behind it."""
		self.make_stripe_account(name, public, secret)
		return self.old_way(gateway, "Stripe Settings", name)

	def type_keys_in_commera(self, public, secret):
		settings = frappe.get_single(METHODS["stripe"][0])
		settings.update({"public_key": public, "private_key": secret, "mode": "Test"})
		settings.flags.ignore_mandatory = True
		settings.save()

	def need_swiss(self):
		"""The Swiss gateways go on only where the payments app has a provider for them."""
		if "payments" not in frappe.get_installed_apps():
			self.skipTest("the payments app is not installed")
		SwissGatewayCase.configure_providers(self)

	def old_invoice(self, plans=(), countries=(), age=0, terms=None, introduction=None):
		for fieldname, value in (
			("age_control", int(bool(age))),
			("min_age", age),
			("introduction_text", introduction),
		):
			frappe.db.set_single_value(OLD_INVOICE, fieldname, value)
		frappe.db.set_single_value(OLD_INVOICE, "display_specific_conditions", int(bool(terms)))
		frappe.db.set_single_value(OLD_INVOICE, "terms_and_conditions", terms)
		parent = {"parent": OLD_INVOICE, "parenttype": OLD_INVOICE}
		for idx, plan in enumerate(plans, 1):
			values = {
				"doctype": "WebshopSI Invoice Installments",
				"idx": idx,
				"parentfield": "installment_plans",
			}
			frappe.get_doc({**values, **parent, **plan}).db_insert()
		for idx, country in enumerate(countries, 1):
			values = {"doctype": "WebshopSI Country", "idx": idx, "parentfield": "restricted_countries"}
			frappe.get_doc({**values, **parent, "country": country}).db_insert()
		return self.old_way("Invoice ZZ", OLD_INVOICE)

	def run_step(self):
		return payment_methods.run_payments(self.journal)

	def is_on(self, slug) -> bool:
		return bool(frappe.db.get_value(PROFILE_DOCTYPE, METHODS[slug][1], "enabled"))

	def secret_of(self, slug):
		return frappe.get_single(METHODS[slug][0]).get_password("private_key", raise_exception=False)


class TestKeys(PaymentMigrationCase):
	def test_stripe_comes_over_on_with_its_keys_and_the_secret_is_shown_nowhere(self):
		self.old_stripe()

		report = self.run_step()

		self.assertTrue(self.is_on("stripe"))
		settings = frappe.get_single(METHODS["stripe"][0])
		self.assertTrue(settings.public_key == PUBLIC)
		self.assertTrue(self.secret_of("stripe") == SECRET)
		self.assertEqual(settings.mode, "Test")
		self.assertEqual(report["carried"]["stripe"], {"on": True, "rules": [], "keys": True})
		self.assertEqual(report["to_enter"]["stripe"], ["webhook_secret"])
		for shown in (report, self.journal):
			self.assertNotIn(SECRET, json.dumps(shown, default=str))

	def test_live_keys_make_the_method_live(self):
		self.old_stripe(public=LIVE_PUBLIC, secret=LIVE_SECRET)

		self.run_step()

		self.assertEqual(frappe.get_single(METHODS["stripe"][0]).mode, "Live")

	def test_a_public_key_of_one_mode_and_a_secret_key_of_the_other_are_not_copied(self):
		self.old_stripe(public=LIVE_PUBLIC, secret=SECRET)

		report = self.run_step()

		self.assertFalse(self.is_on("stripe"))
		self.assertFalse(frappe.get_single(METHODS["stripe"][0]).public_key)
		self.assertEqual(report["not_carried"]["stripe:old_keys"], ["keys_mismatch"])
		self.assertEqual(report["to_enter"]["stripe"], ["api_keys"])

	def test_keys_left_at_their_first_letters_do_not_put_stripe_on(self):
		self.make_stripe_account("ZZ Bare", "pk_live_", "sk_live_")
		self.old_way("Stripe ZZ", "Stripe Settings", "ZZ Bare")

		report = self.run_step()

		self.assertFalse(self.is_on("stripe"))
		self.assertEqual(report["to_enter"]["stripe"], ["api_keys"])

	def test_stripe_without_keys_stays_off_and_the_merchant_is_told_to_enter_them(self):
		self.old_stripe(secret="")

		report = self.run_step()

		self.assertFalse(self.is_on("stripe"))
		self.assertEqual(report["to_enter"]["stripe"], ["api_keys"])
		self.assertEqual(report["carried"]["stripe"]["on"], False)

	def test_other_keys_already_typed_in_commera_are_not_replaced_and_stripe_stays_off(self):
		self.old_stripe(public=LIVE_PUBLIC, secret=LIVE_SECRET)
		self.type_keys_in_commera("pk_test_ZZ_own", "sk_test_ZZ_own")

		report = self.run_step()

		self.assertEqual(frappe.get_single(METHODS["stripe"][0]).public_key, "pk_test_ZZ_own")
		self.assertTrue(self.secret_of("stripe") == "sk_test_ZZ_own")
		self.assertFalse(self.is_on("stripe"))
		self.assertEqual(report["not_carried"]["stripe:old_keys"], ["commera_keys_differ"])
		self.assertNotIn("stripe", report["to_enter"])

	def test_the_same_keys_already_typed_in_commera_put_stripe_on(self):
		self.old_stripe()
		self.type_keys_in_commera(PUBLIC, SECRET)

		report = self.run_step()

		self.assertTrue(self.is_on("stripe"))
		self.assertEqual(report["carried"]["stripe"], {"on": True, "rules": [], "keys": False})

	def test_keys_in_commera_and_none_in_the_old_shop_are_not_taken_for_its_keys(self):
		self.old_stripe(secret="")
		self.type_keys_in_commera(PUBLIC, SECRET)

		report = self.run_step()

		self.assertFalse(self.is_on("stripe"))
		self.assertEqual(report["not_carried"]["stripe:old_keys"], ["commera_keys_unchecked"])
		self.assertNotIn("stripe", report["to_enter"])

	def test_the_account_a_row_names_is_the_only_one_whose_keys_are_taken(self):
		self.make_stripe_account("ZZ Other account", LIVE_PUBLIC, LIVE_SECRET)
		self.old_way("Stripe ZZ", "Stripe Settings", "ZZ account that is gone")

		report = self.run_step()

		self.assertFalse(self.is_on("stripe"))
		self.assertFalse(frappe.get_single(METHODS["stripe"][0]).public_key)
		self.assertEqual(report["not_carried"]["stripe:old_keys"], ["controller_missing"])
		self.assertEqual(report["to_enter"]["stripe"], ["api_keys"])

	def test_two_accounts_are_not_merged_into_one_set_of_keys(self):
		self.old_stripe(name="ZZ Stripe A", gateway="Stripe A ZZ")
		self.old_stripe(name="ZZ Stripe B", gateway="Stripe B ZZ", public=LIVE_PUBLIC, secret=LIVE_SECRET)

		report = self.run_step()

		self.assertFalse(self.is_on("stripe"))
		self.assertFalse(frappe.get_single(METHODS["stripe"][0]).public_key)
		self.assertEqual(report["not_carried"]["stripe:old_keys"], ["several_accounts"])

	def test_the_only_account_of_the_site_serves_a_way_to_pay_that_names_none(self):
		frappe.db.delete("Stripe Settings")
		self.make_stripe_account("ZZ Only account")
		self.old_way("Stripe ZZ", "Stripe Settings")

		self.run_step()

		self.assertTrue(self.is_on("stripe"))
		self.assertTrue(frappe.get_single(METHODS["stripe"][0]).public_key == PUBLIC)

	def test_a_method_that_fails_never_says_a_key_and_is_put_back(self):
		self.old_stripe()

		with patch.object(
			payment_methods, "turn_on", side_effect=frappe.ValidationError(f"refused {SECRET}")
		):
			report = self.run_step()

		self.assertEqual(report["not_carried"]["stripe:failed"], ["ValidationError"])
		self.assertFalse(self.is_on("stripe"))
		self.assertFalse(frappe.get_single(METHODS["stripe"][0]).public_key)
		self.assertFalse(self.secret_of("stripe"))
		for shown in (report, self.journal):
			self.assertNotIn(SECRET, json.dumps(shown, default=str))

	def test_paypal_comes_over_off_with_its_rules_and_is_named_for_its_keys(self):
		self.old_way("PayPal ZZ", "PayPal Settings", only_customer_group=self.group)

		report = self.run_step()

		self.assertFalse(self.is_on("paypal"))
		self.assertEqual(report["to_enter"]["paypal"], ["api_keys"])
		rules = method_rules.read_method_rules(METHODS["paypal"][0])
		self.assertEqual(rules["customer_groups"], [self.group])


class TestWhatTheRowsSay(PaymentMigrationCase):
	def make_wire(self):
		mode = frappe.get_doc({"doctype": "Mode of Payment", "mode_of_payment": "ZZ Wire", "type": "Bank"})
		if not frappe.db.exists("Mode of Payment", mode.mode_of_payment):
			mode.insert(ignore_permissions=True)

	def test_transfer_and_invoice_rows_carry_group_payment_terms_and_mode_of_payment(self):
		self.make_wire()
		self.old_way(
			"Bank Transfer ZZ",
			settlement="Transfer before shipping",
			only_customer_group=self.group,
			payment_terms_template=self.terms,
			mode_of_payment="ZZ Wire",
		)
		self.old_way("On Account ZZ", settlement="On account", payment_terms_template=self.terms)

		with patch(QR_MODES, return_value=["ZZ Wire"]):
			self.run_step()

		transfer = frappe.get_single(METHODS["transfer_before_shipping"][0])
		self.assertEqual(
			(transfer.payment_terms_template, transfer.mode_of_payment, transfer.enabled),
			(self.terms, "ZZ Wire", 1),
		)
		self.assertEqual(method_rules.read_method_rules(transfer.doctype)["customer_groups"], [self.group])
		self.assertEqual(frappe.get_single(METHODS["on_account"][0]).payment_terms_template, self.terms)
		self.assertTrue(self.is_on("transfer_before_shipping") and self.is_on("on_account"))

	def test_a_mode_of_payment_that_cannot_draw_the_qr_bill_is_named_and_the_transfer_still_comes_over(self):
		self.make_wire()
		self.old_way(
			"Bank Transfer ZZ",
			settlement="Transfer before shipping",
			only_customer_group=self.group,
			mode_of_payment="ZZ Draft",
		)

		with patch(QR_MODES, return_value=["ZZ Wire"]):
			report = self.run_step()
			transfer = frappe.get_single(METHODS["transfer_before_shipping"][0])
			undone = payment_methods.undo_payments(self.journal)

		self.assertEqual(report["not_carried"]["transfer_before_shipping:mode_of_payment"], ["not_a_qr_mode"])
		self.assertEqual((transfer.enabled, transfer.mode_of_payment), (1, "ZZ Wire"))
		self.assertEqual(undone["undone"], ["transfer_before_shipping"])
		self.assertFalse(frappe.get_single(METHODS["transfer_before_shipping"][0]).mode_of_payment)

	def test_a_transfer_that_leaves_the_choice_of_the_bank_open_comes_over_off_with_its_rules_and_home_says_it(
		self,
	):
		self.add_row(None, settlement="Transfer before shipping", only_customer_group=self.group)

		with patch(QR_MODES, return_value=["ZZ Draft", "ZZ Wire"]):
			self.assertEqual(payment_methods.get_keys_to_enter(), ["transfer_before_shipping"])
			report = self.run_step()

		doctype, label = METHODS["transfer_before_shipping"]
		self.assertFalse(self.is_on("transfer_before_shipping"))
		self.assertEqual(report["not_carried"], {})
		self.assertEqual(report["to_enter"]["transfer_before_shipping"], ["mode_of_payment"])
		self.assertEqual(method_rules.read_method_rules(doctype)["customer_groups"], [self.group])
		with patch.object(migration, "get_journal", return_value=self.journal):
			self.assertEqual(payment_methods.get_waiting(), [frappe._(label)])
			save_profile(get_payment_integration("transfer_before_shipping"), 1)
			self.assertEqual(payment_methods.get_waiting(), [])

	def test_a_provider_without_an_account_comes_over_off_and_home_says_it(self):
		self.need_swiss()
		self.old_way("Twint ZZ", "Twint Bridge Settings", only_customer_group=self.group)

		with patch("commera.commera_swiss_payments.gateway.TwintGateway.find_provider", return_value=None):
			report = self.run_step()

		self.assertFalse(self.is_on("twint"))
		self.assertEqual(report["to_enter"]["twint"], ["provider_account"])
		self.assertEqual(method_rules.read_method_rules(METHODS["twint"][0])["customer_groups"], [self.group])
		with patch.object(migration, "get_journal", return_value=self.journal):
			self.assertEqual(payment_methods.get_waiting(), ["TWINT"])

	def test_a_method_an_earlier_takeover_could_not_bring_over_is_said_too(self):
		journal = {"payments": {"named": {"not_carried": {"twint:failed": ["ValidationError: no account"]}}}}
		with patch.object(migration, "get_journal", return_value=journal):
			self.assertEqual(payment_methods.get_waiting(), ["TWINT"])

	def test_a_transfer_row_that_names_no_gateway_account_still_comes_over(self):
		self.add_row(None, settlement="Transfer before shipping", only_customer_group=self.group)

		with patch(QR_MODES, return_value=[]):
			report = self.run_step()

		self.assertTrue(self.is_on("transfer_before_shipping"))
		self.assertEqual(list(report["carried"]), ["transfer_before_shipping"])

	def test_the_invoice_settings_become_plans_countries_age_and_terms(self):
		plans = [
			{"title": "ZZ Three times", "payment_terms_template": self.terms, "maximum_amount": 500},
			{"title": "ZZ Once", "payment_terms_template": self.terms, "minimum_amount": 500},
		]
		self.old_invoice(plans=plans, countries=["Switzerland"], age=18, terms=self.sale_terms)

		report = self.run_step()

		rules = method_rules.read_method_rules(METHODS["on_account"][0])
		self.assertEqual(
			[plan["title"] for plan in rules["installment_plans"]], ["ZZ Three times", "ZZ Once"]
		)
		self.assertEqual(rules["installment_plans"][0]["maximum_amount"], 500)
		self.assertEqual(rules["allowed_countries"], ["Switzerland"])
		self.assertEqual(rules["minimum_age"], 18)
		self.assertEqual(rules["terms"], self.sale_terms)
		self.assertTrue(self.is_on("on_account"))
		self.assertEqual(
			sorted(report["carried"]["on_account"]["rules"]),
			["allowed_countries", "installment_plans", "minimum_age", "terms"],
		)

	def test_a_plan_with_a_fee_the_site_cannot_charge_is_named_and_the_rest_comes_over(self):
		plans = [{"title": "ZZ Fee", "payment_terms_template": self.terms, "fee_percentage": 2}]
		self.old_invoice(plans=plans, countries=["Switzerland"], age=18)

		with patch.object(method_rules, "fee_engine", return_value=None):
			report = self.run_step()

		self.assertIn("on_account:installment_plans", report["not_carried"])
		rules = method_rules.read_method_rules(METHODS["on_account"][0])
		self.assertEqual(
			(rules["installment_plans"], rules["allowed_countries"], rules["minimum_age"]),
			([], ["Switzerland"], 18),
		)
		self.assertTrue(self.is_on("on_account"))

	def test_the_introduction_text_of_the_invoice_has_no_place_and_is_named(self):
		self.old_invoice(introduction="Pay within 30 days")

		report = self.run_step()

		self.assertEqual(report["not_carried"]["on_account:invoice_introduction_text"], ["no_equivalent"])

	def test_an_invoice_for_everybody_is_named_because_commera_opens_it_to_resellers_only(self):
		self.old_invoice()

		report = self.run_step()

		self.assertEqual(report["not_carried"]["on_account:audience"], ["resellers_only"])

	def test_an_invoice_for_a_group_is_not_narrowed_so_nothing_is_said(self):
		self.old_invoice()
		frappe.db.set_value(
			"Webshop Payment Method", {"parenttype": "Webshop Settings"}, "only_customer_group", self.group
		)

		report = self.run_step()

		self.assertNotIn("on_account:audience", report["not_carried"])

	def test_the_payrexx_rows_make_one_method_and_a_restricted_tile_is_named(self):
		self.need_swiss()
		self.old_way("Payrexx ZZ", "Provider Channel Settings", "payrexx-payrexx_web")
		self.old_way("Payrexx TWINT ZZ", restrict_payment_methods="twint")

		report = self.run_step()

		self.assertTrue(self.is_on("payrexx"))
		self.assertEqual(list(report["carried"]), ["payrexx"])
		self.assertEqual(report["not_carried"]["Payrexx TWINT ZZ account"], ["tile_restriction"])

	def test_two_rows_of_one_method_for_two_groups_make_both_groups(self):
		self.need_swiss()
		other = make_customer_group("ZZ Club")
		self.old_way(
			"Payrexx ZZ", "Provider Channel Settings", "payrexx-payrexx_web", only_customer_group=self.group
		)
		self.old_way("Payrexx Two ZZ", only_customer_group=other)

		self.run_step()

		rules = method_rules.read_method_rules(METHODS["payrexx"][0])
		self.assertEqual(sorted(rules["customer_groups"]), sorted([self.group, other]))

	def test_a_row_for_everybody_opens_the_method_to_everybody(self):
		self.need_swiss()
		self.old_way(
			"Payrexx ZZ", "Provider Channel Settings", "payrexx-payrexx_web", only_customer_group=self.group
		)
		self.old_way("Payrexx Two ZZ")

		self.run_step()

		self.assertEqual(method_rules.read_method_rules(METHODS["payrexx"][0])["customer_groups"], [])
		self.assertTrue(self.is_on("payrexx"))

	def test_a_payment_term_of_a_way_to_pay_that_has_no_field_for_it_is_named(self):
		self.need_swiss()
		self.old_way(
			"Payrexx ZZ",
			"Provider Channel Settings",
			"payrexx-payrexx_web",
			payment_terms_template=self.terms,
		)

		report = self.run_step()

		self.assertEqual(report["not_carried"]["payrexx:payment_terms_template"], ["no_equivalent"])

	def test_twint_comes_over_off_where_the_account_it_pays_is_not_certain(self):
		self.need_swiss()
		self.old_way("Twint ZZ", "Twint Bridge Settings", only_customer_group=self.group)

		with patch("commera.commera_swiss_payments.gateway.find_merchant", return_value=None):
			report = self.run_step()

		self.assertFalse(self.is_on("twint"))
		self.assertEqual(report["to_enter"]["twint"], ["provider_account"])
		self.assertEqual(method_rules.read_method_rules(METHODS["twint"][0])["customer_groups"], [self.group])

	def test_each_swiss_provider_is_found_by_its_gateway(self):
		self.need_swiss()
		self.old_way("Wallee ZZ", "Wallee Settings")
		self.old_way("Twint ZZ", "Twint Bridge Settings", "ZZ-uuid")

		self.run_step()

		self.assertTrue(self.is_on("wallee") and self.is_on("twint"))


class TestWhatCannotComeOver(PaymentMigrationCase):
	def test_a_way_to_pay_without_equivalent_is_named_and_the_others_still_come_over(self):
		self.need_swiss()
		self.old_way("Braintree ZZ", "Braintree Settings")
		self.old_way("Wallee ZZ", "Wallee Settings")

		report = self.run_step()

		self.assertEqual(report["not_carried"]["Braintree ZZ"], ["no_equivalent"])
		self.assertTrue(self.is_on("wallee"))

	def test_a_method_already_on_in_commera_is_kept_as_the_merchant_has_it(self):
		self.need_swiss()
		self.old_way("Twint ZZ", "Twint Bridge Settings", only_customer_group=self.group)
		integration = get_payment_integration("twint")
		save_profile(integration, 1)

		report = self.run_step()

		self.assertEqual(report["kept"], ["twint"])
		self.assertEqual(method_rules.read_method_rules(METHODS["twint"][0])["customer_groups"], [])
		self.assertNotIn("twint", self.journal["payments"]["carried"])

	def test_a_method_that_fails_is_put_back_as_it_was_and_the_others_go_on(self):
		self.need_swiss()
		self.old_stripe()
		self.old_way("Wallee ZZ", "Wallee Settings", only_customer_group=self.group)
		original = payment_methods.turn_on

		def refuse(integration):
			if integration["slug"] == "wallee":
				raise frappe.ValidationError("ZZ refused")
			return original(integration)

		with patch.object(payment_methods, "turn_on", side_effect=refuse):
			report = self.run_step()

		self.assertFalse(self.is_on("wallee"))
		self.assertEqual(report["not_carried"]["wallee:failed"], ["ValidationError: ZZ refused"])
		self.assertEqual(method_rules.read_method_rules(METHODS["wallee"][0])["customer_groups"], [])
		self.assertNotIn("wallee", self.journal["payments"]["carried"])
		self.assertTrue(self.is_on("stripe"))

	def test_a_site_without_the_old_shop_has_nothing_to_carry(self):
		with patch.object(payment_methods, "get_old_rows", return_value=[]):
			report = self.run_step()

		self.assertEqual(report, {"carried": {}, "kept": [], "to_enter": {}, "not_carried": {}})


class TestRerunAndRollback(PaymentMigrationCase):
	def test_a_second_run_changes_nothing_and_does_not_turn_back_on_what_the_merchant_turned_off(self):
		self.need_swiss()
		self.old_stripe()
		self.old_way("Wallee ZZ", "Wallee Settings", only_customer_group=self.group)
		self.run_step()
		self.assertIn("wallee", self.journal["payments"]["carried"])
		frappe.db.set_value(PROFILE_DOCTYPE, METHODS["wallee"][1], "enabled", 0)
		before = json.dumps(self.journal, sort_keys=True, default=str)
		groups = method_rules.read_method_rules(METHODS["wallee"][0])["customer_groups"]

		again = self.run_step()

		self.assertEqual(again["carried"], {})
		self.assertFalse(self.is_on("wallee"))
		self.assertTrue(self.is_on("stripe"))
		self.assertEqual(method_rules.read_method_rules(METHODS["wallee"][0])["customer_groups"], groups)
		self.assertEqual(json.dumps(self.journal, sort_keys=True, default=str), before)

	def test_a_second_run_says_again_what_the_merchant_still_has_to_enter(self):
		self.old_way("PayPal ZZ", "PayPal Settings")
		self.old_stripe()
		self.run_step()

		again = self.run_step()

		self.assertEqual(again["to_enter"], {"paypal": ["api_keys"], "stripe": ["webhook_secret"]})

	def test_a_method_kept_at_the_first_run_is_not_turned_on_by_the_second_after_the_merchant_turned_it_off(
		self,
	):
		self.need_swiss()
		self.old_way("Twint ZZ", "Twint Bridge Settings")
		save_profile(get_payment_integration("twint"), 1)
		self.run_step()
		save_profile(get_payment_integration("twint"), 0)

		again = self.run_step()

		self.assertFalse(self.is_on("twint"))
		self.assertEqual(again["kept"], ["twint"])

	def test_the_rollback_puts_every_method_back_as_it_was(self):
		self.old_stripe()
		self.old_way(
			"Bank Transfer ZZ", settlement="Transfer before shipping", only_customer_group=self.group
		)
		self.old_invoice(countries=["Switzerland"], age=18)
		with patch(QR_MODES, return_value=[]):
			self.run_step()
		self.assertTrue(self.is_on("stripe") and self.is_on("on_account"))

		undone = payment_methods.undo_payments(self.journal)

		self.assertEqual(sorted(undone["undone"]), ["on_account", "stripe", "transfer_before_shipping"])
		for slug in ("stripe", "on_account", "transfer_before_shipping"):
			self.assertFalse(self.is_on(slug))
		stripe = frappe.get_single(METHODS["stripe"][0])
		self.assertFalse(stripe.public_key)
		self.assertFalse(self.secret_of("stripe"))
		self.assertEqual(stripe.mode, "Test")
		account = method_rules.read_method_rules(METHODS["on_account"][0])
		self.assertEqual((account["allowed_countries"], account["minimum_age"]), ([], 0))
		self.assertEqual(
			method_rules.read_method_rules(METHODS["transfer_before_shipping"][0])["customer_groups"], []
		)

	def test_the_rollback_leaves_on_a_method_the_merchant_turned_on_after_the_run_left_it_off(self):
		self.old_way("PayPal ZZ", "PayPal Settings", only_customer_group=self.group)
		self.run_step()
		# The merchant's own gesture: a profile saved on, which a bare database write is not (PayPal had no profile yet).
		save_profile(get_payment_integration("paypal"), 1)

		payment_methods.undo_payments(self.journal)

		self.assertTrue(self.is_on("paypal"))
		# Its rule stays with it: a method kept for one group never opens to everyone.
		self.assertEqual(
			method_rules.read_method_rules(METHODS["paypal"][0])["customer_groups"], [self.group]
		)

	def test_stripe_put_on_with_bare_keys_by_an_earlier_run_is_turned_off_by_the_next(self):
		self.make_stripe_account("ZZ Bare", "pk_live_", "sk_live_")
		self.old_way("Stripe ZZ", "Stripe Settings", "ZZ Bare")
		with patch.object(payment_methods, "is_whole", return_value=True):
			self.run_step()
		self.assertTrue(self.is_on("stripe"))

		report = self.run_step()

		self.assertFalse(self.is_on("stripe"))
		self.assertEqual(report["to_enter"]["stripe"], ["api_keys"])

	def test_a_bare_secret_beside_a_whole_public_key_turns_stripe_off_too(self):
		self.old_stripe(secret="sk_test_", name="ZZ Bare")
		with patch.object(payment_methods, "is_whole", return_value=True):
			self.run_step()
		self.assertTrue(self.is_on("stripe"))

		report = self.run_step()

		self.assertFalse(self.is_on("stripe"))
		self.assertEqual(report["to_enter"]["stripe"], ["api_keys"])

	def test_stripe_turned_off_for_its_bare_keys_stays_off_at_the_next_runs(self):
		self.old_stripe("pk_live_", "sk_live_", name="ZZ Bare")

		for _run in range(3):
			report = self.run_step()
			self.assertFalse(self.is_on("stripe"))
			self.assertEqual(report["to_enter"]["stripe"], ["api_keys"])

	def test_keys_the_merchant_typed_over_bare_ones_are_never_turned_off(self):
		self.old_stripe("pk_live_", "sk_live_", name="ZZ Bare")
		with patch.object(payment_methods, "is_whole", return_value=True):
			self.run_step()
		self.type_keys_in_commera(PUBLIC, SECRET)

		self.run_step()
		self.assertTrue(self.is_on("stripe"))

		undone = payment_methods.undo_payments(self.journal)

		self.assertTrue(self.is_on("stripe"))
		self.assertNotIn("stripe", undone["undone"])
		self.assertTrue(self.secret_of("stripe") == SECRET)

	def test_the_rollback_leaves_a_rule_the_merchant_rewrote_after_the_run(self):
		self.old_invoice(countries=["Switzerland"])
		self.run_step()
		method_rules.write_method_rules(METHODS["on_account"][0], {"allowed_countries": ["France"]})

		payment_methods.undo_payments(self.journal)

		rules = method_rules.read_method_rules(METHODS["on_account"][0])
		self.assertEqual(rules["allowed_countries"], ["France"])


class TestInTheMigration(PaymentMigrationCase):
	def test_the_step_is_one_of_the_migration_and_rolls_back_with_it(self):
		self.need_swiss()
		self.assertIn("payments", migration.STEPS)
		self.old_way("Wallee ZZ", "Wallee Settings")

		report = migration.RUNNERS["payments"](self.journal, [], {})
		self.assertEqual(list(report["carried"]), ["wallee"])
		self.assertTrue(self.is_on("wallee"))

		migration.UNDO["payments"](self.journal)
		self.assertFalse(self.is_on("wallee"))
