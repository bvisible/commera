# //// Neoffice — added file (no upstream equivalent). Whose record the order of a guest lands on.
"""A guest types an email the shop never verified, so their order must not land on a record that is not theirs:
it would give them that customer's prices and terms, and write their addresses into its book."""

from unittest.mock import patch

import frappe
from erpnext.selling.doctype.customer.customer import Customer
from frappe.auth import CookieManager
from frappe.tests import IntegrationTestCase
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from commera.checkout.addresses import (
	get_guest_party,  # //// Neoffice — moved by upstream
	open_guest_checkout,
)
from commera.checkout.session import save_cart_quotation
from commera.customers.party import _create_party_for_user, get_party
from commera.tests import ignore_erp_rule_options, test_cart_checkout
from commera.tests.test_admin_orders import ensure_fiscal_year
from commera.tests.test_server_cart import list_item


class TestGuestCustomer(IntegrationTestCase):
	create_item = test_cart_checkout.TestCartCheckout.create_item

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		settings = frappe.get_cached_doc("Commera Settings")
		cls.default_price_list = settings.get_default_price_list()
		cls.sale_price_list = settings.get_sale_price_list()
		cls.warehouse = settings.ecommerce_warehouse
		cls.company = settings.company
		ensure_fiscal_year()

	def setUp(self):
		self.addCleanup(frappe.db.rollback)
		self.addCleanup(frappe.set_user, "Administrator")
		ignore_erp_rule_options(self)
		self.email = f"zz-guest-{frappe.generate_hash(length=8)}@example.com"

	# -- fixtures ---------------------------------------------------------------------------------

	def staff_customer(self) -> str:
		"""A customer the shop's staff made: no account, no guest checkout behind it."""
		customer = frappe.get_doc(
			{"doctype": "Customer", "customer_name": "ZZ Established Customer", "customer_type": "Company"}
		).insert(ignore_permissions=True)
		frappe.get_doc(
			{
				"doctype": "Contact",
				"first_name": "ZZ Established",
				"email_ids": [{"email_id": self.email, "is_primary": 1}],
				"links": [{"link_doctype": "Customer", "link_name": customer.name}],
			}
		).insert(ignore_permissions=True)
		return customer.name

	def account_customer(self) -> str:
		"""A customer with a storefront account, verified by its email."""
		frappe.get_doc(
			{
				"doctype": "User",
				"email": self.email,
				"first_name": "ZZ Account",
				"send_welcome_email": 0,
				"user_type": "Website User",
				"roles": [{"role": "Customer"}],
			}
		).insert(ignore_permissions=True)
		return _create_party_for_user(self.email).name

	def guest_request(self):
		if not hasattr(frappe.local, "request"):
			self.addCleanup(delattr, frappe.local, "request")
		frappe.local.request = Request(EnvironBuilder(path="/api/method/x").get_environ())
		frappe.local.request_ip = "127.0.0.1"
		frappe.local.cookie_manager = CookieManager()
		frappe.set_user("Guest")

	def allow_guest_checkout(self):
		frappe.db.set_single_value("Commera Settings", "allow_guest_checkout", 1)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		self.addCleanup(frappe.clear_document_cache, "Commera Settings", "Commera Settings")

	# -- the record a guest gets ------------------------------------------------------------------

	def test_a_guest_never_gets_the_record_staff_made(self):
		established = self.staff_customer()

		customer, contact = get_guest_party(self.email)

		self.assertNotEqual(customer, established)
		self.assertTrue(frappe.get_doc("Contact", contact).has_link("Customer", customer))

	def test_a_guest_never_gets_the_record_of_an_account(self):
		established = self.account_customer()

		self.assertNotEqual(get_guest_party(self.email)[0], established)

	def test_a_returning_guest_keeps_one_record(self):
		first = get_guest_party(self.email)

		self.assertEqual(get_guest_party(self.email), first)

	def test_the_guest_cart_is_not_priced_with_the_rule_of_a_customer_it_is_not(self):
		established = self.staff_customer()
		item_code = self.create_item(sale_rate=None)
		# A cart takes only what a published product sells
		list_item(item_code)
		frappe.get_doc(
			{
				"doctype": "Pricing Rule",
				"title": f"ZZ rule {self.email}",
				"apply_on": "Item Code",
				"items": [{"item_code": item_code}],
				"selling": 1,
				"applicable_for": "Customer",
				"customer": established,
				"rate_or_discount": "Discount Percentage",
				"discount_percentage": 50,
				"company": self.company,
				"currency": frappe.get_cached_value("Company", self.company, "default_currency"),
			}
		).insert(ignore_permissions=True)
		self.allow_guest_checkout()
		self.guest_request()

		cart = {"items": [{"item": {"display_name": "ZZ"}, "variant": {"item_code": item_code}, "qty": 1}]}
		quotation = save_cart_quotation(open_guest_checkout(self.email, None, cart))

		self.assertNotEqual(quotation.party_name, established)
		self.assertEqual(quotation.items[0].rate, test_cart_checkout.DEFAULT_RATE)

	def test_a_guest_who_signs_up_takes_their_guest_record_with_them(self):
		guest_record = get_guest_party(self.email)[0]
		frappe.get_doc(
			{
				"doctype": "User",
				"email": self.email,
				"first_name": "ZZ Signed Up",
				"send_welcome_email": 0,
				"user_type": "Website User",
				"roles": [{"role": "Customer"}],
			}
		).insert(ignore_permissions=True)

		self.assertEqual(get_party(self.email).name, guest_record)
		self.assertNotEqual(get_guest_party(self.email)[0], guest_record, "the account is no guest any more")

	def test_a_signed_in_shopper_gets_the_established_record_not_a_guest_one(self):
		get_guest_party(self.email)
		established = self.staff_customer()
		frappe.get_doc(
			{
				"doctype": "User",
				"email": self.email,
				"first_name": "ZZ Signed Up",
				"send_welcome_email": 0,
				"user_type": "Website User",
				"roles": [{"role": "Customer"}],
			}
		).insert(ignore_permissions=True)

		self.assertEqual(get_party(self.email).name, established)

	# -- the order the two records are written in -------------------------------------------------

	def test_a_site_that_requires_an_email_on_a_new_customer_still_gets_its_shoppers(self):
		"""neoffice_theme refuses a new customer without an email, and steps aside for ignore_mandatory: the
		shop writes the customer first and its contact, which carries the email, right after."""
		original = Customer.validate

		def require_an_email(customer):
			original(customer)
			if customer.is_new() and not customer.flags.ignore_mandatory and not customer.email_id:
				frappe.throw("A customer needs an email address")

		with patch.object(Customer, "validate", require_an_email):
			guest = get_guest_party(self.email)[0]
			account = self.account_customer()

		self.assertNotEqual(guest, account)
