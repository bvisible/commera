from unittest.mock import patch  # //// Neoffice

import frappe
from bs4 import BeautifulSoup  # //// Neoffice
from frappe.tests import IntegrationTestCase

from commera.abandoned_checkout.recovery import sign_unsubscribe_token
from commera.commera_b2b.offline import OFFLINE_METHODS  # //// Neoffice
from commera.shop_themes.tests import test_commera_standard_catalog
from commera.tests import test_cart_checkout
from commera.tests.test_localization import use_storefront_languages
from commera.tests.test_markets import UAE, make_market, use_markets


class IntegrationTestCommeraStandardCheckout(IntegrationTestCase):
	setUp = test_commera_standard_catalog.IntegrationTestCommeraStandardCatalog.setUp
	restore_locals = test_commera_standard_catalog.IntegrationTestCommeraStandardCatalog.restore_locals
	render = test_commera_standard_catalog.IntegrationTestCommeraStandardCatalog.render
	create_shopper = test_cart_checkout.TestCartCheckout.create_shopper

	def test_the_address_book_keeps_its_market_picker_and_default_checkbox(self):
		use_storefront_languages(self, "en", published=("en", "ar"))
		use_markets(self)
		make_market("Gulf", [UAE], "ar", ["en"], handle="gulf")
		frappe.set_user(self.create_shopper())
		self.addCleanup(frappe.set_user, "Administrator")

		status, html = self.render("pages/account/address.html", "/account/address")
		self.assertEqual(status, 200)
		self.assertIn('x-model="form.address_line1"', html)
		self.assertIn('@change="choose_country($event)"', html)
		self.assertIn('x-model="form.is_primary_address"', html)

	def test_the_checkout_offers_the_address_form_and_the_order_summary(self):
		frappe.set_user("Guest")
		self.addCleanup(frappe.set_user, "Administrator")

		status, html = self.render("pages/cart/checkout.html", "/en/cart/checkout")

		self.assertEqual(status, 200)
		self.assertIn("x-data='checkout(", html)
		self.assertIn('x-model="forms.shipping.address_line1"', html)
		self.assertIn('x-model="forms.billing.address_line1"', html)
		# //// Neoffice — the summary is given the refused code of a link, none here (referral_links.py).
		self.assertIn("x-data='order_summary(null)'", html)
		self.assertIn("summary?.tax_summary?.added", html)
		self.assertIn("noindex", html)

	# //// Neoffice — a course or a gift card is carried nowhere: the page asks where to bill, and offers no way to be delivered.
	def test_the_checkout_of_what_is_not_shipped_speaks_of_no_delivery(self):
		frappe.set_user("Guest")
		self.addCleanup(frappe.set_user, "Administrator")
		place = {
			"id": "Shop - ZZ",
			"title": "ZZ Shop",
			"lines": ["Rue du Lac 1"],
			"hours": None,
			"promise": None,
		}
		with patch("commera.sdk.checkout.list_pickup_locations", return_value=[place]):
			_status, html = self.render("pages/cart/checkout.html", "/en/cart/checkout")
		# The window of the cart, on every page, has a row of its own for the delivery (cart_delivery.html).
		page = BeautifulSoup(html, "html.parser").find(
			attrs={"x-data": lambda given: (given or "").startswith("checkout(")}
		)

		def is_shown_by(node, condition):
			return any(condition in (parent.get("x-show") or "").split(" && ") for parent in node.parents)

		words = (
			"Delivery",
			"Ship to",
			"Ship",
			"Pick up",
			"Billing address is the same",
			"Delivery option",
			"Shipping",
		)
		for word in words:
			found = page.find_all(string=lambda text, word=word: text.strip() == word)
			self.assertTrue(found, word)
			for node in found:
				self.assertTrue(is_shown_by(node, "!nothing_to_ship"), f"{word}: {node.parent}")
		headings = [node for node in page.find_all(string="Billing address") if node.find_parent("h2")]
		self.assertEqual([is_shown_by(node, "nothing_to_ship") for node in headings], [True])

	# //// Neoffice — PayPal is paid by its own button, only where the shop sells it.
	def test_the_checkout_draws_paypals_button_only_where_paypal_is_sold(self):
		frappe.set_user("Guest")
		self.addCleanup(frappe.set_user, "Administrator")
		button = {
			"provider": "paypal",
			"client_id": "public-id",
			"script_url": "https://p.test",
			"locale": None,
		}

		for buttons in ({"PayPal": button}, {}):
			with (
				self.subTest(buttons=list(buttons)),
				patch(
					"commera.commera_swiss_payments.actions.get_provider_buttons",
					return_value=buttons,
				),
			):
				_status, html = self.render("pages/cart/checkout.html", "/en/cart/checkout")
				self.assertEqual("<paypal-button" in html, bool(buttons))
				self.assertEqual("<paypal-basic-card-button" in html, bool(buttons))  # //// Neoffice
				self.assertEqual("public-id" in html, bool(buttons))

	def test_the_checkout_lists_plugin_fees_once_and_the_cart_still_lists_them(self):
		frappe.set_user("Guest")
		self.addCleanup(frappe.set_user, "Administrator")

		_status, checkout_html = self.render("pages/cart/checkout.html", "/en/cart/checkout")
		_status, cart_html = self.render("pages/cart/cart.html", "/en/cart")

		self.assertEqual(checkout_html.count("plugin_fees"), 1)
		self.assertIn("summary?.plugin_fees", checkout_html)
		self.assertIn("cart?.plugin_fees", cart_html)

	def test_a_guest_signs_in_back_to_the_confirmation_in_their_language(self):
		from urllib.parse import parse_qs, urlsplit

		from werkzeug.test import EnvironBuilder
		from werkzeug.wrappers import Request

		from commera.localization.routing import localize_request
		from commera.themes.commera_standard.pages.account.orders import confirmation

		use_storefront_languages(self, "en", published=("en", "ar"))
		frappe.set_user("Guest")
		self.addCleanup(frappe.set_user, "Administrator")
		query = "reference_id=cs_test_0001&payment_mode=COD"
		frappe.local.request = Request(
			EnvironBuilder(path="/ar/account/orders/confirmation", query_string=query).get_environ()
		)
		localize_request()

		context = confirmation.get_context(frappe._dict())

		return_to = parse_qs(urlsplit(context.login_url).query)["redirect-to"][0]
		self.assertEqual(return_to, f"/ar/account/orders/confirmation?{query}")

	def test_a_signed_in_shopper_back_from_the_checkout_handoff_goes_on_to_checkout(self):
		use_storefront_languages(self, "en", published=("en", "ar"))
		frappe.set_user(self.create_shopper())
		self.addCleanup(frappe.set_user, "Administrator")

		with self.assertRaises(frappe.Redirect):
			self.render("pages/cart/cart.html", "/ar/cart", checkout="1", discount="ZZSAVE")

		self.assertEqual(frappe.flags.redirect_location, "/ar/cart/checkout?discount=ZZSAVE")

	def test_a_guest_on_the_cart_page_stays_on_it(self):
		frappe.set_user("Guest")
		self.addCleanup(frappe.set_user, "Administrator")

		status, _html = self.render("pages/cart/cart.html", "/en/cart", checkout="1")

		self.assertEqual(status, 200)

	def test_the_confirmation_page_completes_the_payment_in_the_browser(self):
		status, html = self.render(
			"pages/account/orders/confirmation.html", "/en/account/orders/confirmation"
		)

		self.assertEqual(status, 200)
		self.assertIn("x-data='order_confirmation(", html)
		self.assertIn("noindex", html)

	# //// Neoffice — the shop's own methods are stored as codes: the buyer reads their names.
	def test_the_confirmation_page_names_every_method_of_the_shop(self):
		_status, html = self.render(
			"pages/account/orders/confirmation.html", "/en/account/orders/confirmation"
		)

		names = html.split('data-names="', 1)[1].split('"', 1)[0]
		for method in OFFLINE_METHODS:
			with self.subTest(method=method):
				self.assertIn(method, names)

	def test_an_unavailable_line_names_the_country_and_blocks_checkout(self):
		use_storefront_languages(self, "en", published=("en", "ar"))
		use_markets(self)
		make_market("Gulf", [UAE], "ar", ["en"], handle="gulf")
		frappe.set_user("Guest")
		self.addCleanup(frappe.set_user, "Administrator")

		# //// Neoffice — the cart leaves out a line whose price is asked for: it is not a product gone (`can_order`).
		for template, path, unavailable in (
			("pages/cart/cart.html", "/en-ae/cart", "!$store.cart.can_order(line)"),
			("pages/cart/checkout.html", "/en-ae/cart/checkout", "line.available === false"),
		):
			with self.subTest(path):
				status, html = self.render(template, path)

				self.assertEqual(status, 200)
				# //// Neoffice — the condition of each page, no longer one for both
				self.assertIn(f'x-show="{unavailable}"', html)
				self.assertIn("Not available in United Arab Emirates", html)
				self.assertIn("Remove the items not available in United Arab Emirates to check out.", html)
				self.assertIn(':disabled="$store.cart.busy || $store.cart.has_unavailable"', html)
				self.assertIn("removed_codes", html)

		self.assertIn('@click="$store.cart.remove(line)"', html)
		self.assertIn("delivery_unavailable || needs_payment_method || $store.cart.has_unavailable", html)
		self.assertIn("No payment required.", html)

	def test_the_checkout_asks_for_the_mpesa_phone_when_the_method_collects_one(self):
		frappe.set_user("Guest")
		self.addCleanup(frappe.set_user, "Administrator")

		_status, html = self.render("pages/cart/checkout.html", "/en/cart/checkout")

		self.assertIn('x-show="!needs_shipping_option && collects_phone"', html)
		self.assertIn("M-Pesa phone number", html)
		self.assertIn(
			'type="tel" inputmode="numeric" autocomplete="tel-national" dir="ltr" x-model="payment_phone"',
			html,
		)
		self.assertIn(
			"We send a payment prompt to this phone. Enter your M-Pesa PIN on that phone to pay.", html
		)
		self.assertIn('aria-describedby="payment-phone-hint payment-error"', html)
		self.assertIn("|| is_payment_phone_missing", html)

	def test_the_confirmation_names_the_phone_and_offers_a_new_prompt(self):
		_status, html = self.render(
			"pages/account/orders/confirmation.html", "/en/account/orders/confirmation"
		)

		self.assertIn("Check your phone", html)
		self.assertIn(
			'<bdi dir="ltr" class="tabular whitespace-nowrap text-ink-gray-9" x-text="payment.phone">', html
		)
		self.assertIn('x-html="money(payment.amount)"', html)
		self.assertIn("Wrong number? Wait for this prompt to end, then change the number.", html)
		self.assertIn("This page updates by itself.", html)
		self.assertIn('x-text="payment.message"', html)
		self.assertIn('x-text="payment.detail"', html)
		self.assertIn('@click="send_new_prompt()"', html)
		self.assertIn('@submit.prevent="send_new_prompt(new_phone)"', html)
		self.assertIn("Change number", html)
		self.assertRegex(html, r'href="[^"]*/cart/checkout"[^>]*>Choose another payment method</a>')
		self.assertIn('id="resend-error" x-show="resend.error" x-text="resend.error" role="alert"', html)
		self.assertIn('x-text="payment?.receipt"', html)
		self.assertIn("M-Pesa sends the receipt number to your phone by SMS.", html)
		self.assertNotIn("gateway === 'M-Pesa'", html)

	def test_abandoned_checkout_unsubscribe_and_recover_render_in_standard_theme(self):
		frappe.set_user("Guest")
		self.addCleanup(frappe.set_user, "Administrator")

		email = "standard-theme@example.com"
		token = sign_unsubscribe_token(email)
		status, unsub_html = self.render(
			"pages/abandoned_checkout_unsubscribe.html",
			"/en/abandoned-checkout-unsubscribe",
			email=email,
			token=token,
		)
		self.assertEqual(status, 200)
		# //// Neoffice — the page says everything the refusal stops: the emails after an order too
		self.assertIn("Unsubscribe from reminders and follow-ups", unsub_html)
		self.assertIn(f"stop writing to {email} about carts left behind and past orders", unsub_html)
		self.assertIn(email, unsub_html)
		self.assertIn("confirm_abandoned_checkout_unsubscribe", unsub_html)
		self.assertIn("button-primary", unsub_html)
		self.assertIn("noindex", unsub_html)
		# //// Neoffice — and so does the answer, which names what still comes
		_status, done_html = self.render(
			"pages/abandoned_checkout_unsubscribe.html",
			"/en/abandoned-checkout-unsubscribe",
			email=email,
			token=token,
			done="1",
		)
		self.assertIn(f"no longer write to {email} about carts left behind and past orders", done_html)
		# //// Neoffice — nobody is told so without the token of that address
		_status, bare_html = self.render(
			"pages/abandoned_checkout_unsubscribe.html",
			"/en/abandoned-checkout-unsubscribe",
			email=email,
			done="1",
		)
		self.assertIn("Unsubscribe link unavailable", bare_html)

		status, recover_html = self.render(
			"pages/cart/recover.html",
			"/en/cart/recover",
			token="sample-recovery-token",
			utm_source="commera",
		)
		self.assertEqual(status, 200)
		self.assertIn("Restoring your cart", recover_html)
		self.assertIn("restore_abandoned_checkout", recover_html)
		self.assertIn('name="utm_source" value="commera"', recover_html)
		self.assertIn("button-primary", recover_html)
		self.assertIn("noindex", recover_html)
