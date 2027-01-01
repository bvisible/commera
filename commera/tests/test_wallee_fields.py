# //// Neoffice — added file (no upstream equivalent). Wallee's fields are drawn on the checkout, as Stripe's are, and Wallee is
# //// told what the buyer already typed.
"""One transaction from the fields to the payment, kept by the server; and no question the checkout has asked already."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import frappe
from frappe.tests import UnitTestCase
from frappe.utils.data import add_days

from commera import invoice_payments
from commera.checkout import neo_payments
from commera.checkout import payments as checkout_payments
from commera.commera_swiss_payments import actions, wallee_fields
from commera.commera_swiss_payments.actions import get_payment_action, page_draws_forms
from commera.tests import test_swiss_payments as swiss

try:
	from frappe.tests.roles import as_role
except ImportError:  # upstream Frappe, which the second CI lane runs, has no personas
	from contextlib import nullcontext as as_role

SCRIPT = "https://wallee.example.test/iframe.js"
METHODS = [{"id": 7, "name": "Card (simulated)", "resolved_title": {"en-US": "Card", "fr-FR": "Carte"}}]


class FormDriver(swiss.StubDriver):
	"""Wallee's web driver: it opens a transaction for the fields, or keeps the one they were drawn on."""

	def __init__(self):
		super().__init__()
		self.opened = []

	def open_form(self, request, kept=None):
		self.opened.append((request, kept))
		return kept or f"form-{len(self.opened)}"

	def cancel_intent(self, provider_intent_id):
		from payments.drivers.base import DriverResponse

		return DriverResponse(status="requires_action", provider_intent_id=provider_intent_id)


class WalleeFieldsCase(swiss.SwissGatewayCase):
	def setUp(self):
		super().setUp()
		self.driver = FormDriver()
		for target in ("payments.api.intent.resolve_driver", "payments.drivers.registry.resolve_driver"):
			self.enterContext(patch(target, return_value=self.driver))
		for target, answer in (
			("_iframe_javascript_url", SCRIPT),
			("_payment_method_configurations", METHODS),
		):
			self.enterContext(patch(f"payments.integrations.wallee.api.{target}", return_value=answer))
		# Wallee has no call that reads a payment on its driver: what it says is set by each test.
		self.says = SimpleNamespace(status="requires_action")
		self.enterContext(
			patch(
				"commera.commera_swiss_payments.gateway.WalleeGateway.ask_provider",
				side_effect=lambda _intent: self.says.status,
			)
		)
		self.enable_gateway("wallee")
		self.gateway = frappe.get_doc("Wallee Gateway Settings")
		self.set_mode("iFrame")

	def set_mode(self, mode: str):
		provider = self.gateway.find_provider()
		if not frappe.db.exists("Wallee Settings", provider):
			account = {"doctype": "Wallee Settings", "provider": provider}
			frappe.get_doc(account).insert(ignore_permissions=True)
		frappe.db.set_value("Wallee Settings", provider, "payment_mode", mode)

	def make_cart(self, **values):
		self.item_code = self.create_item()
		self.customer = self.create_customer()
		self.contact_email = self.create_contact(self.customer)
		quotation = self.create_cart_quotation()
		if values:
			quotation.db_set(values)
			quotation.reload()
		return quotation

	def make_address(self, title: str, street: str, **values) -> str:
		address = {
			"doctype": "Address",
			"address_title": title,
			"address_type": "Billing",
			"address_line1": street,
			"city": "Sion",
			"pincode": "1950",
			"country": "Switzerland",
			"links": [{"link_doctype": "Customer", "link_name": self.customer}],
		}
		return frappe.get_doc(address | values).insert(ignore_permissions=True).name

	def open_fields(self, quotation) -> dict | None:
		"""As the visitor's page asks for them."""
		with (
			patch("commera.sdk.checkout.get_checkout_quotation", return_value=quotation),
			patch("commera.checkout.gateways.get_checkout_payment_methods", return_value=["Wallee"]),
			as_role("Guest"),
		):
			return actions.open_cart_fields("Wallee")

	def pay(self, quotation, draws_form: bool = True):
		with page_draws_forms(draws_form), as_role("Guest"):
			return frappe.get_doc(
				{
					"doctype": "Gateway Payment Request",
					"gateway": "Wallee",
					"amount": quotation.grand_total,
					"currency_code": quotation.currency,
					"company": quotation.company,
					"ref_doctype": "Quotation",
					"ref_docname": quotation.name,
					"customer_ref": quotation.party_name,
					"customer_email": self.contact_email,
					"customer_forenames": "Claire Anne",
					"customer_surname": "Morel",
					"customer_address": quotation.customer_address,
				}
			).insert(ignore_permissions=True)

	def told(self) -> dict:
		return self.driver.requests[-1].metadata


