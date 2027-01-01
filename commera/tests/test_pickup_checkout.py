# //// Neoffice — added file (no upstream equivalent). A buyer collects the order, says who comes for it, and pays in store.
"""The buyer's own requests, signed in or not; the shop's settings are prepared as Administrator."""

import frappe

from commera.api.admin.payments import save_payment_integration
from commera.api.admin.settings import save_pickup_address, save_warehouse_pickup
from commera.api.storefront import checkout as checkout_api
from commera.checkout.payments import open_checkout, resolve_checkout_payment
from commera.commera_b2b.offline import PICKUP
from commera.customers.sign_in import get_placeholder_first_name
from commera.neo_core import get_or_create_user_contact
from commera.sdk import checkout
from commera.tests import test_offline_payments, test_sdk_checkout

COLLECTOR = {"first_name": "Lou", "last_name": "Berger", "phone": "079 555 01 23"}
KEPT = ["custom_is_store_pickup", "custom_store", "commera_pickup_person", "commera_pickup_phone"]


class TestTheBuyerCollects(test_sdk_checkout.TestSdkCheckout):
	"""The buyer and the place of upstream's checkout tests, without playing them again."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		# Frappe skips the class setup, rollback included, when TestSdkCheckout ran first.
		cls.addClassCleanup(frappe.db.rollback)

	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.clear_cache)
		save_payment_integration("pay_at_pickup", 1, {})
		self.set_store_pickup(1)
		self.place = self.create_pickup_warehouse()

	def offered(self) -> list[str]:
		return [method["id"] for method in checkout.list_payment_methods()]

	def read_cart(self) -> dict:
		cart = checkout.get()["cart"]
		return frappe.db.get_value("Quotation", cart, KEPT, as_dict=True)

	def test_paying_in_store_is_offered_once_a_place_is_chosen(self):
		self.fill_cart()
		with self.set_user(self.shopper):
			self.assertNotIn(PICKUP, self.offered())

			checkout_api.set_store_pickup(self.place)
			method = next(row for row in checkout.list_payment_methods() if row["id"] == PICKUP)
			self.assertTrue(method["is_paid_later"])

			checkout.set_addresses(test_sdk_checkout.BILLING_ADDRESS)
			self.assertNotIn(PICKUP, self.offered())

	def test_a_shop_that_does_not_want_it_never_offers_it(self):
		save_payment_integration("pay_at_pickup", 0, {})
		self.fill_cart()

		with self.set_user(self.shopper):
			checkout_api.set_store_pickup(self.place)
			self.assertNotIn(PICKUP, self.offered())

	def test_the_cart_keeps_who_comes_until_it_is_delivered_after_all(self):
		self.fill_cart()

		with self.set_user(self.shopper):
			state = checkout_api.set_store_pickup(self.place, collector=COLLECTOR)
			self.assertEqual(state["collector"], {"name": "Lou Berger", "phone": COLLECTOR["phone"]})
			self.assertEqual(self.read_cart().commera_pickup_person, "Lou Berger")

			checkout_api.set_store_pickup(self.place)
			self.assertEqual(self.read_cart().commera_pickup_person, "Lou Berger")

			checkout.set_addresses(test_sdk_checkout.BILLING_ADDRESS)
			self.assertFalse(self.read_cart().commera_pickup_person)

	def test_somebody_else_coming_does_not_change_the_buyers_account(self):
		"""Even an account still named after its e-mail, which the name on a billing address would replace."""
		self.fill_cart()
		with self.set_user(self.shopper):
			checkout_api.set_store_pickup(self.place)
			cart = checkout.get()["cart"]
		customer = frappe.db.get_value("Quotation", cart, "party_name")
		contact = get_or_create_user_contact(self.shopper, customer)
		name = get_placeholder_first_name(self.shopper)
		for doctype, record in (("User", self.shopper), ("Contact", contact)):
			frappe.db.set_value(doctype, record, {"first_name": name, "last_name": ""})
		frappe.db.set_value("Customer", customer, "customer_name", name)

		def read_account():
			return [
				frappe.db.get_value("User", self.shopper, ["first_name", "last_name"]),
				frappe.db.get_value("Contact", contact, ["first_name", "last_name", "phone", "mobile_no"]),
				frappe.db.get_value("Customer", customer, "customer_name"),
				frappe.get_all("Contact Phone", {"parent": contact}, pluck="phone"),
			]

		before = read_account()
		with self.set_user(self.shopper):
			checkout_api.set_store_pickup(self.place, collector=COLLECTOR)

		self.assertEqual(self.read_cart().commera_pickup_person, "Lou Berger")
		self.assertEqual(read_account(), before)

	def test_a_place_says_when_it_is_ready_and_what_to_know(self):
		frappe.db.set_value(
			"Warehouse",
			self.place,
			{"commera_pickup_delay": 120, "commera_pickup_instructions": "Ring at the back."},
		)

		place = next(row for row in checkout.list_pickup_locations() if row["id"] == self.place)

		self.assertEqual(place["instructions"], "Ring at the back.")
		self.assertTrue(place["promise"]["text"])


for name in dir(test_sdk_checkout.TestSdkCheckout):
	if name.startswith("test_"):
		setattr(TestTheBuyerCollects, name, None)


class TestAnOrderToPayInStore(test_offline_payments.OfflineCase):
	def set_store_pickup(self, enabled):
		frappe.db.set_single_value("Commera Settings", "store_pickup_enabled", enabled)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def collect_the_cart(self) -> str:
		before = frappe.db.get_single_value("Commera Settings", "store_pickup_enabled")
		self.addCleanup(self.set_store_pickup, before)
		self.set_store_pickup(1)
		place = frappe.db.get_value("Warehouse", {"is_group": 0, "disabled": 0}, "name")
		save_warehouse_pickup(place, 1)
		country = frappe.get_cached_value(
			"Company", frappe.db.get_value("Warehouse", place, "company"), "country"
		)
		save_pickup_address(
			place, {"address_line1": "1 Pickup Street", "city": "Lausanne", "country": country}
		)
		save_payment_integration("pay_at_pickup", 1, {})
		self.quotation.db_set(
			{
				"custom_is_store_pickup": 1,
				"custom_store": place,
				"commera_pickup_person": "Lou Berger",
				"commera_pickup_phone": COLLECTOR["phone"],
			}
		)
		self.quotation.reload()
		return place

	def test_the_order_is_placed_unpaid_and_is_not_waiting_for_a_payment(self):
		place = self.collect_the_cart()
		self.assertIn(PICKUP, self.offered())

		_result, order = self.check_out(PICKUP)

		self.assertEqual((order.docstatus, order.custom_ecommerce_payment_mode), (1, PICKUP))
		self.assertEqual([order.get(field) for field in KEPT], [1, place, "Lou Berger", COLLECTOR["phone"]])
		self.assertFalse(frappe.get_all("Payment Entry Reference", {"reference_name": order.name}))

	def test_a_delivered_order_is_never_paid_in_store(self):
		save_payment_integration("pay_at_pickup", 1, {})
		self.assertNotIn(PICKUP, self.offered())
		frappe.set_user(self.shopper)

		with self.assertRaises(frappe.ValidationError):
			open_checkout(frappe.get_doc("Quotation", self.quotation.name), PICKUP)

	def test_a_cart_delivered_after_all_is_not_ordered_as_paid_in_store(self):
		self.collect_the_cart()
		frappe.set_user(self.shopper)
		open_checkout(frappe.get_doc("Quotation", self.quotation.name), PICKUP)
		self.quotation.db_set({"custom_is_store_pickup": 0, "custom_store": None})

		with self.assertRaisesRegex(frappe.ValidationError, "not available for your order"):
			resolve_checkout_payment(self.quotation.name, PICKUP)

		self.assertFalse(self.submitted_sales_orders(self.quotation.name))
