# //// Neoffice — added file (no upstream equivalent)
"""Nobody chose cash on delivery in the former shop: its orders were given that mode while Commera waited to be opened, so the
merchant read it on an order paid online, and was offered no Swiss Post label for it."""

from unittest.mock import patch

import frappe
from erpnext.accounts.doctype.payment_entry.payment_entry import get_payment_entry
from erpnext.selling.doctype.quotation.quotation import _make_sales_order
from frappe.utils import add_to_date, set_request, today

from commera.checkout.prices import MARKET_FIELD
from commera.commera_b2b.customizations import VIA_API_FIELD
from commera.orders import labels
from commera.orders.access import set_order_access_key
from commera.orders.payments import describe_payment, describe_payment_method
from commera.tests.test_admin_customers import COMPANY, CURRENCY, make_webshop_order
from commera.tests.test_the_way_back import WayBackCase
from commera.webshop_catalog import migration, takeover

MODE = "custom_ecommerce_payment_mode"


class TestItsOrders(WayBackCase):  # role-check: ok that shop writes them by itself, a job moves it
	def setUp(self):
		super().setUp()
		customer = {"doctype": "Customer", "customer_name": f"ZZ Buyer {frappe.generate_hash(length=6)}"}
		self.customer = frappe.get_doc(customer).insert(ignore_permissions=True, ignore_mandatory=True).name
		address = {
			"doctype": "Address",
			"address_title": "ZZ Buyer",
			"address_type": "Shipping",
			"address_line1": "Rue du Lac 1",
			"city": "Vevey",
			"pincode": "1800",
			"country": "Switzerland",
			"links": [{"link_doctype": "Customer", "link_name": self.customer}],
		}
		self.address = frappe.get_doc(address).insert(ignore_permissions=True, ignore_mandatory=True).name

	def sell_there(self):
		"""Its products are the shop's, and wait to be taken over."""
		self.publish(self.plain, web_item_name="Oak Table")
		before = add_to_date(takeover.get_first_day(), days=-1)
		frappe.db.set_value("Website Item", {"name": ("in", self.own_website_items)}, "creation", before)
		self.assertTrue(takeover.is_serving())

	def order(self, submit=True, **kwargs):
		order = make_webshop_order(self.customer, self.plain, submit=submit, **kwargs)
		order.db_set({"shipping_address_name": self.address, "customer_address": self.address})
		return order

	def pay(self, order):
		entry = get_payment_entry("Sales Order", order.name)
		entry.update({"reference_no": "ZZ-1", "reference_date": today()})
		entry.flags.ignore_permissions = True
		entry.insert()
		entry.submit()

	def read_mode(self, order) -> str | None:
		return frappe.db.get_value("Sales Order", order.name, MODE)

	def is_label_offered(self, order) -> bool:
		with (
			patch.object(labels.swiss_post, "is_installed", return_value=True),
			patch.object(labels, "get_kinds", return_value=["parcel"]),
		):
			return labels.is_offered(frappe.get_doc("Sales Order", order.name))

	def order_a_cart(self, is_a_quote=0):
		"""Through the mapper of ERPNext, as both shops do."""
		cart = frappe.new_doc("Quotation")
		cart.update({"quotation_to": "Customer", "party_name": self.customer, "order_type": "Shopping Cart"})
		cart.update({"company": COMPANY, "currency": CURRENCY, "conversion_rate": 1})
		cart.append("items", {"item_code": self.plain, "qty": 1, "rate": 10})
		cart.insert(ignore_permissions=True)
		cart.flags.ignore_permissions = True
		cart.submit()
		cart.db_set("commera_is_b2b_quote", is_a_quote)
		order = _make_sales_order(cart.name, ignore_permissions=True)
		order.delivery_date = today()
		order.flags.ignore_permissions = True
		order.insert()
		return order

	def test_one_paid_online_and_one_on_invoice(self):
		self.sell_there()
		for paid, state in ((True, "paid"), (False, "pending")):
			with self.subTest(paid=paid):
				order = self.order()
				if paid:
					self.pay(order)
				order.reload()
				self.assertIsNone(describe_payment_method(order.get(MODE)), "no method is named")
				self.assertEqual(describe_payment(order)["key"], state)
				self.assertTrue(self.is_label_offered(order))

	def test_an_order_of_the_desk_and_one_of_this_shop_are_as_before(self):
		self.sell_there()
		of_the_desk = frappe.copy_doc(self.order(submit=False))
		of_the_desk.update({"order_type": "Sales", MODE: None})
		of_the_desk.insert(ignore_permissions=True)
		self.assertEqual(of_the_desk.get(MODE), "COD")
		self.assertEqual(self.order(payment_mode="COD").get(MODE), "COD", "a checkout said it")

		migration.run()
		self.assertFalse(takeover.is_serving())
		self.assertEqual(self.order().get(MODE), "COD")

	def test_a_cart_begun_there_and_ordered_once_this_shop_has_opened(self):
		self.sell_there()
		carts = {}
		for when in ("before", "after"):
			carts[when] = f"ZZ-CART-{when}"
			frappe.get_doc({"doctype": "Quotation", "name": carts[when], "company": "ZZ"}).db_insert()
		migration.run()
		moments = {"before": add_to_date(None, hours=-1), "after": add_to_date(None, hours=1)}
		for when, cart in carts.items():
			frappe.db.set_value("Quotation", cart, "creation", moments[when], update_modified=False)
		for when, mode in (("before", ""), ("after", "COD")):
			with self.subTest(when=when):
				order = frappe.new_doc("Sales Order")
				order.update({"order_type": "Shopping Cart", MODE: None})
				order.append("items", {"item_code": self.plain, "prevdoc_docname": carts[when]})
				order.run_method("before_insert")
				self.assertEqual(order.get(MODE), mode)

	def test_an_order_its_api_for_partners_takes(self):
		"""That API answers until the merchant ticks the one of this shop, whose orders say how they are paid."""
		self.sell_there()
		for is_open in (False, True):
			if is_open:
				migration.run()
			for path, mode in (("/partner/v1/orders", ""), ("/api/method/zz_the_desk", "COD")):
				with self.subTest(is_open=is_open, path=path):
					set_request(method="POST", path=path)
					self.addCleanup(setattr, frappe.local, "request", None)
					order = frappe.new_doc("Sales Order")
					order.update({"order_type": "Sales", MODE: None})
					order.run_method("before_insert")
					self.assertEqual(order.get(MODE), mode)

	def write_the_orders_of_before(self) -> dict:
		"""The mode an order had, written here as it was until now."""
		by_an_email = {"custom_order_access_key_issued_on": add_to_date(None, days=1)}
		orders = {"there, from a cart": self.order_a_cart(), "from a quote": self.order_a_cart(is_a_quote=1)}
		for order in orders.values():
			order.db_set({MODE: "COD", **by_an_email})
		for name in (
			"there",
			"there, written to since",
			"here",
			"here, its link asked for again",
			"here, amended",
			"by the partner API",
			"at the desk",
		):
			order = orders[name] = self.order()
			order.db_set(MODE, "COD")
			if name not in ("there", "here, amended", "at the desk"):
				set_order_access_key(order)
			if name.startswith("here,"):
				order.db_set(MARKET_FIELD, "primary")
		orders["here, its link asked for again"].db_set(by_an_email)
		orders["there, written to since"].db_set(by_an_email)
		orders["by the partner API"].db_set({**by_an_email, VIA_API_FIELD: 1})
		orders["at the desk"].db_set("order_type", "Sales")
		return orders

	def test_the_takeover_takes_it_off_those_already_placed_and_the_way_back_gives_it_back(self):
		self.sell_there()
		orders = self.write_the_orders_of_before()

		migration.run()

		read = {name: self.read_mode(order) for name, order in orders.items()}
		expected = {"there": "", "there, written to since": "", "there, from a cart": ""}
		self.assertEqual(read, {name: expected.get(name, "COD") for name in orders})

		migration.rollback()
		self.assertEqual({self.read_mode(order) for order in orders.values()}, {"COD"})
