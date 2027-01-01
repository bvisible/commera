# //// Neoffice — added file (no upstream equivalent)
"""An address is written as its own country writes it, by one function, on every screen: "1003 Lausanne"."""

from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils.jinja import get_jenv

from commera.api.admin.customers import format_address
from commera.b2b.quotes import format_address_summary
from commera.customers.addresses import format_addresses
from commera.localization import street
from commera.orders.packages import (
	format_order_address,
	get_company_ship_from_address,
	get_shipping_address,
)
from commera.orders.snapshot import SHIPPING_ADDRESS_FIELDS
from commera.orders.snapshot import get_shipping_address as read_order_address
from commera.sdk import account
from commera.shipping.pickup import get_pickup_addresses
from commera.shop_themes.theme_resolver import get_theme_environment
from commera.tests.test_swiss_address import ensure_house_number_field

STARTER_THEME = Path(__file__).resolve().parents[1] / "themes" / "commera_standard"

LAUSANNE = {
	"address_line1": "Rue du Midi",
	"custom_house_number": "10",
	"city": "Lausanne",
	"state": "Vaud",
	"pincode": "1003",
	"country": "Switzerland",
}
LYON = {"address_line1": "3 rue Mercière", "city": "Lyon", "pincode": "69002", "country": "France"}
BENGALURU = {
	"address_line1": "No. 14, 3rd Cross",
	"address_line2": "Near CMH Hospital",
	"city": "Bengaluru",
	"state": "Karnataka",
	"pincode": "560038",
	"country": "India",
}


