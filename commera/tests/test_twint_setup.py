# //// Neoffice — added file (no upstream equivalent). What turning TWINT on lays in the payments app, and the account it
# //// pays the shop on (commera_swiss_payments/twint_account.py).
"""A site whose shop never had TWINT's channel. The payments app runs for real, but for TWINT's engine: nothing is paid."""

from unittest.mock import patch

import frappe

from commera.api.admin.payments import save_payment_integration
from commera.commera_swiss_payments.twint_account import find_merchant
from commera.migrate import get_shop_company
from commera.tests.test_swiss_payments import SwissGatewayCase

CHANNEL = "twint_web"
MERCHANT = "zz-twint-merchant"
BINDING = "Provider Channel Settings"
TWINT_DRIVERS = ("like", "payments.drivers.twint.%")


class TestTwintIsSetUpForTheShop(SwissGatewayCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		from payments.drivers.registry import resolve_driver

		cls.resolve_driver = staticmethod(resolve_driver)

	def setUp(self):
		frappe.db.savepoint("before_the_twint_account")
		self.addCleanup(frappe.db.rollback, save_point="before_the_twint_account")
		super().setUp()
		# The way from a provider to its driver, which the other tests replace.
		for target in ("payments.api.intent.resolve_driver", "payments.drivers.registry.resolve_driver"):
			self.replace(target, self.resolve_driver)
		answer = {"success": True, "order_id": "zz-order", "pairing_token": "12345"}
		self.engine = self.replace("payments.drivers.twint.local_engine.execute", return_value=answer)

	def replace(self, target: str, *args, **kwargs):
		patcher = patch(target, *args, **kwargs)
		self.addCleanup(patcher.stop)
		return patcher.start()

	def configure_providers(self):
		"""TWINT as it is entered in the payments app: a provider and a merchant account. No channel, no binding."""
		frappe.db.set_value("Payment Provider", {"driver_class": TWINT_DRIVERS}, "enabled", 0)
		frappe.db.delete("Twint Bridge Settings")
		frappe.db.delete(BINDING, {"channel": CHANNEL})
		frappe.db.delete("Payment Channel", {"name": CHANNEL})
		self.provider = self.add_provider("zz_twint_a")
		self.add_merchant(MERCHANT)

	def add_provider(self, name: str) -> str:
		values = {
			"doctype": "Payment Provider",
			"provider_name": name,
			"display_label": name,
			"enabled": 1,
			"mode": "live",
			"driver_class": "payments.drivers.twint.php_bridge_driver.TwintPHPBridgeDriver",
			"credentials_json": frappe.as_json({"service_url": "https://hub.example.test"}),
		}
		return frappe.get_doc(values).insert(ignore_permissions=True).name

	def add_merchant(self, name: str, **values):
		account = {
			"doctype": "Twint Bridge Settings",
			"merchant_uuid": name,
			"display_label": name,
			"store_uuid": f"{name}-store",
			"p12_password": "zz",
			"enabled": 1,
			"environment": "production",
			"linked_company": get_shop_company(),
		}
		frappe.get_doc(account | values).insert(ignore_permissions=True)

	def get_bindings(self) -> list[tuple]:
		rows = frappe.get_all(BINDING, {"channel": CHANNEL}, ["provider", "enabled"])
		return [(row.provider, row.enabled) for row in rows]

	def get_asked(self) -> list[tuple]:
		"""What TWINT was asked, and for which merchant."""
		return [asked.args[1:3] for asked in self.engine.call_args_list]

	def get_merchant(self) -> str | None:
		return find_merchant(frappe.get_single("Twint Gateway Settings"))

	def test_turned_on_the_payment_is_read_captured_and_given_back_on_the_account_it_was_opened_on(self):
		self.enable_gateway("twint")
		self.assertEqual(self.get_bindings(), [(self.provider, 1)])
		_quotation, request = self.make_quotation_and_request("TWINT")
		self.assertTrue(request.order_url.endswith(f"/twint-pay?reference_id={request.name}"))
		# The shop changes account while the payment is open: the next ones go to the new account, not this one.
		frappe.db.set_value("Twint Bridge Settings", MERCHANT, "enabled", 0)
		self.add_merchant("zz-new-account")
		self.assertEqual(self.get_merchant(), "zz-new-account")

		self.engine.return_value = {"success": True, "transaction_status": "ORDER_CONFIRMATION_PENDING"}
		frappe.get_single("Twint Gateway Settings").get_payment_status(request.order_ref)
		self.engine.return_value = {"success": True}
		self.resolve_driver(self.provider, CHANNEL).refund("zz-order", 100)
		self.resolve_driver(self.provider, CHANNEL).cancel_intent("zz-order")

		commands = (
			"register_payment",
			"monitor_status",
			"confirm_payment",
			"refund_payment",
			"cancel_payment",
		)
		self.assertEqual(self.get_asked(), [(command, MERCHANT) for command in commands])

	def test_a_payment_does_not_start_once_the_account_is_no_longer_certain(self):
		self.enable_gateway("twint")
		self.add_merchant("zz-other-company", linked_company=self.get_other_company())
		self.name_on_provider("zz-other-company")
		self.add_merchant("zz-second")

		with self.assertRaisesRegex(frappe.ValidationError, "could not be started"):
			self.make_quotation_and_request("TWINT")

		self.assertEqual(self.get_asked(), [])

	def test_turned_on_twice_there_is_one_binding(self):
		self.enable_gateway("twint")
		self.enable_gateway("twint")

		self.assertEqual(self.get_bindings(), [(self.provider, 1)])

	def test_left_off_nothing_is_laid(self):
		save_payment_integration("twint", 0, {})

		self.assertFalse(frappe.db.exists("Payment Channel", CHANNEL))
		self.assertEqual(self.get_bindings(), [])

	def test_a_binding_switched_off_stays_off(self):
		self.enable_gateway("twint")
		frappe.db.set_value(BINDING, {"channel": CHANNEL}, "enabled", 0)

		self.enable_gateway("twint")

		self.assertEqual(self.get_bindings(), [(self.provider, 0)])

	def name_on_provider(self, merchant: str):
		credentials = frappe.as_json(
			{"service_url": "https://hub.example.test", "default_merchant_uuid": merchant}
		)
		frappe.db.set_value("Payment Provider", self.provider, "credentials_json", credentials)

	def get_other_company(self) -> str:
		company = frappe.db.get_value("Company", {"name": ("!=", get_shop_company())})
		self.assertTrue(company)
		return company

	def test_the_account_named_in_the_payments_app_is_held_to_the_same_before_and_after_twint_is_bound(self):
		self.add_merchant("zz-second")
		self.add_merchant("zz-other-company", linked_company=self.get_other_company())
		self.add_merchant("zz-no-company", linked_company=None)
		self.add_merchant("zz-switched-off", enabled=0)
		self.add_merchant("zz-trial", environment="sandbox")
		for bound in (False, True):
			if bound:
				self.name_on_provider("zz-second")
				self.enable_gateway("twint")
			for named in (
				"zz-other-company",
				"zz-no-company",
				"zz-switched-off",
				"zz-trial",
				"zz-unknown",
				" ",
			):
				with self.subTest(named, bound=bound):
					self.name_on_provider(named)
					self.assertIsNone(self.get_merchant())
			self.name_on_provider(" zz-second ")
			self.assertEqual(self.get_merchant(), "zz-second")

		frappe.db.set_value(BINDING, {"channel": CHANNEL}, "config_json", '{"default_merchant_uuid": " "}')
		self.assertEqual(self.get_merchant(), "zz-second")
		config = frappe.as_json({"default_merchant_uuid": MERCHANT})
		frappe.db.set_value(BINDING, {"channel": CHANNEL}, "config_json", config)
		self.assertEqual(self.get_merchant(), MERCHANT)

	def test_the_till_of_another_company_named_there_leaves_the_shop_its_own_account(self):
		self.add_merchant("zz-other-company", linked_company=self.get_other_company())
		self.name_on_provider("zz-other-company")

		self.enable_gateway("twint")

		self.assertEqual(self.get_merchant(), MERCHANT)

	def test_between_two_providers_bound_to_the_shop_nothing_is_guessed(self):
		self.enable_gateway("twint")
		self.add_provider("zz_twint_b")
		binding = {"doctype": BINDING, "provider": "zz_twint_b", "channel": CHANNEL, "enabled": 1}
		frappe.get_doc(binding).insert(ignore_permissions=True)
		self.assertIsNone(self.get_merchant())

		frappe.db.set_value("Payment Provider", "zz_twint_b", "mode", "test")

		self.assertEqual(self.get_merchant(), MERCHANT)

	def test_the_account_of_the_provider_comes_before_one_linked_to_none(self):
		self.add_merchant("zz-ours", linked_payment_provider=self.provider)

		self.assertEqual(self.get_merchant(), "zz-ours")

	def test_an_account_that_names_no_company_is_the_shops_where_there_is_one_company(self):
		frappe.db.set_value("Twint Bridge Settings", MERCHANT, "linked_company", None)
		self.assertIsNone(self.get_merchant())

		frappe.db.delete("Company", {"name": ("!=", get_shop_company())})

		self.assertEqual(self.get_merchant(), MERCHANT)

	def test_between_two_providers_twint_does_not_go_on(self):
		self.add_provider("zz_twint_b")

		self.assert_refused()

	def test_a_provider_beside_the_one_already_bound_is_not_bound_by_guess(self):
		self.enable_gateway("twint")
		frappe.db.set_value("Payment Provider", self.provider, "enabled", 0)
		self.add_provider("zz_twint_b")

		self.assertRaises(frappe.ValidationError, self.enable_gateway, "twint")

		self.assertEqual(self.get_bindings(), [(self.provider, 1)])

	def test_with_an_account_in_doubt_twint_does_not_go_on(self):
		other_company = self.get_other_company()
		self.add_provider("zz_twint_b")
		frappe.db.set_value("Payment Provider", "zz_twint_b", "enabled", 0)
		cases = {
			"none": [],
			"two accounts": [{}, {}],
			"switched off": [{"enabled": 0}],
			"its own is switched off, another is on": [
				{"linked_payment_provider": self.provider, "enabled": 0},
				{},
			],
			"another company's": [{"linked_company": other_company}],
			"another company's, though linked to the provider": [
				{"linked_company": other_company, "linked_payment_provider": self.provider}
			],
			"trial money under a live provider": [{"environment": "sandbox"}],
			"linked to another provider": [{"linked_payment_provider": "zz_twint_b"}],
		}
		for case, accounts in cases.items():
			with self.subTest(case):
				frappe.db.delete("Twint Bridge Settings")
				for number, values in enumerate(accounts):
					self.add_merchant(f"zz-merchant-{number}", **values)

				self.assert_refused()

	def assert_refused(self):
		with self.assertRaisesRegex(frappe.ValidationError, "surely its own"):
			self.enable_gateway("twint")
		self.assertEqual(self.get_bindings(), [])
