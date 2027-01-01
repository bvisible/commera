# //// Neoffice — added file (no upstream equivalent)
"""Whoever the merchant takes off a customer's portal users does not come back by the Contact that still names them:
upstream holds that for a wholesale account, and prices here also follow the customer's group and their own list."""

import frappe
from frappe.contacts.doctype.contact.contact import get_contact_name
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.tests import IntegrationTestCase

from commera.checkout.quotation import get_cart_quotation
from commera.customers.party import GUEST_CHECKOUT_FIELD, get_party
from commera.neo_core import (
	TAKEN_BACK_FIELD,
	get_established_customer,
	get_or_create_user_contact,
	is_guest_record,
)
from commera.tests import test_cart_checkout


class TestABuyerTakenOffACustomer(IntegrationTestCase):
	create_shopper = test_cart_checkout.TestCartCheckout.create_shopper

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		if not frappe.get_meta("Customer").has_field(TAKEN_BACK_FIELD):  # the theme's: this site has no theme
			create_custom_fields({"Customer": [{"fieldname": TAKEN_BACK_FIELD, "fieldtype": "Small Text"}]})
			cls.addClassCleanup(frappe.delete_doc, "Custom Field", f"Customer-{TAKEN_BACK_FIELD}", force=True)

	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.set_user, "Administrator")
		self.buyer = self.create_shopper()
		frappe.set_user(self.buyer)
		self.customer = get_party().name
		self.assertTrue(self.is_one_of_its_buyers())

	def is_one_of_its_buyers(self) -> bool:
		return bool(frappe.db.exists("Portal User", {"parent": self.customer, "user": self.buyer}))

	def save_portal_users(self, users: list[str], customer: str | None = None):
		frappe.set_user("Administrator")
		doc = frappe.get_doc("Customer", customer or self.customer)
		doc.set("portal_users", [{"user": user} for user in users])
		doc.save()
		frappe.set_user(self.buyer)

	def take_off_the_buyer(self):
		self.save_portal_users([])
		if "neoffice_theme" not in frappe.get_installed_apps():
			frappe.db.set_value("Customer", self.customer, TAKEN_BACK_FIELD, self.buyer.lower())
		taken_off = frappe.db.get_value("Customer", self.customer, TAKEN_BACK_FIELD)
		self.assertEqual(taken_off, self.buyer.lower(), "the theme writes who was taken off")

	def test_they_get_a_customer_of_their_own_at_their_next_visit(self):
		self.take_off_the_buyer()

		self.assertIsNone(get_party(create=False))
		self.assertNotEqual(get_party().name, self.customer)
		self.assertFalse(self.is_one_of_its_buyers())

	def test_another_address_of_the_same_person_does_not_bring_them_back(self):
		if "neoffice_theme" not in frappe.get_installed_apps():
			self.skipTest("the theme knows the person by the contact")
		frappe.set_user("Administrator")
		second = f"at-home-{self.buyer}"
		contact = frappe.get_doc("Contact", get_contact_name(self.buyer))
		contact.append("email_ids", {"email_id": second})
		contact.save()
		self.assertEqual(get_established_customer(second), self.customer)
		self.take_off_the_buyer()

		self.assertIsNone(get_established_customer(second))

	def test_their_checkout_writes_on_a_contact_of_their_own(self):
		company_s = get_contact_name(self.buyer)
		self.assertEqual(get_or_create_user_contact(self.buyer, self.customer), company_s)
		self.take_off_the_buyer()

		own = get_or_create_user_contact(self.buyer)
		self.assertNotEqual(own, company_s)
		self.assertEqual(get_or_create_user_contact(self.buyer), own)
		self.assertFalse(frappe.db.exists("Dynamic Link", {"parent": own, "link_name": self.customer}))
		self.assertNotEqual(get_cart_quotation().contact_person, company_s)

	def test_a_contact_nobody_took_off_is_still_let_in(self):
		self.save_portal_users([])
		frappe.db.set_value("Customer", self.customer, TAKEN_BACK_FIELD, "zz-somebody-else@example.com")

		self.assertEqual(get_party().name, self.customer)
		self.assertTrue(self.is_one_of_its_buyers())

	def test_put_back_they_buy_as_that_customer_again(self):
		"""The customer they got meanwhile is newer: the shop went on finding it first."""
		if "neoffice_theme" not in frappe.get_installed_apps():
			self.skipTest("the theme lets go of the customer made meanwhile")
		self.take_off_the_buyer()
		meanwhile = get_party().name
		self.assertNotEqual(meanwhile, self.customer)

		self.save_portal_users([self.buyer])
		self.assertEqual(get_party().name, self.customer)

	def test_a_contact_of_two_customers_is_still_a_buyer_of_the_other(self):
		frappe.set_user("Administrator")
		other = frappe.copy_doc(frappe.get_doc("Customer", self.customer))
		other.update(
			{"customer_name": f"{self.customer} Two", "portal_users": [], "customer_primary_contact": None}
		)
		other.flags.ignore_mandatory = True
		other.insert()
		contact = frappe.get_doc("Contact", get_contact_name(self.buyer))
		contact.append("links", {"link_doctype": "Customer", "link_name": other.name})
		contact.save()
		frappe.db.delete("Portal User", {"parent": other.name})
		self.take_off_the_buyer()

		self.assertEqual(get_party().name, other.name)

	def test_a_company_that_is_also_a_supplier_does_not_open_its_purchases(self):
		"""A portal user of a supplier reads its purchase orders and its invoices."""
		frappe.set_user("Administrator")
		supplier = frappe.get_doc(
			{
				"doctype": "Supplier",
				"supplier_name": f"{self.customer} Supplier",
				"supplier_group": frappe.db.get_value("Supplier Group", {"is_group": 0}, "name"),
			}
		)
		supplier.flags.ignore_mandatory = True
		supplier.insert()
		contact = frappe.get_doc("Contact", get_contact_name(self.buyer))
		contact.append("links", {"link_doctype": "Supplier", "link_name": supplier.name})
		contact.save()
		self.take_off_the_buyer()

		party = get_party()
		self.assertEqual(party.doctype, "Customer")
		self.assertNotEqual(party.name, self.customer)
		self.assertFalse(frappe.db.exists("Portal User", {"parenttype": "Supplier", "user": self.buyer}))

	def test_a_quote_they_accept_by_its_link_is_not_that_customer_s(self):
		"""Who accepts a quote is found by the address it was sent to (quote_party.py)."""
		self.assertEqual(get_established_customer(self.buyer), self.customer)

		self.take_off_the_buyer()
		self.assertIsNone(get_established_customer(self.buyer))

	def test_the_record_of_a_buyer_taken_off_is_no_guest_record_again(self):
		"""Anybody may type an address at a guest checkout: it never opens what somebody's account was."""
		frappe.db.set_value("Customer", self.customer, GUEST_CHECKOUT_FIELD, 1)
		self.take_off_the_buyer()
		taken_off = frappe.db.get_value("Customer", self.customer, TAKEN_BACK_FIELD)
		frappe.db.set_value("Customer", self.customer, TAKEN_BACK_FIELD, None)
		self.assertTrue(is_guest_record(self.customer))

		frappe.db.set_value("Customer", self.customer, TAKEN_BACK_FIELD, taken_off)
		self.assertFalse(is_guest_record(self.customer))
