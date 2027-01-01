# //// Neoffice — added file (no upstream equivalent). The name typed for a delivery stays on it; the account keeps its own.
"""The buyer's own requests, signed in or not, then what the merchant, the parcel, the e-mails and the buyer's page read."""

from unittest.mock import patch

import frappe
from frappe.utils import nowdate

from commera.api.admin.orders import get_order
from commera.customers.sign_in import get_placeholder_first_name
from commera.emails.notifications import get_order_addresses
from commera.orders.packages import build_label_order_context
from commera.orders.print_views import get_billed_addresses, get_packing_slip_view
from commera.orders.shopper_view.order_detail import build_order_detail_view
from commera.sdk import cart as cart_sdk
from commera.sdk import checkout
from commera.shipping.swiss_post import get_parcel_recipient, get_recipient
from commera.shipping.utils import get_address_payload
from commera.tests import test_offline_payments, test_sdk_checkout

OWN = {**test_sdk_checkout.BILLING_ADDRESS, "first_name": "Marie", "last_name": "Rochat"}
GIFT = {**OWN, "address_line1": "2 Gift Street", "phone": "+966500000002", "first_name": "Lou"}
GIFT["last_name"] = "Berger"


class TestTheNameTyped(test_sdk_checkout.TestSdkCheckout):
	"""The buyer of upstream's checkout tests, without playing them again."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		# Frappe skips the class setup, rollback included, when TestSdkCheckout ran first.
		cls.addClassCleanup(frappe.db.rollback)

	def setUp(self):
		super().setUp()
		self.name_the_account("Marie", "Rochat")
		self.fill_cart()

	def name_the_account(self, first_name, last_name):
		full_name = f"{first_name} {last_name}".strip()
		user = {"first_name": first_name, "last_name": last_name, "full_name": full_name}
		frappe.db.set_value("User", self.shopper, user)
		getattr(frappe.local, "fullnames", {}).pop(self.shopper, None)

	def send_to(self, billing: dict, shipping: dict | None = None):
		"""The cart after the address step, with the two titles."""
		frappe.set_user(self.shopper)
		name = checkout.set_addresses(billing, shipping)["cart"]
		cart = frappe.get_doc("Quotation", name)
		self.assertTrue(cart.customer_address and cart.shipping_address_name)
		return cart

	def read_title(self, address: str) -> str:
		return frappe.db.get_value("Address", address, "address_title")

	def read_account(self, cart) -> list:
		return [
			frappe.db.get_value("User", self.shopper, ["first_name", "last_name", "phone", "mobile_no"]),
			frappe.db.get_value("Customer", cart.party_name, ["customer_name", "mobile_no"]),
			frappe.db.get_value("Contact", cart.contact_person, ["first_name", "last_name", "phone"]),
			frappe.get_all("Contact Phone", {"parent": cart.contact_person}, pluck="phone", order_by="phone"),
		]

	def test_a_gift_keeps_its_name_and_the_account_its_own(self):
		before = self.read_account(self.send_to(OWN))

		cart = self.send_to(OWN, GIFT)

		self.assertEqual(self.read_title(cart.shipping_address_name), "Lou Berger")
		self.assertEqual(self.read_title(cart.customer_address), f"Shop Billing Address - {cart.party_name}")
		self.assertEqual(self.read_account(cart), before)
		self.assertEqual(cart.customer_name, "Marie Rochat")

	def test_the_checkout_says_who_receives_it(self):
		frappe.set_user(self.shopper)
		for sent_to, name in ((None, "Marie Rochat"), (GIFT, "Lou Berger")):
			state = checkout.set_addresses(OWN, sent_to)
			self.assertEqual(state["shipping_address"]["lines"][0], name)
			self.assertNotIn(name, state["billing_address"]["lines"])

	def test_one_address_for_both_keeps_the_name_typed(self):
		cart = self.send_to(GIFT)

		self.assertEqual(cart.shipping_address_name, cart.customer_address)
		self.assertEqual(self.read_title(cart.customer_address), "Lou Berger")
		self.assertEqual(cart.customer_name, "Marie Rochat")

	def test_an_account_still_named_after_its_email_takes_the_billing_name_alone(self):
		placeholder = get_placeholder_first_name(self.shopper)
		self.name_the_account(placeholder, "")
		# A worker follows the renamed account afterwards; a test runs it at once, on the contact being saved.
		self.enterContext(patch("frappe.core.doctype.user.user.create_contact"))

		cart = self.send_to(OWN, GIFT)

		self.assertEqual(frappe.db.get_value("Customer", cart.party_name, "customer_name"), "Marie Rochat")
		self.assertEqual(self.read_title(cart.customer_address), f"Shop Billing Address - {cart.party_name}")
		self.assertEqual(self.read_title(cart.shipping_address_name), "Lou Berger")

	def test_an_account_named_with_a_capital_is_not_named_after_its_email(self):
		"""Lou, of lou@…, who gave no family name: nothing is renamed, and the parcel is for the name typed."""
		self.name_the_account(get_placeholder_first_name(self.shopper).upper(), "")

		cart = self.send_to(OWN)

		self.assertEqual(self.read_title(cart.shipping_address_name), "Marie Rochat")

	def test_a_buyer_renamed_since_reads_the_new_name(self):
		"""The profile changes the user alone: the customer keeps the old name, which the parcel would carry."""
		customer = self.send_to(OWN).party_name
		self.name_the_account("Marie", "Dupont")

		cart = self.send_to({**OWN, "last_name": "Dupont"})

		self.assertEqual(frappe.db.get_value("Customer", customer, "customer_name"), "Marie Rochat")
		self.assertEqual(self.read_title(cart.shipping_address_name), "Marie Dupont")

	def test_a_name_of_one_word_is_kept(self):
		"""The shop's page asks for a first name; the API and other themes may not."""
		cart = self.send_to(OWN, {**GIFT, "first_name": ""})

		self.assertEqual(self.read_title(cart.shipping_address_name), "Berger")

	def test_an_unnamed_address_is_never_the_one_of_somebody_else(self):
		gift = self.send_to(OWN, GIFT).shipping_address_name

		cart = self.send_to(OWN, {**GIFT, "first_name": "", "last_name": ""})

		self.assertNotEqual(cart.shipping_address_name, gift)

	def test_the_same_street_belongs_to_each_name(self):
		"""Typed again, an address is not filed twice; and nobody takes the one of somebody else at the same street."""
		own_there = {**GIFT, "first_name": "marie", "last_name": " Rochat"}

		gift = self.send_to(OWN, GIFT).shipping_address_name
		again = self.send_to(OWN, GIFT).shipping_address_name
		own = self.send_to(OWN, own_there).shipping_address_name
		own_again = self.send_to(OWN, own_there).shipping_address_name
		gift_once_more = self.send_to(OWN, GIFT).shipping_address_name

		self.assertEqual({gift, again, gift_once_more}, {gift})
		self.assertEqual({own, own_again}, {own})
		self.assertNotEqual(own, gift)

	def test_an_address_the_buyer_titled_with_their_name_is_theirs(self):
		cart = self.send_to(OWN)
		frappe.db.set_value("Address", cart.customer_address, "address_title", "Marie Rochat")

		self.assertEqual(self.send_to(OWN).customer_address, cart.customer_address)

	def test_a_name_written_shorter_is_kept_and_its_phone_too(self):
		self.name_the_account("Marie Claire", "Rochat")

		cart = self.send_to(OWN, GIFT)

		self.assertEqual(self.read_title(cart.customer_address), "Marie Rochat")
		phones = frappe.get_all("Contact Phone", {"parent": cart.contact_person}, pluck="phone")
		self.assertEqual(phones, [OWN["phone"]])

	def test_a_company_is_named_before_the_person(self):
		cart = self.send_to(OWN)
		company = {"customer_name": "Garage du Lac SA", "customer_type": "Company"}
		frappe.db.set_value("Customer", cart.party_name, company)

		cart = self.send_to(OWN, GIFT)

		self.assertEqual(self.read_title(cart.shipping_address_name), "Garage du Lac SA, Lou Berger")

	def test_the_browser_chooses_no_title(self):
		unnamed = {**GIFT, "first_name": "", "last_name": "", "address_title": "Somebody"}

		cart = self.send_to(OWN, unnamed)

		self.assertEqual(
			self.read_title(cart.shipping_address_name), f"Shop Shipping Address - {cart.party_name}"
		)

	def test_a_visitor_who_ordered_before_sends_a_gift(self):
		self.allow_guest_checkout()
		email = f"zz-guest-{frappe.generate_hash(length=8)}@example.com"
		carts = []
		for shipping in (None, GIFT):
			self.send_cart_token(frappe.generate_hash(length=32))
			frappe.set_user("Guest")
			cart_sdk.add_lines([{"item_code": self.item, "qty": 1}])
			name = checkout.set_addresses(OWN, shipping, email=email)["cart"]
			carts.append(frappe.get_doc("Quotation", name))

		first, second = carts
		self.assertEqual(first.party_name, second.party_name)
		self.assertEqual(second.customer_name, "Marie Rochat")
		self.assertEqual(self.read_title(second.shipping_address_name), "Lou Berger")