class TestTheFieldsAreThePayments(
	WalleeFieldsCase
):  # role-check: ok the cart is the scene; a visitor opens the payment
	def test_the_fields_open_before_any_payment(self):
		quotation = self.make_cart()

		form = self.open_fields(quotation)

		[(asked, kept)] = self.driver.opened
		self.assertEqual(
			(asked.amount, asked.currency), (round(quotation.grand_total * 100), quotation.currency)
		)
		self.assertIsNone(kept)
		self.assertEqual((form["transaction"], form["script_url"]), ("form-1", SCRIPT))
		self.assertEqual(self.driver.requests, [], "no payment yet")
		self.assertFalse(frappe.db.exists("Gateway Payment Request", {"ref_docname": quotation.name}))

	def test_the_payment_takes_up_the_transaction_of_the_fields(self):
		quotation = self.make_cart()
		self.open_fields(quotation)
		self.open_fields(quotation)  # the page is loaded again
		self.assertEqual([kept for _asked, kept in self.driver.opened], [None, "form-1"])

		self.pay(quotation)

		self.assertEqual(self.told()["transaction_id"], "form-1")

	def test_another_cart_never_gets_it(self):
		self.open_fields(self.make_cart())

		self.pay(self.make_cart())

		self.assertIsNone(self.told()["transaction_id"])

	def test_wallees_own_page_has_a_transaction_of_its_own(self):
		quotation = self.make_cart()
		self.open_fields(quotation)

		self.pay(quotation, draws_form=False)

		self.assertNotIn("transaction_id", self.told())

	def test_a_payment_left_open_is_the_one_to_finish(self):
		"""Wallee closes none: the fields of another would be typed for nothing."""
		quotation = self.make_cart()
		request = self.pay(quotation)

		form = self.open_fields(quotation)

		self.assertEqual(self.driver.opened, [])
		self.assertEqual(form["transaction"], f"stub-{request.order_ref}")
		self.assertEqual(
			get_payment_action(quotation.name, True)["embed"]["transaction"], form["transaction"]
		)

	def test_a_refused_card_leaves_new_fields(self):
		quotation = self.make_cart()
		self.pay(quotation)
		self.says.status = "failed"

		self.assertEqual(self.open_fields(quotation)["transaction"], "form-1")

	def test_the_title_of_a_method_is_the_buyers(self):
		quotation = self.make_cart()
		with patch.object(frappe.local, "lang", "fr"):
			self.assertEqual(self.open_fields(quotation)["methods"], [{"id": 7, "name": "Carte"}])

	def test_only_an_account_that_draws_in_the_page_has_fields(self):
		quotation = self.make_cart()
		with patch.object(actions, "get_available_payment_modes", return_value=["Wallee"]):
			self.assertEqual(actions.get_provider_fields(), {"Wallee": {"provider": "wallee"}})
			for mode in ("Redirect", "Lightbox"):
				self.set_mode(mode)
				self.assertEqual(actions.get_provider_fields(), {})
				self.assertIsNone(self.open_fields(quotation))
		self.assertEqual(self.driver.opened, [])

	def test_a_wallee_that_does_not_answer_leaves_its_own_page(self):
		with patch.object(self.driver, "open_form", side_effect=ConnectionError):
			self.assertIsNone(self.open_fields(self.make_cart()))

	def test_a_method_the_cart_is_not_offered_opens_nothing(self):
		quotation = self.make_cart()
		with (
			patch("commera.sdk.checkout.get_checkout_quotation", return_value=quotation),
			patch("commera.checkout.gateways.get_checkout_payment_methods", return_value=[]),
			as_role("Guest"),
		):
			self.assertIsNone(actions.open_cart_fields("Wallee"))
		self.assertEqual(self.driver.opened, [])

	def test_an_invoice_has_fields_of_its_own_for_who_may_read_it(self):
		quotation = self.make_cart()
		invoice = frappe._dict(
			name="ZZ-INVOICE",
			currency=quotation.currency,
			company=quotation.company,
			customer=self.customer,
			customer_address=None,
		)
		with patch.object(invoice_payments, "require_own_paper", side_effect=frappe.PermissionError):
			self.assertRaises(frappe.PermissionError, invoice_payments.open_fields, invoice.name, "Wallee")
		with (
			patch.object(invoice_payments, "require_own_paper"),
			patch.object(invoice_payments, "is_payable", return_value=True),
			patch.object(invoice_payments, "get_methods", return_value=["Wallee"]),
			patch.object(invoice_payments, "get_amount_due", return_value=12.5),
			patch.object(invoice_payments.frappe, "get_doc", return_value=invoice),
			patch.object(invoice_payments, "open_provider_fields", side_effect=dict) as opened,
			as_role("Guest"),
		):
			payment = invoice_payments.open_fields(invoice.name, "Wallee")
		opened.assert_called_once()
		self.assertEqual((payment["ref_docname"], payment["amount"]), (invoice.name, 12.5))


