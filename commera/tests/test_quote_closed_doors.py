# //// Neoffice — added file (no upstream equivalent)
"""A quote is paid at the price it was made at, by whom it was made for, and once. Played by the visitor who holds the
link, the customer signed in, somebody else the merchant wrote to, and the merchant."""

from unittest.mock import patch

import frappe
from frappe.utils import cint, cstr, flt, nowdate
from frappe.www import printview

from commera.api.admin import b2b as admin_b2b
from commera.api.storefront import quotes as quotes_api
from commera.api.storefront import wholesale as b2b_api
from commera.b2b import neo_quotes, quote_destination, quote_requests, quotes
from commera.b2b.quotes import list_buyer_quotes
from commera.checkout.cod import COD_PAYMENT_MODE
from commera.commera_b2b.method_rules import GROUPS_FIELD
from commera.customers.party import _create_party_for_user
from commera.emails import notifications
from commera.patches import keep_the_country_a_quote_was_priced_for
from commera.platform.compat import _make_sales_order
from commera.shipping.audience import are_delivered_alike
from commera.tests import (
	ignore_erp_rule_options,
	test_b2b_quotes,
	test_cart_tax_rules,
	test_market_taxes,
)
from commera.tests.test_admin_orders import make_shipping_rule
from commera.tests.test_quote_money import ABROAD, QuoteMoneyCase
from commera.tests.test_quote_requests import ADDRESS

HOME = ADDRESS["country"]


