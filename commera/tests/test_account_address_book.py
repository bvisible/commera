# //// Neoffice — added file (no upstream equivalent)
"""The account address book asks before it deletes and keeps a preferred delivery address."""

from pathlib import Path

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import cint
from frappe.utils.jinja import get_jenv

from commera.sdk import account
from commera.shop_themes.theme_resolver import get_theme_environment
from commera.tests.test_order_access import make_website_user
from commera.tests.webshop_catalog_support import keys_on
from commera.themes.commera_standard.pages.cart import checkout as starter_checkout

STARTER_THEME = Path(__file__).resolve().parents[1] / "themes" / "commera_standard"

HOME = {
	"address_type": "Billing",
	"address_line1": "Rue du Midi 10",
	"city": "Lausanne",
	"pincode": "1003",
	"country": "Switzerland",
	"phone": "0213110000",
}
WORK = {**HOME, "address_type": "Shipping", "address_line1": "Bahnhofstrasse 5", "city": "Zurich"}


def render_account_address(address_book):
	"""The body of the account address page, as the storefront serves it."""
	source = (STARTER_THEME / "pages/account/address.html").read_text()
	environment = get_theme_environment(get_jenv(), [str(STARTER_THEME)])
	template = environment.from_string(source.replace('{% extends "components/base.html" %}', ""))
	context = {
		"commera": frappe._dict(account=frappe._dict(list_addresses=lambda: [])),
		"countries": [],
		"other_markets": [],
		"market_switches": {},
		"default_country": None,
		"swiss": None,
		"address_book": address_book,
	}
	return template.render(context)


class TestAccountAddressBook(IntegrationTestCase):
	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.shopper = make_website_user()
		self.other = make_website_user()

	def save(self, user, **values):
		frappe.set_user(user)
		return account.save_address(values)

	def test_with_the_key_off_a_delete_is_at_once_and_there_is_no_preferred_delivery_box(self):
		html = render_account_address(False)

		self.assertIn("remove(address)", html)
		self.assertNotIn("ask_remove", html)
		self.assertNotIn("form.is_shipping_address", html)
		self.assertNotIn("Delete this address?", html)

	def test_with_the_key_on_a_delete_asks_first_and_the_form_offers_the_preferred_delivery_box(self):
		html = render_account_address(True)

		self.assertIn("ask_remove(address)", html)
		self.assertIn("Delete this address?", html)
		self.assertIn("Keep address", html)
		self.assertIn("Yes, delete address", html)
		self.assertIn("form.is_shipping_address", html)
		self.assertIn("Use as my preferred delivery address", html)
		self.assertIn("Preferred delivery address", html)

	def test_the_confirmation_is_shown_for_one_address_only(self):
		html = render_account_address(True)

		self.assertIn("confirm_remove === address.name", html)

	def test_a_preferred_delivery_address_takes_the_place_of_the_one_before(self):
		first = self.save(self.shopper, **WORK, is_shipping_address=1)
		self.assertTrue(first["is_shipping_address"])
		second = self.save(self.shopper, **HOME, is_shipping_address=1)
		self.assertTrue(second["is_shipping_address"])

		flags = {row["name"]: row["is_shipping_address"] for row in account.list_addresses()}
		self.assertEqual(flags, {first["name"]: False, second["name"]: True})

	def test_a_shopper_cannot_prefer_or_delete_an_address_of_another(self):
		theirs = self.save(self.other, **HOME)

		frappe.set_user(self.shopper)
		with self.assertRaises(frappe.DoesNotExistError):
			account.save_address({"name": theirs["name"], "is_shipping_address": 1})
		with self.assertRaises(frappe.ValidationError):
			account.delete_address(theirs["name"])
		frappe.set_user("Administrator")
		self.assertFalse(cint(frappe.db.get_value("Address", theirs["name"], "is_shipping_address")))
		self.assertTrue(frappe.db.exists("Address", theirs["name"]))

	def test_the_checkout_names_the_preferred_addresses_only_with_the_key_on(self):
		addresses = [
			{"name": "ADDR-A", "is_primary_address": True, "is_shipping_address": False},
			{"name": "ADDR-B", "is_primary_address": False, "is_shipping_address": True},
			{"name": "ADDR-C", "is_primary_address": False, "is_shipping_address": False},
		]

		self.assertIsNone(starter_checkout.get_preferred_addresses(addresses))
		with keys_on("address_book"):
			self.assertEqual(
				starter_checkout.get_preferred_addresses(addresses),
				{"shipping": "ADDR-B", "billing": "ADDR-A"},
			)
			self.assertEqual(
				starter_checkout.get_preferred_addresses(addresses[2:]), {"shipping": None, "billing": None}
			)
			self.assertEqual(
				starter_checkout.get_preferred_addresses([]), {"shipping": None, "billing": None}
			)