class TestTheTwoAppsTogether(WalleeFieldsCase):  # role-check: ok the cart is the scene; a visitor pays
	"""The shop and the driver of the payments app, on what Wallee answers."""

	def setUp(self):
		super().setUp()
		from payments.drivers.wallee.web_driver import WalleeWebDriver

		if not hasattr(WalleeWebDriver, "open_form"):
			self.skipTest("a payments app from before the fields")
		self.wallee = MagicMock()
		answer = SimpleNamespace(id=501, state="PENDING", version=1)
		self.wallee.post_payment_transactions.return_value = answer
		self.wallee.get_payment_transactions_id.return_value = answer
		self.wallee.post_payment_transactions_id_confirm.return_value = answer
		self.wallee.get_payment_transactions_id_payment_page_url.return_value = "https://wallee.example.test"
		provider = SimpleNamespace(
			provider_doc=SimpleNamespace(name=self.gateway.find_provider()), space_id=7
		)
		driver = WalleeWebDriver(provider, MagicMock())
		for target in ("payments.api.intent.resolve_driver", "payments.drivers.registry.resolve_driver"):
			self.enterContext(patch(target, return_value=driver))
		self.enterContext(patch.object(WalleeWebDriver, "_wallee_provider", SimpleNamespace(space_id=7)))
		self.enterContext(patch.object(WalleeWebDriver, "_services", return_value=(self.wallee, MagicMock())))

	def test_the_transaction_paid_is_the_one_the_fields_were_drawn_on(self):
		quotation = self.make_cart()
		billing = self.make_address("Claire Anne Morel", "Rue du Midi 10")
		quotation.db_set("customer_address", billing)

		drawn = self.open_fields(quotation)["transaction"]
		self.wallee.post_payment_transactions.assert_called_once()
		first = self.wallee.post_payment_transactions.call_args.args[1]
		self.assertFalse(first.auto_confirmation_enabled, "no order yet: these fields take no money")
		request = self.pay(quotation)

		self.wallee.post_payment_transactions.assert_called_once()
		number, _space, confirmed = self.wallee.post_payment_transactions_id_confirm.call_args.args
		self.assertEqual(str(number), drawn)
		self.assertEqual(confirmed.line_items[0].amount_including_tax, quotation.grand_total)
		self.assertEqual((confirmed.billing_address.city, confirmed.shipping_address.city), ("Sion", "Sion"))
		self.assertEqual(
			frappe.db.get_value("Payment Intent", request.order_ref, "provider_intent_id"), drawn
		)
		self.assertEqual(get_payment_action(quotation.name, True)["embed"]["transaction"], drawn)