class TestWhereItIsDelivered(QuoteMoneyCase):  # role-check: ok self.browser() is the buyer
	def test_an_address_changed_since_does_not_take_its_vat_home(self):
		self.account = test_market_taxes.make_tax_account(self.company)
		home = test_market_taxes.MarketTaxTestCase.make_template(self, 15)
		abroad = test_market_taxes.MarketTaxTestCase.make_template(self, 0)
		make_tax_rule = test_cart_tax_rules.TestCartTaxRules.make_tax_rule
		make_tax_rule(self, home)
		make_tax_rule(self, abroad, shipping_country=ABROAD)
		_customer, address = self.ordered_before(ABROAD)
		quotation = self.ask()
		key = self.send(quotation)
		self.assertEqual(flt(quotation.total_taxes_and_charges), 0)
		frappe.db.set_value("Address", address, "country", HOME)  # as its buyer may, in their account

		with self.assertRaisesRegex(frappe.ValidationError, "revised quote"):
			self.type_address(quotation, key)

	def tax_exports_at_nothing(self) -> str:
		"""As our Swiss books do it: a foreign address has a tax category, and each item its 0% for that category."""
		self.account = test_market_taxes.make_tax_account(self.company)
		abroad = test_cart_tax_rules.make_tax_category()
		test_cart_tax_rules.TestCartTaxRules.make_tax_rule(
			self, test_market_taxes.MarketTaxTestCase.make_template(self, 15)
		)
		at_home, exported = (
			test_cart_tax_rules.TestCartTaxRules.make_item_tax_template(self, rate) for rate in (15, 0)
		)
		item = frappe.get_doc("Item", self.item)
		item.set(
			"taxes",
			[{"item_tax_template": at_home}, {"item_tax_template": exported, "tax_category": abroad}],
		)
		item.save()
		return abroad

	def test_an_export_asked_for_at_home_is_revised_with_the_vat_of_home(self):
		abroad = self.tax_exports_at_nothing()
		_customer, address = self.ordered_before(ABROAD)
		frappe.db.set_value("Address", address, "tax_category", abroad)
		quotation = self.ask()
		key = self.send(quotation)
		self.assertEqual((quotation.tax_category, flt(quotation.total_taxes_and_charges)), (abroad, 0))

		self.assertTrue(self.type_address(quotation, key)["checkout"]["asked_address"])
		revised = self.revise(quotation)

		self.assertFalse(revised.tax_category)
		self.assertEqual(flt(revised.total_taxes_and_charges, 2), flt(revised.net_total * 0.15, 2))
		self.send(revised)
		order = quotes.map_quote_to_sales_order(revised, "")
		self.assertEqual(flt(order.grand_total, 2), flt(revised.grand_total, 2))

	def test_a_quote_priced_for_an_address_abroad_does_not_come_home_as_it_is(self):
		"""No rule of the shop tells the two apart: the merchant may have chosen its VAT by hand."""
		_customer, address = self.ordered_before(ABROAD)
		quotation = self.ask()
		key = self.send(quotation)
		self.assertEqual(quotation.shipping_address_name, address)
		with patch("commera.b2b.neo_quotes.are_delivered_alike", return_value=True):
			answer = self.type_address(quotation, key)
		self.assertIn(HOME, ", ".join(answer["checkout"]["asked_address"] or []))
		self.assertEqual(quotation.shipping_address_name, address)

	def test_an_address_the_merchant_wrote_on_the_request_is_one_they_priced(self):
		"""Made after the request, and copied to the customer once they accept: its date says nothing."""
		quotation = self.ask()
		lead = {"link_doctype": "Lead", "link_name": quotation.party_name}
		values = {key: value for key, value in ADDRESS.items() if key not in ("first_name", "last_name")}
		address = frappe.get_doc(
			{"doctype": "Address", "address_title": "Lou", "address_type": "Shipping", "links": [lead]}
			| values
			| {"country": ABROAD, "address_line1": "1 Lead Road"}
		).insert()
		quotation.update({"customer_address": address.name, "shipping_address_name": address.name})
		quotation.save()
		key = self.send(quotation)
		with patch("commera.b2b.neo_quotes.are_delivered_alike", return_value=True):
			answer = self.type_address(quotation, key)
		self.assertIn(HOME, ", ".join(answer["checkout"]["asked_address"] or []))
		self.assertIn("1 Lead Road", quotation.shipping_address)

	def test_a_quote_sent_before_says_what_it_was_priced_for(self):
		_customer, _address = self.ordered_before(ABROAD)
		quotation, other = self.ask(), self.ask(contact={"email": "zz-other@example.com"})
		self.send(other)
		self.send(quotation)
		for quote in (quotation, other):
			quote.db_set(quote_destination.PRICED_FIELD, None)
		quotation.db_set("commera_b2b_quote_status", "Requested")  # submitted at the desk
		keep_the_country_a_quote_was_priced_for.execute()
		self.assertEqual(
			[quote.db_get(quote_destination.PRICED_FIELD) for quote in (quotation, other)], [ABROAD, None]
		)

	def test_an_invoice_abroad_does_not_give_its_vat_to_a_delivery_at_home(self):
		buyer = self.create_shopper()
		customer = _create_party_for_user(buyer).name
		office = self.make_address(customer, "Office", "2 Office Road", billing=True)
		frappe.db.set_value("Address", office, "country", ABROAD)
		quotation = self.ask(buyer)
		quotation.update(
			{"customer_address": office, "shipping_address_name": None, "shipping_address": None}
		)
		quotation.save()
		self.send(quotation)
		self.assertFalse(quotation.shipping_address_name)
		home = self.make_address(customer, "Home", "1 Home Road")
		with patch("commera.b2b.neo_quotes.are_delivered_alike", return_value=True):
			checkout = self.choose(quotation, buyer, home)
		self.assertIn(HOME, ", ".join(checkout["asked_address"] or []))
		self.assertFalse(quotation.shipping_address_name)

	def test_an_address_typed_since_the_quote_is_corrected_back_across_a_border(self):
		"""The merchant priced none of the two: what holds for one holds for the other."""
		quotation = self.ask()
		key = self.send(quotation)
		with patch("commera.b2b.neo_quotes.are_delivered_alike", return_value=True):
			for country in (ABROAD, HOME):
				self.assertIsNone(
					self.type_address(quotation, key, country=country)["checkout"]["asked_address"]
				)
		self.assertIn(ADDRESS["address_line1"], quotation.shipping_address)

	def test_a_quote_of_home_asked_for_abroad_loses_its_vat(self):
		"""Where both are delivered to on the same terms, the VAT alone tells them apart."""
		abroad = self.tax_exports_at_nothing()
		buyer = self.create_shopper()
		quotation = self.ask(buyer)
		self.send(quotation)
		self.assertGreater(flt(quotation.total_taxes_and_charges), 0)
		address = self.make_address(quotation.party_name, "Depot", "2 Depot Road")
		frappe.db.set_value("Address", address, {"country": ABROAD, "tax_category": abroad})

		with patch("commera.b2b.neo_quotes.are_delivered_alike", return_value=True), self.browser(buyer):
			answer = quotes_api.set_quote_address(quotation.name, saved_address=address)

		self.assertTrue(answer["checkout"]["asked_address"])
		revised = self.revise(quotation)
		self.assertEqual((revised.tax_category, flt(revised.total_taxes_and_charges)), (abroad, 0))

	def make_rule(self, *countries, offered=False) -> str:
		rule = make_shipping_rule(9)
		for country in countries:
			rule.append("countries", {"country": country})
		rule.save()
		if offered:
			self.offer(custom_shipping_rule=rule.name)
		return rule.name

	def offer(self, **values):
		found = frappe.db.exists("Shipping Service", values)
		option = {"title": frappe.generate_hash(length=8), "enabled": 1, "backup_charge": 9}
		return found or frappe.get_doc({"doctype": "Shipping Service"} | option | values).insert().name

	def at_home(self):
		"""The shop is at home, delivers there by one rule and abroad by another."""
		ignore_erp_rule_options(self)
		self.enterContext(patch("commera.b2b.neo_quotes.get_store_country", return_value=HOME))
		self.set_settings(shipping_rule=self.make_rule(HOME))
		self.make_rule(ABROAD, offered=True)

	def assert_asked(self, quotation, answer, *, kept=""):
		self.assertIn(ABROAD, ", ".join(answer["checkout"]["asked_address"]))
		self.assertEqual(cstr(quotation.shipping_address_name), kept)

	def test_a_delivery_priced_for_home_does_not_go_abroad_for_the_same_fee(self):
		self.at_home()
		quotation = self.ask()
		key = self.send(quotation, shipping_charge=9)
		self.assert_asked(quotation, self.type_address(quotation, key, country=ABROAD))
		with self.browser(), self.assertRaisesRegex(frappe.ValidationError, "address"):
			b2b_api.start_quote_payment(quotation.name, COD_PAYMENT_MODE, key=key)

		answer = self.type_address(quotation, key)
		self.assertIsNone(answer["checkout"]["asked_address"])
		home = quotation.shipping_address_name
		self.assertTrue(home)
		self.assert_asked(quotation, self.type_address(quotation, key, country=ABROAD), kept=home)
		self.assertIn(ADDRESS["address_line1"], quotation.shipping_address)

	def test_the_revised_quote_is_made_for_the_address_the_visitor_gave(self):
		self.at_home()
		quotation = self.ask()
		key = self.send(quotation, shipping_charge=9)
		self.assertEqual(self.read_as_merchant(quotation)["delivery_country"], HOME)
		with patch.object(quote_requests, "notify_owners") as told:
			self.type_address(quotation, key, country=ABROAD)
			self.type_address(quotation, key, country=ABROAD, city="Giza")
		told.assert_called_once()
		self.assertIn(ABROAD, told.call_args.args[1])
		detail = self.read_as_merchant(quotation)
		self.assertIn("Giza", ", ".join(detail["asked_address"]))
		self.assertTrue(detail["can_revise"])

		revised = self.revise(quotation)
		self.assertIn("Giza", revised.shipping_address)
		self.assertEqual(revised.customer_address, revised.shipping_address_name)
		self.assertIsNone(self.read_as_merchant(revised)["asked_address"])
		key = self.send(revised, shipping_charge=25)
		checkout = self.accept(revised, key)["checkout"]
		self.assertFalse(checkout["needs_address"] or checkout["asked_address"])
		quotes.validate_quote_destination(revised)
		order = quotes.map_quote_to_sales_order(revised, "")

		self.assertIn("Giza", order.shipping_address)
		self.assertIn(25, [flt(row.tax_amount) for row in order.taxes])

	def read_as_merchant(self, quotation) -> dict:
		self.merchant()
		detail = admin_b2b.get_quote(quotation.name)
		frappe.set_user("Administrator")
		return detail

	def revise(self, quotation):
		self.merchant()
		revised = admin_b2b.revise_quote(quotation.name)["name"]
		frappe.set_user("Administrator")
		return frappe.get_doc("Quotation", revised)

	def test_one_of_their_saved_addresses_is_asked_for_the_same_way(self):
		self.at_home()
		buyer = self.create_shopper()
		quotation = self.ask(buyer)
		self.send(quotation, shipping_charge=9)
		address = self.make_address(quotation.party_name, "Depot", "2 Depot Road")
		frappe.db.set_value("Address", address, "country", ABROAD)
		somebody = self.make_address(_create_party_for_user(self.create_shopper()).name, "Lou", "1 Lou Road")
		with self.browser(buyer), self.assertRaisesRegex(frappe.ValidationError, "revised quote"):
			b2b_api.start_quote_payment(
				quotation.name, COD_PAYMENT_MODE, billing_address=address, shipping_address=address
			)
		with self.browser(buyer), self.assertRaises(frappe.PermissionError):
			quotes_api.set_quote_address(quotation.name, saved_address=somebody)

		with self.browser(buyer):
			answer = quotes_api.set_quote_address(quotation.name, saved_address=address)
		quotation.reload()

		self.assert_asked(quotation, answer)
		self.assertEqual(self.revise(quotation).shipping_address_name, address)

	def quoted_at_home(self) -> tuple:
		"""A customer's quote, made for the address of their book: (quotation, buyer, that address, another one)."""
		self.at_home()
		buyer = self.create_shopper()
		customer = _create_party_for_user(buyer).name
		home = self.make_address(customer, "Home", "1 Home Road", billing=True, shipping=True)
		quotation = self.ask(buyer)
		self.send(quotation, shipping_charge=9)
		self.assertEqual((quotation.shipping_address_name, quotation.customer_address), (home, home))
		return quotation, buyer, home, self.make_address(customer, "Office", "2 Office Road")

	def choose(self, quotation, buyer, address) -> dict:
		with self.browser(buyer):
			answer = quotes_api.set_quote_address(quotation.name, saved_address=address)
		quotation.reload()
		return answer["checkout"]

	def test_a_customer_changes_where_their_quote_is_delivered(self):
		quotation, buyer, home, office = self.quoted_at_home()
		total = quotation.grand_total
		offered = self.read(quotation, user=buyer)["checkout"]
		self.assertEqual({row["name"] for row in offered["saved_addresses"]}, {home, office})
		self.assertFalse(offered["needs_address"])
		frappe.db.set_value("Address", office, "address_line1", "2 Office Road <i>x</i>")

		checkout = self.choose(quotation, buyer, office)

		self.assertFalse(checkout["asked_address"] or checkout["needs_address"])
		order = self.pay_on_delivery(quotation, user=buyer)
		self.assertEqual((order.shipping_address_name, order.customer_address), (office, home))
		self.assertIn("2 Office Road", order.shipping_address)
		self.assertEqual(order.grand_total, total)
		told = frappe.get_all(
			"Comment", {"reference_name": quotation.name, "comment_type": "Info"}, pluck="content"
		)
		self.assertTrue(
			any("2 Office Road" in text for text in told), "the shop reads the change on the quote"
		)
		self.assertFalse(any("<i" in text for text in told), "typed by a buyer, read by the shop at the desk")

	def assert_kept_and_asked(self, quotation, buyer, address, home):
		answer = self.choose(quotation, buyer, address)
		self.assertTrue(answer["asked_address"])
		self.assertEqual(quotation.shipping_address_name, home)

	def test_beyond_a_border_the_shop_quotes_again_whatever_its_delivery_costs(self):
		"""The VAT the merchant chose at the desk, or that follows the address of the invoice, is the one of a country."""
		quotation, buyer, home, office = self.quoted_at_home()
		self.set_settings(shipping_rule=self.make_rule(HOME, ABROAD))
		self.enterContext(patch("commera.shipping.audience.get_enabled_services", return_value=[]))
		self.assertTrue(are_delivered_alike(quotation, HOME, ABROAD))
		frappe.db.set_value("Address", office, "country", ABROAD)
		self.assert_kept_and_asked(quotation, buyer, office, home)

	def test_a_delivery_priced_by_hand_or_live_is_quoted_again_in_the_same_country(self):
		quotation, buyer, home, office = self.quoted_at_home()
		with patch("commera.shipping.audience.get_open_rate_profiles", return_value=["Live"]):
			self.assert_kept_and_asked(quotation, buyer, office, home)
		self.assertIsNone(self.choose(quotation, buyer, home)["asked_address"])
		with patch("commera.shipping.audience.get_enabled_services", return_value=[]):
			self.set_settings(shipping_rule=None)
			self.assert_kept_and_asked(quotation, buyer, office, home)

	def test_an_address_corrected_in_their_account_is_asked_for(self):
		quotation, buyer, home, office = self.quoted_at_home()
		frappe.db.set_value("Address", home, "address_line1", "1 Moved Road")
		for address in (home, office):
			self.assert_kept_and_asked(quotation, buyer, address, home)
		self.assertNotIn("1 Moved Road", quotation.shipping_address)

	def test_a_change_to_where_the_shop_does_not_deliver_is_refused(self):
		quotation, buyer, home, office = self.quoted_at_home()
		frappe.db.set_value("Address", office, "country", ABROAD)
		for module in ("quotes", "neo_quotes"):
			self.enterContext(patch(f"commera.b2b.{module}.has_rule_options", return_value=False))
		with self.assertRaisesRegex(frappe.ValidationError, "do not deliver"):
			self.choose(quotation, buyer, office)
		frappe.db.set_value("Address", office, {"country": HOME, "city": ""})
		with self.assertRaisesRegex(frappe.ValidationError, "complete address"):
			self.choose(quotation, buyer, office)

	def test_a_change_the_quote_does_not_hold_for_keeps_it_where_it_was(self):
		quotation, buyer, home, office = self.quoted_at_home()
		text = quotation.shipping_address
		frappe.db.set_value("Address", office, "country", ABROAD)

		self.assertIn(ABROAD, ", ".join(self.choose(quotation, buyer, office)["asked_address"]))
		self.assertEqual((quotation.shipping_address_name, quotation.shipping_address), (home, text))
		self.assertIsNone(self.choose(quotation, buyer, home)["asked_address"], "back to its own")
		self.assertEqual(quotation.shipping_address_name, home)

	def test_nobody_elses_address_is_chosen(self):
		quotation, buyer, home, _office = self.quoted_at_home()
		somebody = self.make_address(_create_party_for_user(self.create_shopper()).name, "Lou", "1 Lou Road")
		with self.assertRaises(frappe.PermissionError):
			self.choose(quotation, buyer, somebody)
		self.assertEqual(frappe.db.get_value("Quotation", quotation.name, "shipping_address_name"), home)

	def test_the_last_address_they_chose_is_the_one_that_counts(self):
		self.at_home()
		buyer = self.create_shopper()
		quotation = self.ask(buyer)
		self.send(quotation, shipping_charge=9)
		abroad = self.make_address(quotation.party_name, "Depot", "2 Depot Road")
		frappe.db.set_value("Address", abroad, "country", ABROAD)
		home = self.make_address(quotation.party_name, "Dock", "2 Dock Road")
		with self.browser(buyer):
			quotes_api.set_quote_address(quotation.name, saved_address=abroad)
			b2b_api.start_quote_payment(
				quotation.name, COD_PAYMENT_MODE, billing_address=home, shipping_address=home
			)

		self.assertIsNone(self.read(quotation, user=buyer)["checkout"]["asked_address"])
		self.assertEqual(self.revise(quotation).shipping_address_name, home)

	def test_the_address_asked_for_wins_over_the_one_of_the_quote_and_of_their_book(self):
		self.at_home()
		quotation = self.ask()
		key = self.send(quotation, shipping_charge=9)
		self.type_address(quotation, key)
		home = quotation.shipping_address_name
		frappe.db.set_value("Address", home, {"is_primary_address": 1, "is_shipping_address": 1})
		self.type_address(quotation, key, country=ABROAD)

		self.assertIn(ABROAD, self.revise(quotation).shipping_address)

	def test_it_follows_them_into_their_account(self):
		self.at_home()
		account = self.make_account()
		customer = _create_party_for_user(account).name
		self.ordered_before()
		quotation = self.ask()
		self.assertNotEqual(quotation.party_name, customer)
		key = self.send(quotation, shipping_charge=9)
		self.type_address(quotation, key, country=ABROAD, city="Giza")

		self.accept(quotation, user=account)

		self.assertEqual(quotation.party_name, customer)
		revised = self.revise(quotation)
		self.assertIn("Giza", revised.shipping_address)
		self.assertTrue(
			frappe.get_doc("Address", revised.shipping_address_name).has_link("Customer", customer)
		)

	def test_correcting_one_quote_does_not_lose_the_address_of_the_other(self):
		self.at_home()
		first, second = self.ask(), self.ask()
		keys = [self.send(quotation, shipping_charge=9) for quotation in (first, second)]
		self.type_address(first, keys[0], country=ABROAD)
		self.type_address(second, keys[1], country=ABROAD)

		self.type_address(first, keys[0], country=ABROAD, city="Giza")

		self.assertTrue(self.read(second, keys[1])["checkout"]["asked_address"])

	def test_a_saved_address_is_not_named_through_the_link(self):
		buyer = self.create_shopper()
		quotation = self.ask(buyer)
		key = self.send(quotation)
		address = self.make_address(quotation.party_name, "Depot", "2 Depot Road")
		with self.browser(), self.assertRaises(frappe.PermissionError):
			quotes_api.set_quote_address(quotation.name, saved_address=address, key=key)

	def test_a_delivery_priced_for_abroad_does_not_come_home_either(self):
		self.at_home()
		self.ordered_before(ABROAD)
		quotation = self.ask()
		key = self.send(quotation, shipping_charge=9)
		abroad = quotation.shipping_address_name
		answer = self.type_address(quotation, key)
		self.assertIn(HOME, ", ".join(answer["checkout"]["asked_address"]))
		self.assertEqual(quotation.shipping_address_name, abroad)

	def test_it_goes_wherever_the_shop_delivers_on_the_same_terms(self):
		ignore_erp_rule_options(self)
		self.enterContext(patch("commera.b2b.neo_quotes.get_store_country", return_value=HOME))
		self.set_settings(shipping_rule=self.make_rule(HOME, ABROAD))
		quotation = self.ask()
		key = self.send(quotation, shipping_charge=9)
		self.assertIsNone(self.type_address(quotation, key, country=ABROAD)["checkout"]["asked_address"])
		self.assertTrue(quotation.shipping_address_name)

	def test_two_countries_no_rule_serves_are_not_the_same_place(self):
		self.at_home()
		quotation = self.ask()
		self.assertTrue(are_delivered_alike(quotation, HOME, HOME))
		self.assertFalse(are_delivered_alike(quotation, "France", "Australia"))
		self.offer(provider=None, custom_shipping_rule=None)
		self.assertTrue(are_delivered_alike(quotation, "France", "Australia"))

	def test_a_carrier_asked_live_has_a_price_for_each_country(self):
		self.enterContext(patch("commera.b2b.neo_quotes.get_store_country", return_value=HOME))
		self.set_settings(shipping_rule=self.make_rule(HOME, ABROAD))
		quotation = self.ask()
		key = self.send(quotation, shipping_charge=9)
		with patch("commera.shipping.audience.get_open_rate_profiles", return_value=["Live"]):
			self.assert_asked(quotation, self.type_address(quotation, key, country=ABROAD))
		# The same carrier behind an option of the shop.
		option = {"title": "Live", "provider": "Live"}
		with patch("commera.shipping.audience.get_enabled_services", return_value=[option]):
			for offline in (True, False):
				with patch("commera.shipping.audience.is_offline_provider", return_value=offline):
					self.assertIs(are_delivered_alike(quotation, HOME, ABROAD), offline)

	def test_an_option_kept_to_others_makes_no_difference_to_this_buyer(self):
		ignore_erp_rule_options(self)
		self.enterContext(patch("commera.b2b.neo_quotes.get_store_country", return_value=HOME))
		self.set_settings(shipping_rule=self.make_rule(HOME, ABROAD))
		group = frappe.get_doc({"doctype": "Customer Group", "customer_group_name": "ZZ Resellers"}).insert()
		option = frappe.get_doc("Shipping Service", self.offer(custom_shipping_rule=self.make_rule(HOME)))
		option.append(GROUPS_FIELD, {"customer_group": group.name})
		option.save()
		quotation = self.ask()
		key = self.send(quotation, shipping_charge=9)
		self.assertIsNone(self.type_address(quotation, key, country=ABROAD)["checkout"]["asked_address"])


