# //// Neoffice — added file (no upstream equivalent). The shop is paid on the Stripe account connected in Neoffice.
"""Stripe is connected once, on Neoffice's own page: the shop offers the card with those keys, and reads them at each payment."""

import json
from unittest.mock import patch

import frappe

from commera.api.admin.integrations import describe_integration
from commera.api.admin.payments import get_payment_integration, save_payment_integration
from commera.commera_payment_gateways import neoffice_stripe
from commera.commera_payment_gateways.accounts import list_ready
from commera.commera_swiss_payments.gateway import REQUEST_DOCTYPE
from commera.tests.stand_ins import stand_in
from commera.tests.test_admin_markets import make_user
from commera.tests.test_market_payment_methods import make_gateway
from commera.tests.test_payment_migration import (
	LIVE_PUBLIC,
	LIVE_SECRET,
	PUBLIC,
	SECRET,
	PaymentMigrationCase,
)

ACCOUNT = "ZZ Stripe account"
SETTINGS = "Stripe Gateway Settings"
CONTROLLER = "commera.commera_payment_gateways.doctype.stripe_gateway_settings.stripe_gateway_settings"
OWN_PUBLIC = "pk_test_ZZ_own_public_value"
OWN_SECRET = "sk_test_ZZ_own_secret_value"
CONNECTED = {"is_connected": True, "url": "/app/stripe-setup-wizard"}


