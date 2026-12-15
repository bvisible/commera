# //// Neoffice — added file (no upstream equivalent)
"""A Swiss address behind `commera_swiss_address`: street and house number apart, canton from a list, NPA.
Every reader prints the street AND its number: erpnextswiss moves it to `custom_house_number` on save."""

from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_field
from frappe.tests import IntegrationTestCase
from frappe.utils.jinja import get_jenv

from commera.localization import street
from commera.localization.address_states import get_address_format, get_state_codes
from commera.plugin_events import read_shipping_addresses
from commera.sdk import account
from commera.sdk.checkout import get_address_input
from commera.shipping.utils import get_address_payload
from commera.shop_themes.theme_resolver import get_theme_environment
from commera.tests.test_admin_orders import make_test_sales_order
from commera.tests.test_order_access import make_website_user
from commera.tests.webshop_catalog_support import keys_on

STARTER_THEME = Path(__file__).resolve().parents[1] / "themes" / "commera_standard"
COUNTRIES = [{"name": "Switzerland", "title": "Switzerland"}, {"name": "France", "title": "France"}]
SWISS_FORM = {"house_number": True, "cantons": {"VD": "Vaud", "GE": "Geneve"}}


def get_starter_environment():
	return get_theme_environment(get_jenv(), [str(STARTER_THEME)])


def render_account_address(swiss):
	"""The body of the account address page, as the storefront serves it."""
	source = (STARTER_THEME / "pages/account/address.html").read_text()
	template = get_starter_environment().from_string(
		source.replace('{% extends "components/base.html" %}', "")
	)
	context = {
		"commera": frappe._dict(account=frappe._dict(list_addresses=lambda: [])),
		"countries": COUNTRIES,
		"other_markets": [],
		"market_switches": {},
		"default_country": "Switzerland" if swiss else None,
		"swiss": swiss,
	}
	return template.render(context)


def render_checkout_address(swiss):
	template = get_starter_environment().from_string(
		'{% from "components/macros/address_picker.html" import address_picker %}'
		'{{ address_picker("shipping", countries, [], [], swiss) }}'
	)
	return template.render({"countries": COUNTRIES, "swiss": swiss})


MIDI = {
	"address_type": "Billing",
	"address_line1": "Rue du Midi",
	"house_number": "10",
	"city": "Lausanne",
	"pincode": "1003",
	"state": "Vaud",
	"country": "Switzerland",
	"phone": "0213110000",
}


def ensure_house_number_field():
	"""The field every instance of the fleet has (erpnextswiss); a plain bench has not."""
	if not frappe.get_meta("Address").has_field(street.HOUSE_NUMBER_FIELD):
		create_custom_field(
			"Address",
			{
				"fieldname": street.HOUSE_NUMBER_FIELD,
				"label": "House No.",
				"fieldtype": "Data",
				"insert_after": "address_line1",
			},
		)
		frappe.clear_cache(doctype="Address")