class TestWhoseQuoteItIs(QuoteMoneyCase):
	def test_an_established_customers_quote_stays_theirs_whoever_the_merchant_writes_to(self):
		owner = self.create_shopper()
		customer = _create_party_for_user(owner).name
		address = self.make_address(customer, "Dock", "2 Dock Road", billing=True, shipping=True)
		quotation = self.ask(owner)
		self.assertEqual(quotation.shipping_address_name, address)
		somebody = self.make_account()
		theirs = _create_party_for_user(somebody).name
		quotation.db_set("contact_email", self.email)
		self.send(quotation)

		checkout = self.read(quotation, user=somebody)["checkout"]
		self.assertFalse(checkout["saved_addresses"])
		order = self.pay_on_delivery(quotation, user=somebody)

		self.assertEqual(order.customer, customer)
		self.assertFalse(frappe.get_doc("Address", address).has_link("Customer", theirs))

	def test_the_address_of_a_record_without_an_account_is_copied_never_shared(self):
		account = self.make_account()
		customer = _create_party_for_user(account).name
		_earlier, address = self.ordered_before()
		quotation = self.ask()
		self.send(quotation)

		self.accept(quotation, user=account)

		self.assertEqual(quotation.party_name, customer)
		self.assertNotEqual(quotation.shipping_address_name, address)
		self.assertFalse(frappe.get_doc("Address", address).has_link("Customer", customer))
		copy = frappe.get_doc("Address", quotation.shipping_address_name)
		self.assertEqual([link.link_name for link in copy.links], [customer])
		self.assertEqual(copy.address_line1, "1 Earlier Road")

	def test_a_reseller_without_a_price_list_of_their_own_gets_a_wholesale_quote(self):
		self.set_settings(b2b_enabled=1, b2b_default_price_list=self.sale_price_list)
		self.tell(b2b_api, "announce_customer_request", lambda *args, **kwargs: None)
		buyer, customer = test_b2b_quotes.TestB2BQuotes.make_approved_buyer(self)
		frappe.set_user("Administrator")
		self.set_settings(b2b_default_price_list=None)
		frappe.db.set_value("Customer", customer, "commera_b2b_price_list", None)

		quotation = self.ask(buyer, po_no="PO-9")

		self.assertEqual((cint(quotation.commera_is_wholesale), quotation.commera_b2b_po_no), (1, "PO-9"))
		self.assertIsNone(self.send(quotation), "a wholesale quote has no link that opens it")


