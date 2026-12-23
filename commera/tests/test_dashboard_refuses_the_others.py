# //// Neoffice — added file (no upstream equivalent)
"""The merchant's dashboard (/commera) is for the shop's own people: a Commera User alone, a customer of the portal and a
visitor read none of its lists and write none of its records, and a discount they try to delete or change survives.

Seen on osiris on 20.12.2026 after the second whole merge of the upstream: every list and write answered 403 for the three,
`delete_discount` answered a ValidationError for an unknown name before any permission check (the test uses a real one)."""

import contextlib

import frappe
from frappe.core.doctype.user_permission.test_user_permission import create_user

from commera.api.admin import catalog, customers, discounts, inventory, orders
from commera.roles import COMMERA_ADMIN
from commera.tests.test_discount_codes import DiscountCodeTestCase, as_role

try:
	import frappe.tests.roles  # noqa: F401  (the personas of our fork)

	HAS_PERSONAS = True
except ImportError:  # upstream Frappe: no personas, so the lane has no portal customer to play
	HAS_PERSONAS = False

COMMERA_USER_ALONE = "dashboard-refuses-commera-user@example.com"
SHOP_OWNER = "dashboard-refuses-shop-owner@example.com"
LISTS = (
	("orders", lambda: orders.get_orders()),
	("customers", lambda: customers.get_customers()),
	("discounts", lambda: discounts.get_discounts()),
	("inventory", lambda: inventory.get_inventory()),
)


@contextlib.contextmanager
def acting_as(user: str):
	"""Act as `user`. Where Frappe has no personas (CI on upstream Frappe 16) `as_role` does nothing and the test
	would run as Administrator, whom no check refuses: the session user is then switched by hand."""
	if HAS_PERSONAS:
		with as_role(user):
			yield
		return
	previous = frappe.session.user
	frappe.set_user(user)
	try:
		yield
	finally:
		frappe.set_user(previous)


class TestTheDashboardRefusesTheOthers(DiscountCodeTestCase):
	def setUp(self):
		super().setUp()
		create_user(COMMERA_USER_ALONE, "Commera User")
		create_user(SHOP_OWNER, COMMERA_ADMIN)
		for user in (COMMERA_USER_ALONE, SHOP_OWNER):
			frappe.clear_cache(user=user)
		# the scenery: a shop discount, made by the shop's own screen method
		self.discount = discounts.save_discount(
			{
				"method": "Code",
				"discount_type": "Amount Off Order",
				"value_type": "Percentage",
				"value": 5,
				"code": f"zz{frappe.generate_hash(length=6)}",
			}
		)
		frappe.db.commit()
		self.addCleanup(self.drop_discount)

	def drop_discount(self):
		frappe.set_user("Administrator")
		if frappe.db.exists("Pricing Rule", self.discount["name"]):
			discounts.delete_discount(self.discount["name"])
			frappe.db.commit()

	def players(self):
		players = [
			("a Commera User alone", lambda: acting_as(COMMERA_USER_ALONE)),
			("a visitor", lambda: acting_as("Guest")),
		]
		if HAS_PERSONAS:
			players.insert(
				1,
				("a customer of the portal", lambda: as_role("portal_customer", customer=self.customer.name)),
			)
		return players

	def test_the_four_lists_are_refused(self):
		for who, act in self.players():
			for name, read in LISTS:
				with self.subTest(who=who, list=name), act():
					with self.assertRaises(frappe.PermissionError):
						read()

	def test_a_discount_they_try_to_change_or_delete_survives(self):
		name = self.discount["name"]
		for who, act in self.players():
			with self.subTest(who=who), act():
				with self.assertRaises(frappe.PermissionError):
					discounts.delete_discount(name)
				with self.assertRaises(frappe.PermissionError):
					discounts.save_discount({**self.discount, "value": 99})
				with self.assertRaises(frappe.PermissionError):
					discounts.get_discount(name)
				with self.assertRaises(frappe.PermissionError):
					catalog.set_restock_level(item_template=self.shirt, level=99)
		frappe.set_user("Administrator")
		self.assertEqual(frappe.db.get_value("Pricing Rule", name, "discount_percentage"), 5)

	def test_the_shop_owner_reads_the_lists_and_changes_a_discount(self):
		"""The positive control: the same calls succeed for the shop's own owner, so the refusals above come from the
		permissions and not from a method that refuses everyone."""
		name = self.discount["name"]
		with acting_as(SHOP_OWNER):
			for list_name, read in LISTS:
				with self.subTest(list=list_name):
					self.assertIsNotNone(read())
			saved = discounts.save_discount({**self.discount, "value": 7})
			self.assertEqual(saved["value"], 7)
			self.assertEqual(discounts.get_discount(name)["name"], name)