class AddressLinesCase(IntegrationTestCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		ensure_house_number_field()

	def setUp(self):
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		frappe.local.lang = "en"
		self.sell_from("Switzerland")

	def sell_from(self, country):
		shop = patch("commera.localization.country_switcher.get_store_country", return_value=country)
		shop.start()
		self.addCleanup(shop.stop)

	def make_address(self, values, **more):
		title = f"ZZ Lines {frappe.generate_hash(length=8)}"
		address = {"doctype": "Address", "address_title": title, "address_type": "Shipping"}
		return frappe.get_doc({**address, **values, **more}).insert(ignore_permissions=True)


class TestAddressLines(AddressLinesCase):
	def lines(self, values, **more):
		return street.get_address_lines(frappe._dict({**values, **more}))

	def test_a_swiss_address_of_a_swiss_shop_ends_with_the_postal_code_and_the_town(self):
		self.assertEqual(self.lines(LAUSANNE), ["Rue du Midi 10", "1003 Lausanne"])
		self.assertEqual(
			self.lines(LAUSANNE, address_line2="Case postale 12"),
			["Rue du Midi 10", "Case postale 12", "1003 Lausanne"],
		)

	def test_the_six_countries_write_the_postal_code_first(self):
		for country in ("Switzerland", "Liechtenstein", "France", "Germany", "Austria"):
			with self.subTest(country=country):
				lines = self.lines(
					{"city": "Ville", "state": "Region", "pincode": "1234", "country": country}
				)
				self.assertEqual(lines[0], "1234 Ville")
		italian = {"city": "Milano", "pincode": "20121", "country": "Italy"}
		self.assertEqual(self.lines(italian, state="MI"), ["20121 Milano (MI)", "Italy"])
		self.assertEqual(self.lines(italian), ["20121 Milano", "Italy"])

	def test_a_country_abroad_is_named_in_the_language_of_the_reader(self):
		self.assertEqual(self.lines(LYON), ["3 rue Mercière", "69002 Lyon", "France"])
		french = {"Germany": "Allemagne", "India": "Inde"}
		with patch.object(street, "_", side_effect=french.get):
			self.assertEqual(self.lines(LYON, country="Germany")[-1], "Allemagne")
			self.assertEqual(self.lines(BENGALURU)[-1], "Inde")

	def test_a_swiss_address_of_a_french_shop_names_its_country(self):
		self.sell_from("France")
		self.assertEqual(self.lines(LAUSANNE), ["Rue du Midi 10", "1003 Lausanne", "Switzerland"])
		self.assertEqual(self.lines(LYON), ["3 rue Mercière", "69002 Lyon"])

	def test_an_indian_address_reads_as_upstream_writes_it_even_in_an_indian_shop(self):
		for shop in ("Switzerland", "India"):
			with self.subTest(shop=shop):
				self.sell_from(shop)
				self.assertEqual(
					self.lines(BENGALURU),
					["No. 14, 3rd Cross", "Near CMH Hospital", "Bengaluru, Karnataka 560038", "India"],
				)

	def test_the_house_number_stands_where_the_country_writes_it(self):
		# The site keeps the number apart, whatever the country: "12 rue des Granges" is stored in two fields.
		kept = {"address_line1": "rue des Granges", "custom_house_number": "12", "city": "Besançon"}
		for country in ("France", "India", "United Kingdom"):
			with self.subTest(country=country):
				self.assertEqual(self.lines(kept, country=country)[0], "12 rue des Granges")
				self.assertEqual(
					self.lines(kept, country=country, address_line1="12 rue des Granges")[0],
					"12 rue des Granges",
				)
		for country in ("Switzerland", "Germany", "Italy", "Spain", ""):
			with self.subTest(country=country):
				self.assertEqual(self.lines(kept, country=country)[0], "rue des Granges 12")
		self.assertEqual(self.lines(kept, country="France", address_line1="")[0], "12")

	def test_an_order_sent_to_france_reads_the_same_street_in_its_e_mails(self):
		empty = {f"address_{field}": None for field in SHIPPING_ADDRESS_FIELDS}
		row = frappe._dict(empty, address_name="ZZ", address_address_line1="rue des Granges")
		row.address_custom_house_number = "12"
		for country, line in (("France", "12 rue des Granges"), ("Switzerland", "rue des Granges 12")):
			with self.subTest(country=country):
				row.address_country = country
				self.assertEqual(read_order_address(row)["address_line1"], line)

	def test_a_missing_part_leaves_no_gap(self):
		self.assertEqual(self.lines({"city": "Lausanne", "country": "Switzerland"}), ["Lausanne"])
		self.assertEqual(self.lines({"pincode": "1003", "country": "Switzerland"}), ["1003"])
		self.assertEqual(self.lines({"state": "Vaud", "country": "Switzerland"}), ["Vaud"])
		self.assertEqual(self.lines({"city": "Pune", "pincode": "411001"}), ["Pune 411001"])
		self.assertEqual(self.lines({}), [])
		self.assertIsNone(street.format_address(frappe._dict()))


class TestEveryScreenWritesTheSameAddress(AddressLinesCase):
	def test_on_a_customer_and_on_an_order(self):
		address = frappe._dict(LAUSANNE)
		self.assertEqual(format_address(address), "Rue du Midi 10\n1003 Lausanne")
		self.assertEqual(format_order_address(address), "Rue du Midi 10\n1003 Lausanne")
		order = frappe._dict(shipping_address_name=self.make_address(LAUSANNE).name)
		self.assertEqual(get_shipping_address(order), "Rue du Midi 10\n1003 Lausanne")

	def test_on_a_quote_with_its_house_number(self):
		quoted = format_address_summary(self.make_address(LAUSANNE).name)
		self.assertEqual(quoted["lines"], ["Rue du Midi 10", "1003 Lausanne"])

	def test_on_one_line_with_the_phone_in_the_language_of_the_reader(self):
		address = self.make_address(LAUSANNE, phone="021 311 00 00")
		(shown,) = format_addresses([address], "Shipping")
		self.assertEqual(shown["display"], "Rue du Midi 10, 1003 Lausanne, Phone: 021 311 00 00")

		# The catalogue is given here: a site made for the tests may not have compiled commera's own.
		french = {"Phone: {0}": "Téléphone : {0}"}
		with patch.object(frappe, "_", side_effect=lambda text, *args, **kwargs: french.get(text, text)):
			(shown,) = format_addresses([address], "Shipping")
		self.assertEqual(shown["display"], "Rue du Midi 10, 1003 Lausanne, Téléphone : 021 311 00 00")

	def test_on_a_pickup_point_with_its_house_number(self):
		warehouse = frappe.db.get_value("Warehouse", {"is_group": 0}, "name")
		links = [{"link_doctype": "Warehouse", "link_name": warehouse}]
		self.make_address(LAUSANNE, address_type="Shop", links=links)
		address = get_pickup_addresses([warehouse])[warehouse]
		(shown,) = format_addresses([address], "Shop")
		self.assertEqual(shown["display"], "Rue du Midi 10, 1003 Lausanne")

	def test_at_the_checkout_and_in_the_address_book(self):
		saved = account.get_address_result(self.make_address(LAUSANNE))
		self.assertEqual(saved["lines"], ["Rue du Midi 10", "1003 Lausanne"])
		picker = get_theme_environment(get_jenv(), [str(STARTER_THEME)]).from_string(
			'{% from "components/macros/address_picker.html" import address_picker %}'
			'{{ address_picker("shipping", [], [address], [], None) }}'
		)
		html = picker.render({"address": saved})
		self.assertIn("Rue du Midi 10, 1003 Lausanne<", html)
		self.assertNotIn("Vaud", html)

	def test_the_label_of_a_parcel_sent_abroad_names_the_country_of_the_sender(self):
		sender = self.make_address(LAUSANNE, address_type="Billing").name
		for destination, country in ((LAUSANNE, None), (LYON, "Switzerland")):
			with self.subTest(destination=destination["country"]):
				order = frappe._dict(
					company_address=sender, shipping_address_name=self.make_address(destination).name
				)
				expected = ["Rue du Midi 10", "1003 Lausanne", *([country] if country else [])]
				self.assertEqual(get_company_ship_from_address(order).splitlines(), expected)