class TestWhatWasNeverSent(QuoteMoneyCase):
	def price_it(self, quotation):
		self.merchant()
		line = {"name": quotation.items[0].name, "qty": 12, "rate": 13}
		admin_b2b.save_quote_pricing(
			quotation.name, items=[line], shipping_charge=17, merchant_note="Ask the boss"
		)
		frappe.set_user("Administrator")

	def assert_tells_nothing(self, detail):
		self.assertEqual(
			(detail["grand_total"], detail["shipping_charge"], detail["merchant_note"]), (0, 0, "")
		)
		self.assertEqual([(row["rate"], row["amount"]) for row in detail["items"]], [(0, 0)])

	def test_withdrawing_a_request_does_not_open_the_price_in_the_making(self):
		account = self.create_shopper()
		quotation = self.ask(account)
		self.price_it(quotation)
		self.assert_tells_nothing(self.read(quotation, user=account))

		with self.browser(account):
			answer = b2b_api.decline_quote(quotation.name)
			(row,) = list_buyer_quotes()["quotes"]

		self.assertEqual(answer["status"], "Declined")
		self.assert_tells_nothing(answer)
		self.assert_tells_nothing(self.read(quotation, user=account))
		self.assertEqual((row["status"], row["grand_total"]), ("Declined", 0))

	def test_the_pages_of_the_erp_do_not_open_it_either(self):
		account = self.create_shopper()
		quotation = self.ask(account)
		self.price_it(quotation)

		with self.browser(account):
			self.assertFalse(self.opens_on_the_portal(quotation))
			with self.assertRaises(frappe.PermissionError):
				printview.validate_print_permission(frappe.get_doc("Quotation", quotation.name))
		self.send(quotation)
		with self.browser(account):
			self.assertTrue(self.opens_on_the_portal(quotation))

	def test_a_draft_the_merchant_discards_was_never_sent(self):
		"""Frappe 16 closes a draft without sending it: `docstatus` 2, as a quote that was sent then cancelled."""
		account = self.create_shopper()
		quotation = self.ask(account)
		self.price_it(quotation)
		quotation.reload()
		quotation.db_set("docstatus", 2)
		quotation.run_method("on_discard")

		self.assert_tells_nothing(self.read(quotation, user=account))
		with self.browser(account):
			self.assertFalse(self.opens_on_the_portal(quotation))
			(row,) = list_buyer_quotes()["quotes"]
		self.assertEqual(row["grand_total"], 0)

	def opens_on_the_portal(self, quotation) -> bool:
		return frappe.has_website_permission(frappe.get_doc("Quotation", quotation.name))

	def test_a_quotation_made_at_the_desk_opens_there_as_before(self):
		account = self.create_shopper()
		quotation = self.ask(account)
		quotation.db_set("commera_is_b2b_quote", 0)
		with self.browser(account):
			self.assertTrue(self.opens_on_the_portal(quotation))

	def test_the_copy_sent_to_an_address_nobody_proved_carries_no_word_of_a_visitor(self):
		words = "Claim your prize at evil.example"
		self.ask(note=words)
		self.ask(self.create_shopper(), note=words)

		by_visitor, signed_in = (
			notifications.render_customer_email(mail.email, mail.args | {"language": "en"})["html"]
			for mail in self.mails
			if mail.email == "quote_requested"
		)

		self.assertNotIn("evil.example", by_visitor)
		self.assertIn("evil.example", signed_in)