class TestTheNameOfAMethodOfWallee(UnitTestCase):
	def test_the_merchants_own_words_else_ours(self):
		translated = patch.object(wallee_fields, "_", side_effect=lambda words: f"{words}, translated")
		with translated, patch.object(frappe.local, "lang", "fr"):
			for titles, shown in (
				({"en-US": "Card", "fr-FR": "Carte"}, "Carte"),
				({"en-US": "Credit / Debit Card"}, "Credit / Debit Card, translated"),
				(None, "Card (simulated), translated"),
			):
				with self.subTest(titles=titles):
					method = {"id": 7, "name": "Card (simulated)", "resolved_title": titles}
					self.assertEqual(wallee_fields.get_title(method), shown)


class TestAPaymentLeftOpenHoldsNoCart(
	WalleeFieldsCase
):  # role-check: ok the cart is the scene; a visitor opens the payment
	def take_up(self, request, gateway: str = "Wallee", amount: float | None = None):
		with as_role("Guest"):
			return neo_payments.take_up([request], gateway, request.amount if amount is None else amount)

	def test_the_buyer_who_pays_the_same_way_again_finds_it(self):
		request = self.pay(self.make_cart())

		self.assertEqual(self.take_up(request).name, request.name)
		self.assertEqual(request.status, "Pending")

	def test_another_amount_or_another_method_is_no_payment_to_finish(self):
		request = self.pay(self.make_cart())

		self.assertIsNone(self.take_up(request, amount=request.amount + 1))
		request.gateway = "Payrexx"
		self.assertIsNone(self.take_up(request, gateway="Wallee"))

	def test_one_that_failed_makes_room_for_another(self):
		request = self.pay(self.make_cart())
		self.says.status = "failed"

		self.assertIsNone(self.take_up(request))
		self.assertNotEqual(request.status, "Pending")

	def test_a_provider_that_closes_a_payment_is_left_to_it(self):
		"""Payrexx keeps one that is authorised and not settled: its page, given again, could take the money twice."""
		held = SimpleNamespace(gateway="Payrexx", amount=20, status="Pending", gateway_transaction_ref=None)

		self.assertIsNone(self.take_up(held, gateway="Payrexx"))

	def test_one_refused_while_it_is_read_was_not_paid(self):
		request = self.pay(self.make_cart())

		def refused_meanwhile():
			request.status = "Expired"
			return False

		with patch.object(type(request), "release_if_unpaid", side_effect=refused_meanwhile):
			self.assertIsNone(self.take_up(request))

	def test_the_checkout_gives_it_back_in_place_of_a_refusal(self):
		"""Through the checkout itself, whose cart it held until Wallee gave the payment up."""
		quotation = self.make_cart()
		address = self.make_address("Claire Anne Morel", "Rue du Midi 10")
		quotation.db_set({"customer_address": address, "shipping_address_name": address})
		request = self.pay(quotation)

		with (
			patch.object(checkout_payments, "get_checkout_payment_methods", return_value=["Wallee"]),
			patch.object(checkout_payments, "require_accepted_terms"),  # a real site asks for its own
			page_draws_forms(True),
			as_role("Guest"),
		):
			answer = checkout_payments.start_payment(quotation, [request], "Wallee", None, None, None)

		self.assertEqual(answer, {"order_url": request.order_url})

	def test_one_that_was_paid_meanwhile_is_never_paid_twice(self):
		request = self.pay(self.make_cart())
		self.says.status = "succeeded"

		with self.assertRaisesRegex(frappe.ValidationError, "already been paid"):
			self.take_up(request)

	def test_the_order_of_one_paid_meanwhile_is_kept_past_the_refusal(self):
		request = self.pay(self.make_cart())

		def paid_meanwhile():
			request.status = "Paid"
			return False

		with (
			patch.object(type(request), "release_if_unpaid", side_effect=paid_meanwhile),
			patch.object(frappe.db, "commit") as keep,
			self.assertRaisesRegex(frappe.ValidationError, "already been paid"),
		):
			self.take_up(request)
		keep.assert_called_once_with()


