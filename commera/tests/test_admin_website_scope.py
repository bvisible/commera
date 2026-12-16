# //// Neoffice — added file (no upstream equivalent)
# The back office counts and lists what is the website's; stock analysis counts every sale of the ERP.

import frappe
from frappe.tests import IntegrationTestCase
from frappe.utils.data import add_days, getdate

from commera.api.admin.analytics import get_item_sales_window_and_lifetime
from commera.api.admin.customers import get_customers
from commera.api.admin.orders import get_orders, get_overview
from commera.compat import make_delivery_note, make_sales_invoice
from commera.sdk import STORE_ORDER_TYPE
from commera.tests.test_admin_orders import make_test_sales_order


def get_home_stats() -> dict:
	return {stat["key"]: stat for stat in get_overview()["stats"]}


class TestOrdersScreenIsTheWebsite(IntegrationTestCase):  # role-check: ok only the reading is tested
	"""An order taken at the desk or the till belongs to the ERP, not to the shop's screens."""

	def list_of(self, sales_order) -> list:
		page = get_orders(conditions=[["customer", "=", sales_order.customer]])
		return [row["name"] for row in page["orders"]]

	def test_a_website_order_is_listed(self):
		sales_order = make_test_sales_order(order_type=STORE_ORDER_TYPE)
		self.assertEqual(self.list_of(sales_order), [sales_order.name])

	def test_a_desk_order_is_not_listed(self):
		self.assertEqual(self.list_of(make_test_sales_order()), [])

	def test_a_desk_order_is_in_no_tab_count(self):
		before = get_orders()

		make_test_sales_order()
		make_test_sales_order(submit=False)

		after = get_orders()
		self.assertEqual(after["total"], before["total"])
		self.assertEqual(after["tab_counts"], before["tab_counts"])

	def test_a_desk_order_is_not_waiting_to_ship_on_home(self):
		before = get_home_stats()["to_fulfil"]["value"]

		make_test_sales_order()

		self.assertEqual(get_home_stats()["to_fulfil"]["value"], before)

	def test_home_recent_orders_are_the_website_s(self):
		web_order = make_test_sales_order(order_type=STORE_ORDER_TYPE)
		desk_order = make_test_sales_order()

		recent = [row["name"] for row in get_overview()["recent_orders"]]

		self.assertIn(web_order.name, recent)
		self.assertNotIn(desk_order.name, recent)

	def test_home_figures_say_they_are_the_website_s(self):
		frappe.local.lang = "en"

		labels = {key: stat["label"] for key, stat in get_home_stats().items()}

		self.assertEqual(
			labels,
			{
				"revenue": "Website revenue",
				"orders": "Website orders",
				"to_fulfil": "Website orders to ship",
				"products_live": "Website products live",
			},
		)