class TestWhatStopsAPayment(QuoteMoneyCase):  # role-check: ok self.browser() is the buyer
	def make_payable(self, **values):
		quotation = self.ask(**values)
		key = self.send(quotation)
		self.type_address(quotation, key)
		return quotation, key

	def test_an_order_number_already_used_is_said_before_the_payment(self):
		first, key = self.make_payable()
		self.pay_on_delivery(first, key, po_no="REF-7")
		second, key = self.make_payable()

		with self.browser(), self.assertRaisesRegex(frappe.ValidationError, "REF-7"):
			b2b_api.start_quote_payment(second.name, COD_PAYMENT_MODE, key=key, po_no="REF-7")

		self.assertEqual(self.pay_on_delivery(second, key, po_no="REF-8").po_no, "REF-8")

	def test_a_number_being_paid_on_another_quote_is_not_paid_a_second_time(self):
		"""Both paid, ERPNext makes one order: the second buyer's money has none."""
		first, _key = self.make_payable()
		first.db_set("commera_b2b_po_no", "REF-7")
		second, key = self.make_payable()
		self.assertEqual(first.party_name, second.party_name)
		frappe.db.sql(
			"""insert into `tabGateway Payment Request` (name, ref_doctype, ref_docname, status)
			values (%s, 'Quotation', %s, 'Paid')""",
			(frappe.generate_hash(length=10), first.name),
		)

		with self.browser(), self.assertRaisesRegex(frappe.ValidationError, "REF-7"):
			b2b_api.start_quote_payment(second.name, COD_PAYMENT_MODE, key=key, po_no="REF-7")

		self.assertEqual(self.pay_on_delivery(second, key, po_no="REF-8").po_no, "REF-8")

	def test_a_price_erpnext_would_refuse_is_said_before_the_payment_without_the_cost(self):
		quotation, key = self.make_payable()
		frappe.db.set_single_value("Selling Settings", "validate_selling_price", 1)
		self.addCleanup(frappe.clear_document_cache, "Item", self.item)
		frappe.db.set_value("Item", self.item, "last_purchase_rate", 98765)
		frappe.clear_document_cache("Item", self.item)

		with self.browser(), self.assertRaisesRegex(frappe.ValidationError, "revised quote") as refused:
			b2b_api.start_quote_payment(quotation.name, COD_PAYMENT_MODE, key=key)
		said = f"{refused.exception} {frappe.as_json(frappe.get_message_log())}"
		self.assertNotRegex(said, "98.?765")

		frappe.db.set_single_value("Selling Settings", "validate_selling_price", 0)
		self.assertTrue(self.pay_on_delivery(quotation, key))

	def test_a_shop_that_takes_a_number_twice_takes_it_here(self):
		frappe.db.set_single_value("Selling Settings", "allow_against_multiple_purchase_orders", 1)
		for _turn in range(2):
			quotation, key = self.make_payable()
			self.assertEqual(self.pay_on_delivery(quotation, key, po_no="REF-7").po_no, "REF-7")

	def test_an_item_the_shop_withdrew_is_said_before_the_payment(self):
		for values in ({"disabled": 1}, {"end_of_life": nowdate()}):
			quotation, key = self.make_payable()
			before = frappe.db.get_value("Item", self.item, list(values), as_dict=True)
			frappe.db.set_value("Item", self.item, values)
			with self.subTest(values=values):
				with self.browser(), self.assertRaisesRegex(frappe.ValidationError, "revised quote"):
					b2b_api.start_quote_payment(quotation.name, COD_PAYMENT_MODE, key=key)
			frappe.db.set_value("Item", self.item, before)

	def test_an_item_no_longer_sold_is_said_too(self):
		quotation, key = self.make_payable()
		frappe.db.set_value("Item", self.item, "is_sales_item", 0)
		with self.browser(), self.assertRaisesRegex(frappe.ValidationError, "revised quote"):
			b2b_api.start_quote_payment(quotation.name, COD_PAYMENT_MODE, key=key)

	def test_a_line_erpnext_takes_though_its_item_is_disabled_stops_nothing(self):
		"""Our ERPNext keeps « Freeline » and « Subtotal » disabled, and orders them all the same."""
		quotation, key = self.make_payable()
		frappe.db.set_value("Item", self.item, "disabled", 1)
		with patch("erpnext.stock.doctype.item.item.validate_end_of_life") as ask_erpnext:
			neo_quotes.validate_quoted_items(quotation)
		ask_erpnext.assert_called_once_with(self.item)
		with self.browser(), self.assertRaisesRegex(frappe.ValidationError, "revised quote"):
			b2b_api.start_quote_payment(quotation.name, COD_PAYMENT_MODE, key=key)

	def test_money_that_arrives_after_an_order_of_the_desk_makes_no_second_one(self):
		quotation, _key = self.make_payable()
		order = self.order_at_the_desk(quotation)
		quotation.reload()

		with self.assertRaisesRegex(frappe.ValidationError, "already been placed"):
			quotes.place_quote_paid_order(quotation, "")

		rows = frappe.get_all("Sales Order Item", {"prevdoc_docname": quotation.name}, pluck="parent")
		self.assertEqual(set(rows), {order.name})

	def test_a_quote_closed_at_the_desk_is_neither_offered_nor_paid(self):
		lost, lost_key = self.make_payable()
		reason = frappe.get_doc({"doctype": "Quotation Lost Reason", "order_lost_reason": "ZZ too dear"})
		lost.declare_enquiry_lost([{"lost_reason": reason.insert().name}], [])
		ordered, ordered_key = self.make_payable()
		self.order_at_the_desk(ordered).submit()
		for quotation, key, status in ((lost, lost_key, "Declined"), (ordered, ordered_key, "Accepted")):
			with self.subTest(status=status):
				detail = self.read(quotation, key)
				self.assertEqual((detail["status"], detail["can_pay"]), (status, False))
				with self.browser(), self.assertRaises(frappe.ValidationError):
					b2b_api.start_quote_payment(quotation.name, COD_PAYMENT_MODE, key=key)

	def test_a_quote_marked_lost_at_the_desk_is_revised_and_paid(self):
		lost, _key = self.make_payable()
		reason = frappe.get_doc({"doctype": "Quotation Lost Reason", "order_lost_reason": "ZZ too dear"})
		lost.declare_enquiry_lost([{"lost_reason": reason.insert().name}], [])

		self.merchant()
		self.assertTrue(admin_b2b.get_quote(lost.name)["can_revise"])
		revised = frappe.get_doc("Quotation", admin_b2b.revise_quote(lost.name)["name"])
		self.assertEqual((revised.amended_from, revised.lost_reasons), (lost.name, []))
		key = self.send(revised, 15)

		self.assertEqual(self.read(revised, key)["status"], "Quoted")
		self.assertTrue(self.pay_on_delivery(revised, key))

	def test_a_quote_its_buyer_declined_or_the_merchant_withdrew_stays_closed(self):
		for by_buyer in (True, False):
			with self.subTest(by_buyer=by_buyer):
				quotation, _key = self.make_payable()
				quotes.decline_quote(quotation, by_buyer=by_buyer)
				self.merchant()
				self.assertFalse(admin_b2b.get_quote(quotation.name)["can_revise"])
				with self.assertRaises(frappe.ValidationError):
					admin_b2b.revise_quote(quotation.name)
				frappe.set_user("Administrator")

	def test_an_order_the_merchant_is_writing_from_it_stops_the_payment_too(self):
		quotation, key = self.make_payable()
		self.order_at_the_desk(quotation)

		with self.browser(), self.assertRaisesRegex(frappe.ValidationError, "already been placed"):
			b2b_api.start_quote_payment(quotation.name, COD_PAYMENT_MODE, key=key)

	def order_at_the_desk(self, quotation):
		frappe.set_user("Administrator")
		order = _make_sales_order(quotation.name)
		order.delivery_date = nowdate()
		for row in order.items:
			row.delivery_date = nowdate()
		return order.insert()


class TestTheStatesOfTheErp(QuoteMoneyCase):
	def test_what_the_desk_says_of_a_sent_quote_is_what_everybody_reads(self):
		sent = {"docstatus": 1, "commera_b2b_quote_status": "Quoted", "valid_till": None}
		for status, read in (
			("Open", "Quoted"),
			("Replied", "Quoted"),
			("Lost", "Declined"),
			("Ordered", "Accepted"),
			("Partially Ordered", "Accepted"),
		):
			with self.subTest(status=status):
				self.assertEqual(quotes.effective_quote_status(frappe._dict(sent, status=status)), read)