for name in dir(test_sdk_checkout.TestSdkCheckout):
	if name.startswith("test_"):
		setattr(TestTheNameTyped, name, None)


class TestTheOrderSentToSomebodyElse(test_offline_payments.OfflineCase):
	def order_for(self, title: str):
		address = self.quotation.reload().shipping_address_name
		frappe.db.set_value("Address", address, {"address_title": title, "phone": "+41790000002"})
		_result, order = self.check_out()
		return order

	def read_page(self, order) -> tuple:
		page = get_order(order.name)
		return page["recipient"], page["recipient_phone"]

	def read_label(self, order) -> tuple:
		"""What the shop's own label prints, and what tells an old one from the parcel of today."""
		nothing = dict.fromkeys(("company_name", "company_address", "shipping_address", "phone"))
		label = build_label_order_context(order, [], [], 0, **nothing)
		return label["recipient"], label["recipient_phone"]

	def test_everybody_reads_the_name(self):
		order = self.order_for("Lou Berger")

		self.assertEqual(self.read_page(order), ("Lou Berger", "+41790000002"))
		self.assertEqual(self.read_label(order), ("Lou Berger", "+41790000002"))
		addresses = get_order_addresses(order)
		self.assertEqual((addresses["shipping"] or addresses["billing"])["name"], "Lou Berger")
		parcel = get_address_payload(order.shipping_address_name, order.customer_name)
		self.assertEqual(get_parcel_recipient(parcel), "Lou Berger")
		self.assertEqual(parcel["contact_name"], "Lou Berger", "what every other carrier prints")
		stamp = get_recipient(parcel)
		self.assertEqual((stamp["recipient_company"], stamp["recipient_name"]), ("", "Lou Berger"))
		with self.set_user(self.shopper):
			self.assertEqual(build_order_detail_view(order.name)["recipient_name"], "Lou Berger")

	def read_carriers(self, order) -> tuple:
		"""The two lines of a stamp, the one of a parcel's label, and what the other carriers are given."""
		parcel = get_address_payload(order.shipping_address_name, order.customer_name)
		stamp = get_recipient(parcel)
		lines = (stamp["recipient_company"], stamp["recipient_name"])
		return lines, get_parcel_recipient(parcel), (parcel["company_name"], parcel["contact_name"])

	def test_a_carrier_reads_the_company_and_the_person(self):
		"""A stamp cuts a name at 35 characters: with the company on the same line, the person was lost."""
		company = "Boulangerie Müller Sàrl"
		order = self.order_for("Lou Berger")
		frappe.db.set_value(
			"Customer", order.customer, {"customer_name": company, "customer_type": "Company"}
		)
		order.customer_name = company
		for title, person in ((f"{company}, Lou Berger", "Lou Berger"), ("Dépôt", "Dépôt")):
			with self.subTest(title):
				frappe.db.set_value("Address", order.shipping_address_name, "address_title", title)
				both = f"{company}, {person}"

				self.assertEqual(self.read_carriers(order), ((company, person), both, (company, both)))

		renamed = {"customer_name": "Boulangerie Müller & Fils", "customer_type": "Partnership"}
		frappe.db.set_value("Customer", order.customer, renamed)
		self.assertEqual(self.read_carriers(order), ((company, person), both, (company, both)), "as ordered")

	def test_a_company_alone_is_written_once(self):
		order = self.order_for("Garage du Lac SA")
		frappe.db.set_value(
			"Customer", order.customer, {"customer_name": "Garage du Lac SA", "customer_type": "Company"}
		)
		order.customer_name = "Garage du Lac SA"

		one = "Garage du Lac SA"
		self.assertEqual(self.read_carriers(order), (("", one), one, (None, one)))

	def test_the_packing_slip_calls_the_person_it_names(self):
		order = self.order_for("Lou Berger")
		# A delivery note has these two, and the rest as the order has it.
		order.posting_date, order.contact_mobile = nowdate(), "+41790000001"

		slip = get_packing_slip_view(order)["doc"]

		self.assertEqual((slip["shipping"]["name"], slip["contact_mobile"]), ("Lou Berger", "+41790000002"))

	def test_the_invoice_still_bills_the_customer(self):
		order = self.order_for("Lou Berger")
		order.customer_address = order.shipping_address_name

		addresses = get_billed_addresses(order)

		self.assertEqual(addresses["billing"]["name"], order.customer_name)
		self.assertEqual(addresses["shipping"]["name"], "Lou Berger")
		self.assertEqual(addresses["billing"]["lines"], addresses["shipping"]["lines"])

	def test_an_address_titled_with_the_customers_number_names_nobody(self):
		"""Added in the ERP without a title, an address takes the id of its customer."""
		order = self.order_for(self.customer)
		frappe.db.set_value("Customer", self.customer, "customer_name", "ZZ Somebody")
		frappe.db.set_value("Sales Order", order.name, "customer_name", "ZZ Somebody")
		order.reload()

		self.assertEqual(self.read_page(order), (None, None))
		addresses = get_order_addresses(order)
		self.assertEqual((addresses["shipping"] or addresses["billing"])["name"], "ZZ Somebody")
		parcel = get_address_payload(order.shipping_address_name, "ZZ Somebody")
		self.assertEqual(get_parcel_recipient(parcel), "ZZ Somebody")
		with self.set_user(self.shopper):
			self.assertEqual(build_order_detail_view(order.name)["recipient_name"], "ZZ Somebody")

	def test_nobody_reads_the_title_the_checkout_files_an_address_under(self):
		order = self.order_for(f"Shop Shipping Address - {self.customer}")

		self.assertEqual(self.read_page(order), (None, None))
		self.assertEqual(self.read_label(order), (None, None))
		addresses = get_order_addresses(order)
		self.assertEqual((addresses["shipping"] or addresses["billing"])["name"], order.customer_name)
		with self.set_user(self.shopper):
			self.assertEqual(build_order_detail_view(order.name)["recipient_name"], order.customer_name)