class TestNeofficeStripeKeys(PaymentMigrationCase):
	def card(self) -> dict:
		return describe_integration(get_payment_integration("stripe"))

	def connect_in_neoffice(self, public=PUBLIC, secret=SECRET):
		"""What « Connect » does on the payments app's page of Stripe, once Stripe has accepted the keys."""
		if not frappe.db.exists("Stripe Settings", ACCOUNT):
			return self.old_stripe(public, secret, name=ACCOUNT)
		account = frappe.get_doc("Stripe Settings", ACCOUNT)
		account.publishable_key, account.secret_key = public, secret
		account.flags.ignore_mandatory = True
		account.save(ignore_permissions=True)

	def leave_first_letters(self):
		"""What a takeover left where the former shop's keys had never been typed."""
		self.type_keys_in_commera("pk_live_", "sk_live_")

	def assert_paid_with(self, public, secret):
		"""The secret a payment is asked with, and the public key the buyer's page draws the form with."""
		settings = frappe.get_doc(SETTINGS)
		with (
			patch.object(frappe, "in_test", False),
			patch.object(neoffice_stripe, "LiveStripeClient") as client,
			patch("bwh_payments_core.connectors.stripe.gateway.LiveStripeClient", client),
		):
			settings.get_client()
			fields = settings.get_checkout_fields()
		self.assertTrue(client.call_args.args == (secret,), "another secret key")
		self.assertTrue(fields["publishable_key"] == public, "another public key")

	def test_keys_connected_after_the_takeover_are_enough_to_switch_the_card_on(self):
		self.leave_first_letters()
		self.connect_in_neoffice()

		self.assertEqual((self.card()["configured"], self.card()["missing"]), (True, []))
		card = save_payment_integration("stripe", 1, {})

		self.assertTrue(card["enabled"])
		self.assert_paid_with(PUBLIC, SECRET)
		self.assert_reads(PUBLIC, SECRET)

	def test_a_card_left_on_without_keys_is_not_offered_and_works_once_stripe_is_connected(self):
		self.leave_first_letters()
		make_gateway("Stripe", SETTINGS)  # the profile is made where the site has none
		frappe.db.set_value("Payment Gateway Profile", "Stripe", "enabled", 1)

		self.assertEqual(list_ready(["Stripe"]), [])
		self.connect_in_neoffice()

		self.assertEqual(list_ready(["Stripe"]), ["Stripe"])
		self.assert_paid_with(PUBLIC, SECRET)

	def test_the_keys_replaced_in_neoffice_are_the_next_payments(self):
		self.connect_in_neoffice()
		self.assertTrue(save_payment_integration("stripe", 1, {})["test_mode"])

		self.connect_in_neoffice(LIVE_PUBLIC, LIVE_SECRET)

		self.assert_paid_with(LIVE_PUBLIC, LIVE_SECRET)
		self.assertFalse(self.card()["test_mode"])

	def test_keys_are_accepted_in_neoffice_whatever_the_shops_settings_hold(self):
		self.connect_in_neoffice()
		save_payment_integration("stripe", 1, {})

		with patch(f"{CONTROLLER}.StripeGatewaySettings.save", side_effect=frappe.ValidationError):
			self.connect_in_neoffice(LIVE_PUBLIC, LIVE_SECRET)

		self.assert_paid_with(LIVE_PUBLIC, LIVE_SECRET)

	def test_an_account_of_neoffice_that_cannot_be_used_takes_no_card_on_former_keys(self):
		card = save_payment_integration("stripe", 1, {"public_key": OWN_PUBLIC, "private_key": OWN_SECRET})
		self.assertNotIn("connection", card, "the shop alone has keys: their fields stay")
		self.assertEqual(list_ready(["Stripe"]), ["Stripe"])

		self.connect_in_neoffice(PUBLIC, LIVE_SECRET)

		self.assertEqual(list_ready(["Stripe"]), [])
		self.assertEqual(self.card()["connection"], {**CONNECTED, "is_connected": False})

	def switch_off_in_neoffice(self):
		provider = {"driver_class": ["like", "payments.drivers.stripe.%"]}
		frappe.db.set_value("Payment Provider", provider, "enabled", 0)

	def test_an_account_switched_off_in_neoffice_takes_no_payment_and_answers_for_those_it_took(self):
		self.connect_in_neoffice()
		save_payment_integration("stripe", 1, {})
		self.assertEqual(list_ready(["Stripe"]), ["Stripe"])

		self.switch_off_in_neoffice()

		self.assertEqual(list_ready(["Stripe"]), [])
		self.assertEqual(self.card()["connection"]["is_connected"], False)
		# A buyer who has just paid, a refund: Stripe is asked with the same keys.
		self.assert_paid_with(PUBLIC, SECRET)

	def test_the_card_can_be_switched_off_whatever_the_state_of_the_account(self):
		self.connect_in_neoffice()
		save_payment_integration("stripe", 1, {})
		self.switch_off_in_neoffice()

		self.assertFalse(save_payment_integration("stripe", 0, {})["enabled"])
		self.assertRaises(frappe.ValidationError, save_payment_integration, "stripe", 1, {})

	def test_an_account_deleted_in_neoffice_leaves_the_shop_without_keys(self):
		"""The keys typed in the shop before are not kept beside the account: the card would be taken on them afterwards."""
		self.type_keys_in_commera(OWN_PUBLIC, OWN_SECRET)
		self.connect_in_neoffice()
		save_payment_integration("stripe", 1, {})

		frappe.db.delete("Stripe Settings")

		self.assertEqual(list_ready(["Stripe"]), [])

	def test_a_trial_payment_left_open_is_over_once_the_shop_is_on_the_real_keys(self):
		self.connect_in_neoffice()
		settings = frappe.get_doc(SETTINGS)
		with patch(f"{CONTROLLER}.StripeGateway.get_payment_status", return_value="Pending"):
			self.assertEqual(settings.get_payment_status("cs_test_zz"), "Pending")
			self.connect_in_neoffice(LIVE_PUBLIC, LIVE_SECRET)
			self.assertEqual(settings.get_payment_status("cs_test_zz"), "Expired")
			self.assertEqual(settings.get_payment_status("cs_live_zz"), "Pending")

	def open_payment(self, name, amount, currency="CHF", order_ref=None):
		"""On Stripe's own page, unless it is one typed in the shop's (`pi_…`)."""
		values = {"doctype": REQUEST_DOCTYPE, "gateway": "Stripe", "status": "Pending"}
		values["order_ref"] = order_ref or f"cs_zz_{name}"
		values |= {"name": name, "amount": amount, "currency_code": currency}
		frappe.get_doc(values).db_insert()

	def hear_from_stripe(self, event_type="payment_intent.succeeded", signed=1, **paid) -> list[str]:
		"""Neoffice keeps an event of Stripe; the open payments of the shop read then."""
		values = {"doctype": "Webhook Event Log", "status": "Queued", "event_type": event_type}
		values |= {"event_id": f"evt_{frappe.generate_hash()}", "signature_valid": signed}
		values["raw_payload"] = json.dumps({"data": {"object": paid}})
		with patch("commera.checkout.jobs.sweep_payment_request") as read:
			log = frappe.get_doc(values).insert(ignore_permissions=True, ignore_mandatory=True)
		self.assertTrue(frappe.db.exists("Webhook Event Log", log.name), "the event was lost")
		return [call.args[0] for call in read.call_args_list]

	def test_a_payment_stripe_tells_neoffice_of_is_read_at_once_for_the_shop(self):
		self.open_payment("ZZ-GPR-47", 47)
		self.open_payment("ZZ-GPR-48", 48)
		self.open_payment("ZZ-GPR-JPY", 4700, "JPY")
		paid = {"id": "pi_zz", "amount": 4700, "currency": "chf"}

		self.assertEqual(self.hear_from_stripe(**paid), ["ZZ-GPR-47"])
		self.assertEqual(self.hear_from_stripe(id="pi_zz", amount=4700, currency="jpy"), ["ZZ-GPR-JPY"])
		self.assertEqual(self.hear_from_stripe("payment_intent.created", **paid), [])
		self.assertEqual(self.hear_from_stripe(signed=0, **paid), [])

	def test_a_payment_typed_in_the_page_is_read_alone(self):
		self.open_payment("ZZ-GPR-A", 53, order_ref="pi_zz_a")
		self.open_payment("ZZ-GPR-B", 53, order_ref="pi_zz_b")
		self.open_payment("ZZ-GPR-C", 53)

		self.assertEqual(self.hear_from_stripe(id="pi_zz_b", amount=5300, currency="chf"), ["ZZ-GPR-B"])
		self.assertEqual(self.hear_from_stripe(id="pi_zz_c", amount=5300, currency="chf"), ["ZZ-GPR-C"])

	def test_an_event_of_stripe_is_kept_whatever_the_shop_makes_of_it(self):
		"""The tills are paid by it too."""
		self.assertEqual(self.hear_from_stripe(id="pi_zz_without_an_amount"), [])
		with patch.object(frappe, "enqueue", side_effect=frappe.QueueOverloaded("full")):
			self.assertEqual(self.hear_from_stripe(amount=4700, currency="chf"), [])

	def test_the_card_asks_no_key_that_neoffice_holds_and_never_shows_the_secret(self):
		self.connect_in_neoffice()

		before = self.card()
		after = save_payment_integration("stripe", 1, {})

		for card in (before, after):
			self.assertEqual(card["connection"], CONNECTED)
			self.assertEqual((card["groups"], card["webhook_url"], card["test_mode"]), ([], None, True))
		self.assertNotIn(SECRET, json.dumps([before, after], default=str))

	def test_whoever_runs_the_shop_reads_that_the_card_comes_from_neoffice(self):
		"""He read « your administrator changes these » and nothing of where. The way there is for whoever may take it."""
		self.connect_in_neoffice()
		save_payment_integration("stripe", 1, {})
		admin, accountant = make_user("Commera Admin"), make_user("Commera Admin")
		frappe.get_doc("User", accountant).add_roles("Accounts Manager")

		with patch.dict(frappe.local.flags, {"in_test": False}):
			with self.set_user(admin):
				card = self.card()
				self.assertEqual(card["connection"], {"is_connected": True, "url": None})
				self.assertEqual((card["groups"], card["webhook_url"], card["test_mode"]), ([], None, True))
				self.assertNotIn(SECRET, json.dumps(card, default=str))
			with self.set_user(accountant):
				self.assertEqual(self.card()["connection"], CONNECTED)

	def test_without_stripe_anywhere_the_card_leads_to_neoffices_page(self):
		self.leave_first_letters()

		card = self.card()

		self.assertEqual(card["connection"], {**CONNECTED, "is_connected": False})
		self.assertEqual((card["groups"], card["missing"]), ([], ["public_key", "private_key"]))
		self.assertRaises(frappe.ValidationError, save_payment_integration, "stripe", 1, {})
		self.assertFalse(self.is_on("stripe"))

	def test_a_shop_alone_with_its_keys_is_paid_with_them_and_keeps_their_fields(self):
		card = save_payment_integration("stripe", 1, {"public_key": OWN_PUBLIC, "private_key": OWN_SECRET})

		self.assertNotIn("connection", card)
		self.assertTrue(card["groups"])
		self.assert_paid_with(OWN_PUBLIC, OWN_SECRET)

	def test_an_account_of_neoffice_never_filled_in_leaves_the_shop_on_its_own_keys(self):
		save_payment_integration("stripe", 1, {"public_key": OWN_PUBLIC, "private_key": OWN_SECRET})
		self.connect_in_neoffice()
		frappe.db.set_value("Stripe Settings", ACCOUNT, "publishable_key", "pk_live_")

		self.assertEqual(list_ready(["Stripe"]), ["Stripe"])
		save_payment_integration("stripe", 0, {})
		save_payment_integration("stripe", 1, {})
		self.assert_paid_with(OWN_PUBLIC, OWN_SECRET)

	def test_a_payments_app_without_neoffices_page_leaves_the_shop_on_its_own_keys(self):
		save_payment_integration("stripe", 1, {"public_key": OWN_PUBLIC, "private_key": OWN_SECRET})
		self.connect_in_neoffice()

		with stand_in({"payments.api.stripe_setup": None}):
			self.assertEqual(list_ready(["Stripe"]), ["Stripe"])
			self.assert_paid_with(OWN_PUBLIC, OWN_SECRET)

	def test_connecting_in_neoffice_does_not_put_the_card_in_a_shop_that_never_asked(self):
		self.connect_in_neoffice()

		self.assertFalse(self.is_on("stripe"))

	def test_the_takeover_reads_the_first_letters_as_no_key(self):
		self.leave_first_letters()
		self.connect_in_neoffice()

		report = self.run_step()

		self.assertTrue(self.is_on("stripe"))
		self.assertNotIn("stripe:old_keys", report["not_carried"])
		self.assert_paid_with(PUBLIC, SECRET)

	def test_the_takeover_never_moves_the_shop_to_another_account_without_a_word(self):
		self.connect_in_neoffice()

		with patch.object(neoffice_stripe, "find_connected_keys", return_value=(LIVE_PUBLIC, LIVE_SECRET)):
			self.run_step()

		self.assertFalse(self.is_on("stripe"))

	def test_neoffice_reads_where_the_shop_switches_the_card_on(self):
		self.connect_in_neoffice()
		screen = frappe.get_attr(frappe.get_hooks("payments_shop_screen")[-1])

		with patch("commera.webshop_catalog.takeover.is_serving", return_value=False):
			self.assertEqual(screen(), {"on": False, "url": "/commera/settings/payments?method=stripe"})
			save_payment_integration("stripe", 1, {})
			self.assertTrue(screen()["on"])
		with patch("commera.webshop_catalog.takeover.is_serving", return_value=True):
			self.assertIsNone(screen(), "the former shop still sells: its own settings are the ones to open")
