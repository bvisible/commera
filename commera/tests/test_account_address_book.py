# //// Neoffice — added file (no upstream equivalent)
"""The account address book asks before it deletes and keeps a preferred delivery address."""

from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils import cint
from frappe.utils.jinja import get_jenv

from commera.api.users import delete_user_address
from commera.core import get_party
from commera.sdk import account
from commera.shop_themes.template_overlay import find_drawn
from commera.shop_themes.theme_resolver import get_theme_environment
from commera.tests.test_order_access import make_website_user
from commera.themes.commera_standard.pages.account import address as starter_address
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


def render_account_address():
	"""The body of the account address page, as the storefront serves it."""
	source = Path(find_drawn(STARTER_THEME / "pages/account/address.html")).read_text()
	environment = get_theme_environment(get_jenv(), [str(STARTER_THEME)])
	template = environment.from_string(source.replace('{% extends "components/base.html" %}', ""))
	context = {
		"commera": frappe._dict(account=frappe._dict(list_addresses=lambda: [])),
		"countries": [],
		"other_markets": [],
		"market_switches": {},
		"default_country": None,
		"swiss": {"house_number": True, "cantons": {}},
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

	def test_a_delete_asks_first_and_the_form_offers_the_preferred_delivery_box(self):
		html = render_account_address()

		self.assertIn("ask_remove(address)", html)
		self.assertIn("Delete this address?", html)
		self.assertIn("Keep address", html)
		self.assertIn("Yes, delete address", html)
		self.assertIn("form.is_shipping_address", html)
		self.assertIn("Use as my preferred delivery address", html)
		self.assertIn("Preferred delivery address", html)

	def test_a_saved_address_abroad_is_read_with_its_country_in_the_page_language(self):
		# A saved address holds the country's record name, which is English.
		if not frappe.db.exists("Translation", {"language": "fr", "source_text": "Switzerland"}):
			frappe.get_doc(
				{
					"doctype": "Translation",
					"language": "fr",
					"source_text": "Switzerland",
					"translated_text": "Suisse",
				}
			).insert(ignore_permissions=True)
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		frappe.local.lang = "fr"
		with patch("commera.localization.country_switcher.get_store_country", return_value="France"):
			saved = self.save(self.shopper, **HOME)
			frappe.set_user(self.shopper)
			self.assertEqual(account.list_addresses()[0]["lines"], saved["lines"])

		self.assertEqual(saved["lines"][-1], "Suisse")
		picker = get_theme_environment(get_jenv(), [str(STARTER_THEME)]).from_string(
			'{% from "components/macros/address_picker.html" import address_picker %}'
			'{{ address_picker("shipping", [], [address], [], None) }}'
		)
		self.assertIn("Suisse", picker.render({"address": saved}))
		card = (STARTER_THEME / "components" / "address_card.html").read_text()
		self.assertIn("address.lines", card)

	def test_the_confirmation_is_shown_for_one_address_only(self):
		html = render_account_address()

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

	def tie(self, address, doctype, name):
		"""The office ties the address to one more party. Written beside it: a company refuses the links of another party."""
		row = {"doctype": "Dynamic Link", "parenttype": "Address", "parentfield": "links", "parent": address}
		frappe.get_doc({**row, "link_doctype": doctype, "link_name": name, "idx": 2}).db_insert()

	def test_an_address_that_is_also_of_somebody_else_is_read_not_changed(self):
		# A supplier often bears the name of the customer it also is.
		namesake = {"doctype": "Supplier", "supplier_name": get_party(self.shopper).name}
		supplier = frappe.get_doc(namesake).insert(ignore_permissions=True, ignore_mandatory=True)
		for doctype, name in (
			("Customer", get_party(self.other).name),
			("Supplier", supplier.name),
			("Company", frappe.db.get_value("Company", {}, "name")),
			("Warehouse", frappe.db.get_value("Warehouse", {"is_group": 0}, "name")),
		):
			with self.subTest(doctype=doctype):
				shared = self.save(self.shopper, **HOME)["name"]
				self.tie(shared, doctype, name)
				frappe.set_user(self.shopper)
				fields = ["address_line1", "is_shipping_address", "modified"]
				before = frappe.db.get_value("Address", shared, fields)
				for act in (
					lambda: account.save_address({"name": shared, "address_line1": "Rue Elsewhere 1"}),
					lambda: account.save_address({"name": shared, "is_shipping_address": 1}),
					lambda: account.delete_address(shared),
					lambda: delete_user_address(shared),
				):
					with self.assertRaisesRegex(frappe.ValidationError, "contact us"):
						act()
				self.assertEqual(frappe.db.get_value("Address", shared, fields), before)
				self.assertIn(shared, [row["name"] for row in account.list_addresses()])
				frappe.db.delete(
					"Dynamic Link", {"parent": shared, "link_doctype": doctype, "link_name": name}
				)
				account.delete_address(shared)
				self.assertFalse(frappe.db.exists("Address", shared))

	def test_the_address_of_the_lead_they_were_is_theirs_to_change(self):
		"""A visitor who asks for a quote is a Lead, and ERPNext leaves the Lead on the address of the customer it became."""
		lead = frappe.get_doc({"doctype": "Lead", "lead_name": "ZZ Address"}).insert(ignore_permissions=True)
		mine = self.save(self.shopper, **HOME)["name"]
		self.tie(mine, "Lead", lead.name)
		# The database finds a customer whatever the case of the link, and so does the rule.
		link = {"parent": mine, "link_doctype": "Customer"}
		frappe.db.set_value("Dynamic Link", link, "link_name", get_party(self.shopper).name.upper())

		frappe.set_user(self.shopper)
		saved = account.save_address({"name": mine, "address_line1": "Rue du Lac 3"})
		self.assertIn("Rue du Lac", saved["address_line1"])
		account.delete_address(mine)
		self.assertFalse(frappe.db.exists("Address", mine))

	def test_the_checkout_names_the_preferred_addresses(self):
		addresses = [
			{"name": "ADDR-A", "is_primary_address": True, "is_shipping_address": False},
			{"name": "ADDR-B", "is_primary_address": False, "is_shipping_address": True},
			{"name": "ADDR-C", "is_primary_address": False, "is_shipping_address": False},
		]

		self.assertEqual(
			starter_checkout.get_preferred_addresses(addresses),
			{"shipping": "ADDR-B", "billing": "ADDR-A"},
		)
		self.assertEqual(
			starter_checkout.get_preferred_addresses(addresses[2:]), {"shipping": None, "billing": None}
		)
		self.assertEqual(starter_checkout.get_preferred_addresses([]), {"shipping": None, "billing": None})