class TestStockReportCountsEverySale(IntegrationTestCase):  # role-check: ok only the reading is tested
	"""An item sold at the till or on a desk order is not dead stock."""

	def sales_of(self, item_code) -> tuple:
		today = getdate()
		window, lifetime = get_item_sales_window_and_lifetime(add_days(today, -29), today, [item_code])
		return (
			window.get(item_code, {}).get("units", 0),
			lifetime.get(item_code, {}).get("last_sold"),
		)

	def make_item_and_customer(self) -> tuple:
		"""A desk order in draft gives a new item and customer without being a sale."""
		sales_order = make_test_sales_order(submit=False)
		return sales_order.items[0].item_code, sales_order.customer

	def make_document(self, doctype, item_code, customer, qty=3, **fields):
		document = frappe.new_doc(doctype)
		document.update(
			{
				"customer": customer,
				"company": "Lifestyle Demo",
				"currency": "INR",
				"conversion_rate": 1,
				"items": [{"item_code": item_code, "qty": qty, "rate": 100}],
				**fields,
			}
		)
		document.flags.ignore_permissions = True
		document.insert()
		document.submit()
		return document

	def test_a_draft_desk_order_is_not_a_sale(self):
		item_code, _customer = self.make_item_and_customer()
		self.assertEqual(self.sales_of(item_code), (0, None))

	def test_a_confirmed_desk_order_is_a_sale(self):
		sales_order = make_test_sales_order()
		self.assertEqual(self.sales_of(sales_order.items[0].item_code), (2, getdate()))

	def test_an_invoice_without_an_order_is_a_sale(self):
		item_code, customer = self.make_item_and_customer()

		self.make_document("Sales Invoice", item_code, customer)

		self.assertEqual(self.sales_of(item_code), (3, getdate()))

	def test_a_delivery_without_an_order_is_a_sale(self):
		item_code, customer = self.make_item_and_customer()

		self.make_document("Delivery Note", item_code, customer)

		self.assertEqual(self.sales_of(item_code), (3, getdate()))

	def test_a_till_invoice_not_yet_consolidated_is_a_sale(self):
		# A POS Invoice needs a till session to be submitted: only its rows matter to the report.
		item_code, customer = self.make_item_and_customer()
		invoice = frappe.new_doc("POS Invoice")
		invoice.update({"name": f"ZZ-TILL-{frappe.generate_hash(length=8)}", "customer": customer})
		invoice.update({"posting_date": getdate(), "docstatus": 1})
		invoice.db_insert()
		line = frappe.new_doc("POS Invoice Item")
		line.update({"name": frappe.generate_hash(length=10), "parent": invoice.name})
		line.update({"parenttype": "POS Invoice", "parentfield": "items", "idx": 1})
		line.update({"item_code": item_code, "qty": 4, "stock_qty": 4, "docstatus": 1})
		line.db_insert()

		self.assertEqual(self.sales_of(item_code), (4, getdate()))

	def test_an_order_delivered_and_invoiced_is_one_sale(self):
		sales_order = make_test_sales_order(order_type=STORE_ORDER_TYPE)
		delivery_note = make_delivery_note(sales_order.name)
		delivery_note.flags.ignore_permissions = True
		delivery_note.insert()
		delivery_note.submit()
		invoice = make_sales_invoice(sales_order.name, ignore_permissions=True)
		invoice.flags.ignore_permissions = True
		invoice.insert()
		invoice.submit()

		self.assertEqual(self.sales_of(sales_order.items[0].item_code), (2, getdate()))

	def test_a_cancelled_order_is_not_a_sale(self):
		sales_order = make_test_sales_order()
		sales_order.cancel()
		self.assertEqual(self.sales_of(sales_order.items[0].item_code), (0, None))

	def test_a_draft_website_order_is_still_a_sale(self):
		sales_order = make_test_sales_order(order_type=STORE_ORDER_TYPE, submit=False)
		self.assertEqual(self.sales_of(sales_order.items[0].item_code), (2, getdate()))


class TestCustomersScreenIsTheWebsite(IntegrationTestCase):  # role-check: ok only the reading is tested
	"""A customer of the ERP who never used the website stays in the ERP."""

	def make_customer(self) -> str:
		customer = frappe.new_doc("Customer")
		customer.update({"customer_name": f"ZZ Scope {frappe.generate_hash(length=8)}"})
		customer.insert(ignore_permissions=True)
		return customer.name

	def give_an_account(self, customer: str) -> None:
		user = frappe.new_doc("User")
		user.update({"email": f"zz-scope-{frappe.generate_hash(length=8)}@example.com", "first_name": "ZZ"})
		user.update({"send_welcome_email": 0, "user_type": "Website User"})
		user.insert(ignore_permissions=True)
		record = frappe.get_doc("Customer", customer)
		record.append("portal_users", {"user": user.name})
		record.save(ignore_permissions=True)

	def listed(self, customer: str) -> bool:
		return [row["id"] for row in get_customers(search=customer)["customers"]] == [customer]

	def test_a_customer_with_a_website_order_is_listed(self):
		sales_order = make_test_sales_order(order_type=STORE_ORDER_TYPE)
		self.assertTrue(self.listed(sales_order.customer))

	def test_a_customer_with_an_account_and_no_order_is_listed(self):
		customer = self.make_customer()
		self.give_an_account(customer)
		self.assertTrue(self.listed(customer))

	def test_a_customer_of_the_erp_alone_is_not_listed(self):
		self.assertFalse(self.listed(self.make_customer()))

	def test_a_desk_order_does_not_make_a_website_customer(self):
		self.assertFalse(self.listed(make_test_sales_order().customer))

	def test_the_search_still_narrows_the_list(self):
		self.give_an_account(self.make_customer())
		sales_order = make_test_sales_order(order_type=STORE_ORDER_TYPE)

		self.assertTrue(self.listed(sales_order.customer))
		self.assertFalse(self.listed(self.make_customer()))

	def test_the_counts_are_the_website_s_too(self):
		before = get_customers()
		self.make_customer()
		make_test_sales_order()
		after = get_customers()

		self.assertEqual(after["total"], before["total"])
		self.assertEqual(after["tab_counts"], before["tab_counts"])

		self.give_an_account(self.make_customer())

		self.assertEqual(get_customers()["total"], before["total"] + 1)
		self.assertEqual(get_customers()["tab_counts"]["no_orders"], before["tab_counts"]["no_orders"] + 1)