class TestSwissAddress(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_house_number_field()

	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.shopper = make_website_user()
		self.other = make_website_user()

	def make_address(self, user=None, **values):
		frappe.set_user(user or self.shopper)
		return account.save_address({**MIDI, **values})

	def test_a_street_and_its_number_make_one_line(self):
		self.assertEqual(street.compose_street_line("Rue du Midi", "10"), "Rue du Midi 10")
		self.assertEqual(street.compose_street_line(" Rue du Midi ", " 10b "), "Rue du Midi 10b")
		self.assertEqual(street.compose_street_line("Rue du Midi", ""), "Rue du Midi")
		self.assertEqual(street.compose_street_line("Rue du Midi", None), "Rue du Midi")
		self.assertEqual(street.compose_street_line("", "10"), "10")

	def test_with_the_key_off_an_address_is_what_it_always_was(self):
		address = self.make_address()

		self.assertFalse({"house_number", "street_line"} & set(address))
		self.assertFalse(frappe.db.get_value("Address", address["name"], street.HOUSE_NUMBER_FIELD))
		self.assertEqual(address["address_line1"], "Rue du Midi")
		self.assertIsNone(street.get_form_config())
		self.assertEqual(get_address_format("Switzerland")["state_label"], "Region")
		self.assertEqual(get_address_format("Switzerland")["postcode_label"], "Postcode")

	def test_with_the_key_on_the_number_is_kept_apart_and_read_back_with_its_street(self):
		with keys_on("swiss_address"):
			address = self.make_address()

			self.assertEqual(frappe.db.get_value("Address", address["name"], street.HOUSE_NUMBER_FIELD), "10")
			self.assertEqual(frappe.db.get_value("Address", address["name"], "address_line1"), "Rue du Midi")
			self.assertEqual(
				(address["address_line1"], address["house_number"], address["street_line"]),
				("Rue du Midi", "10", "Rue du Midi 10"),
			)
			listed = account.list_addresses()
			self.assertEqual([row["street_line"] for row in listed], ["Rue du Midi 10"])
			self.assertEqual(listed[0]["house_number"], "10")

			changed = account.save_address({"name": address["name"], "house_number": "12a"})
			self.assertEqual(changed["street_line"], "Rue du Midi 12a")
			cleared = account.save_address({"name": address["name"], "house_number": ""})
			self.assertEqual((cleared["house_number"], cleared["street_line"]), ("", "Rue du Midi"))

	def test_a_site_without_the_field_keeps_the_number_in_the_street_line(self):
		with keys_on("swiss_address"), patch.object(street, "has_house_number_field", return_value=False):
			address = self.make_address()

			self.assertEqual(address["address_line1"], "Rue du Midi 10")
			self.assertNotIn("house_number", address)
			self.assertEqual(address["street_line"], "Rue du Midi 10")
			self.assertFalse(frappe.db.get_value("Address", address["name"], street.HOUSE_NUMBER_FIELD))

	def test_an_order_and_a_carrier_get_the_whole_street_line(self):
		sales_order = make_test_sales_order()
		with keys_on("swiss_address"):
			address = self.make_address()
		frappe.set_user("Administrator")
		frappe.db.set_value("Sales Order", sales_order.name, "shipping_address_name", address["name"])

		with keys_on("swiss_address"):
			ordered = read_shipping_addresses([sales_order.name])[sales_order.name]
			self.assertEqual(ordered["address_line1"], "Rue du Midi 10")
			self.assertEqual(get_address_payload(address["name"])["line1"], "Rue du Midi 10")

		self.assertEqual(
			read_shipping_addresses([sales_order.name])[sales_order.name]["address_line1"], "Rue du Midi"
		)
		self.assertEqual(get_address_payload(address["name"])["line1"], "Rue du Midi")

	def test_a_shopper_cannot_read_change_or_delete_another_shoppers_address(self):
		with keys_on("swiss_address"):
			address = self.make_address(user=self.other)["name"]
			frappe.set_user(self.shopper)

			self.assertEqual(account.list_addresses(), [])
			with self.assertRaises(frappe.DoesNotExistError):
				account.save_address({"name": address, "house_number": "99"})
			with self.assertRaises(frappe.ValidationError):
				account.delete_address(address)
			self.assertEqual(frappe.db.get_value("Address", address, street.HOUSE_NUMBER_FIELD), "10")

	def test_a_visitor_is_refused(self):
		frappe.set_user("Guest")
		with keys_on("swiss_address"):
			for method in (account.list_addresses, lambda: account.save_address(MIDI)):
				with self.assertRaises(frappe.PermissionError):
					method()

	def test_a_staff_account_without_system_manager_reads_no_shopper_address(self):
		with keys_on("swiss_address"):
			address = self.make_address(user=self.other)["name"]
			staff = "zz-staff-swiss@example.com"
			if not frappe.db.exists("User", staff):
				frappe.get_doc(
					{
						"doctype": "User",
						"email": staff,
						"first_name": "ZZ Staff",
						"send_welcome_email": 0,
						"roles": [{"role": "Sales User"}],
					}
				).insert(ignore_permissions=True)
			frappe.set_user(staff)

			self.assertEqual(account.list_addresses(), [])
			with self.assertRaises(frappe.DoesNotExistError):
				account.save_address({"name": address, "house_number": "99"})
			with self.assertRaises(frappe.ValidationError):
				account.delete_address(address)
			self.assertEqual(frappe.db.get_value("Address", address, street.HOUSE_NUMBER_FIELD), "10")
		frappe.set_user("Administrator")

	def test_the_cantons_are_named_by_their_two_letters_in_the_spelling_of_the_list(self):
		codes = get_state_codes("Switzerland")

		self.assertEqual(len(codes), 26)
		self.assertEqual((codes["VD"], codes["GE"], codes["ZH"]), ("Vaud", "Geneve", "Zurich"))
		self.assertLessEqual(set(codes.values()), set(get_address_format("Switzerland")["states"]))
		self.assertEqual(get_state_codes(None), {})

	def test_with_the_key_on_the_form_asks_for_a_canton_and_an_npa(self):
		with keys_on("swiss_address"):
			swiss = get_address_format("Switzerland")
			config = street.get_form_config()

			self.assertEqual((swiss["state_label"], swiss["postcode_label"]), ("Canton", "Postal code (NPA)"))
			self.assertEqual(get_address_format("India")["postcode_label"], "PIN code")
			self.assertEqual(config["cantons"]["VD"], "Vaud")
			self.assertTrue(config["house_number"])
			with patch.object(street, "has_house_number_field", return_value=False):
				self.assertFalse(street.get_form_config()["house_number"])

	def test_with_the_key_off_the_account_form_and_the_checkout_picker_are_the_plain_ones(self):
		account_form = render_account_address(None)
		picker = render_checkout_address(None)

		self.assertEqual(account_form.count('name="address_line1"'), 1)
		self.assertIn("address_book(", account_form)
		self.assertNotIn("swiss_form", account_form + picker)
		self.assertNotIn("geo_input", account_form + picker)
		self.assertNotIn("house_number", account_form + picker)
		self.assertEqual(picker.count('x-model="forms.shipping.address_line1"'), 1)

	def test_with_the_key_on_a_swiss_address_has_its_street_number_npa_and_canton_fields(self):
		account_form = render_account_address(SWISS_FORM)
		picker = render_checkout_address(SWISS_FORM)

		for html in (account_form, picker):
			self.assertIn("swiss_form", html)
			self.assertIn("geo_input(", html)
			self.assertIn('name="house_number"', html)
			self.assertIn("House no.", html)
			self.assertIn('role="listbox"', html)
		self.assertIn("Postal code (NPA)", account_form)
		self.assertIn('name="state"', account_form)
		self.assertIn("Object.values(swiss.cantons)", account_form)
		# The plain form stays for another country.
		self.assertIn('x-if="!swiss_form', account_form)
		self.assertIn("Apartment, suite, etc.", account_form)

	def test_a_swiss_postal_code_has_four_digits_with_the_key_on(self):
		with keys_on("swiss_address"):
			for pincode in ("abcd", "1003123", "100", "10 03", ""):
				with self.subTest(pincode=pincode):
					if pincode:
						with self.assertRaises(frappe.ValidationError):
							self.make_address(pincode=pincode)
			self.assertEqual(self.make_address(pincode=" 1003 ")["pincode"], "1003")
			# Another country keeps its own format, and a legacy value is not refused when something else changes.
			self.assertEqual(self.make_address(country="France", pincode="75008")["pincode"], "75008")
			legacy = self.make_address()["name"]
			frappe.db.set_value("Address", legacy, "pincode", "legacy-1")
			self.assertTrue(
				account.save_address({"name": legacy, "is_shipping_address": 1})["is_shipping_address"]
			)
			with self.assertRaises(frappe.ValidationError):
				account.save_address({"name": legacy, "pincode": "legacy-2"})

	def test_with_the_key_off_the_postal_code_is_not_checked(self):
		self.assertEqual(self.make_address(pincode="abcd")["pincode"], "abcd")

	def test_the_checkout_refuses_a_swiss_postal_code_that_is_not_four_digits(self):
		frappe.set_user(self.shopper)
		with keys_on("swiss_address"):
			with self.assertRaises(frappe.ValidationError):
				get_address_input({**MIDI, "pincode": "1003123"}, None)
			self.assertEqual(get_address_input({**MIDI, "pincode": "1003"}, None)["po_box"], "1003")
		self.assertEqual(get_address_input({**MIDI, "pincode": "1003123"}, None)["po_box"], "1003123")

	def test_a_swiss_postal_code_field_asks_for_four_digits(self):
		account_form = render_account_address(SWISS_FORM)
		picker = render_checkout_address(SWISS_FORM)

		for html in (account_form, picker):
			self.assertIn('pattern="[0-9]{4}"', html)
			self.assertIn('inputmode="numeric"', html)
			self.assertIn("A Swiss postal code (NPA) has four digits.", html)

	def test_the_canton_of_a_saved_address_is_selected_when_it_is_edited(self):
		# The options are drawn after the model is set, so each one selects itself: a `required` select left
		# empty would refuse the save of an address that already has its canton.
		html = render_account_address(SWISS_FORM)

		self.assertIn(':selected="name === form.state"', html)

	def test_a_site_without_the_number_field_asks_for_one_street_and_number_line(self):
		html = render_account_address({**SWISS_FORM, "house_number": False})

		self.assertNotIn('name="house_number"', html)
		self.assertIn("Street and number", html)