class TestWalleeIsToldWhatTheBuyerTyped(
	WalleeFieldsCase
):  # role-check: ok the cart is the scene; a visitor opens the payment
	def test_the_two_addresses(self):
		quotation = self.make_cart()
		billing = self.make_address("Claire Anne Morel", "Rue du Midi 10", phone="+41 27 322 00 00")
		delivery = self.make_address("Marc Rey", "Avenue de la Gare 2", pincode="1003", city="Lausanne")
		quotation.db_set({"customer_address": billing, "shipping_address_name": delivery})

		self.pay(quotation)

		told = self.told()["billing_address"]
		self.assertEqual((told["given_name"], told["family_name"]), ("Claire Anne", "Morel"))
		self.assertEqual((told["street"], told["postcode"], told["city"]), ("Rue du Midi 10", "1950", "Sion"))
		self.assertEqual((told["country"], told["phone_number"]), ("ch", "+41 27 322 00 00"))
		self.assertEqual(told["email_address"], self.contact_email)
		told = self.told()["shipping_address"]
		self.assertEqual((told["given_name"], told["family_name"]), ("Marc", "Rey"))
		self.assertEqual((told["postcode"], told["city"]), ("1003", "Lausanne"))
		self.assertEqual(told["email_address"], self.contact_email)
		self.assertEqual(self.told()["language"], frappe.local.lang[:2])

	def test_an_order_collected_in_store_is_not_asked_where_to_send_it(self):
		quotation = self.make_cart()
		billing = self.make_address("Claire Anne Morel", "Rue du Midi 10")
		quotation.db_set({"customer_address": billing, "custom_is_store_pickup": 1})

		self.pay(quotation)

		self.assertEqual(self.told()["shipping_address"], self.told()["billing_address"])
		self.assertEqual(self.told()["shipping_address"]["street"], "Rue du Midi 10")

	def test_a_company_is_named_beside_who_receives(self):
		quotation = self.make_cart()
		frappe.db.set_value("Customer", self.customer, "customer_type", "Company")
		company = frappe.db.get_value("Customer", self.customer, "customer_name")
		quotation.db_set("customer_address", self.make_address(f"{company}, Marc Rey", "Rue du Midi 10"))

		self.pay(quotation)

		told = self.told()["billing_address"]
		self.assertEqual(
			(told["organization_name"], told["given_name"], told["family_name"]), (company, "Marc", "Rey")
		)

	def ask_as_a_guest(self, quotation) -> dict:
		self.open_fields(quotation)
		return self.driver.opened[-1][0].metadata["billing_address"]

	def test_a_guest_is_told_by_the_name_they_typed_alone(self):
		"""The customer of an earlier guest with the same e-mail address is somebody else's name."""
		quotation = self.make_cart(custom_guest_cart_key="zz-guest")
		name = frappe.db.get_value("Customer", self.customer, "customer_name")
		told = self.ask_as_a_guest(quotation)
		self.assertEqual(f"{told['given_name']} {told['family_name']}", name)

		earlier = add_days(quotation.creation, -1)
		frappe.db.set_value("Customer", self.customer, "creation", earlier, update_modified=False)
		told = self.ask_as_a_guest(quotation)
		self.assertNotIn("family_name", told)

		frappe.db.set_value("Customer", self.customer, "customer_type", "Company", update_modified=False)
		self.assertNotIn("organization_name", self.ask_as_a_guest(quotation))

	def test_a_guest_who_collects_gives_the_name_of_who_comes(self):
		quotation = self.make_cart(
			custom_guest_cart_key="zz-guest", custom_is_store_pickup=1, commera_pickup_person="Marc Rey"
		)
		quotation.customer_address = self.make_address("Autre Personne", "Rue du Lac 1")

		told = self.ask_as_a_guest(quotation)

		self.assertEqual((told["given_name"], told["family_name"]), ("Marc", "Rey"))
		self.assertNotIn("street", told)
