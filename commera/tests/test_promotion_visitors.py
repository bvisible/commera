# //// Neoffice — added file (no upstream equivalent)
"""The Pricing Rules a visitor gets (`commera_promotion_rules`), as the people of the shop meet them: a visitor with
no account, a customer of the portal. The list is public, so both read the same thing, and neither reads a rule."""

import json
import unittest

import frappe

from commera.api.storefront.products import get_products
from commera.tests.test_promotion import PromotionCase, render_card
from commera.tests.webshop_catalog_support import keys_on

try:
	from frappe.tests.roles import as_role
except ImportError:  # upstream Frappe, which the second CI lane runs, has no personas
	as_role = None

SECRET_TITLE = "ZZ Promotion private title"
SECRET_PERCENT = 17.25


class TestPromotionVisitors(PromotionCase):
	def setUp(self):
		super().setUp()
		self.rule = self.make_rule(
			[self.second_size], title=SECRET_TITLE, discount_percentage=SECRET_PERCENT, min_qty=10
		)

	def read_as(self, persona):
		"""What the shop list gives this visitor: the pages on sale, the card marks, the API answer as text."""
		with as_role(persona), keys_on("promotion_rules"):
			on_sale = {card["id"]: card.get("promotion") for card in get_products(on_sale=1)["products"]}
			everything = {card["id"]: card.get("promotion") for card in get_products()["products"]}
			text = json.dumps(get_products(on_sale=1), default=str)
		return on_sale, everything, text

	def test_a_customer_of_the_portal_sees_what_a_visitor_sees(self):
		if as_role is None:
			self.skipTest("personas need the Neoffice frappe fork")
		visitor = self.read_as("Guest")
		customer = self.read_as("portal_customer")
		self.assertEqual(visitor[0], {self.second.name: {"min_qty": 10}})
		self.assertEqual(customer[0], visitor[0])
		self.assertEqual(customer[1], visitor[1])

	def test_the_card_and_the_api_carry_the_quantity_and_nothing_of_the_rule(self):
		if as_role is None:
			self.skipTest("personas need the Neoffice frappe fork")
		for persona in ("Guest", "portal_customer"):
			on_sale, _everything, text = self.read_as(persona)
			self.assertEqual(on_sale[self.second.name], {"min_qty": 10})
			for secret in (self.rule.name, SECRET_TITLE, str(SECRET_PERCENT), "Pricing Rule"):
				self.assertNotIn(secret, text, f"{persona} reads `{secret}`")

	def test_nobody_without_a_desk_role_can_list_a_rule(self):
		if as_role is None:
			self.skipTest("personas need the Neoffice frappe fork")
		for persona in ("Guest", "portal_customer"):
			with as_role(persona):
				with self.assertRaises(frappe.PermissionError):
					frappe.get_list("Pricing Rule", fields=["name", "discount_percentage"])
				with self.assertRaises(frappe.PermissionError):
					frappe.get_doc("Pricing Rule", self.rule.name).check_permission("read")

	@unittest.expectedFailure  # remove when the PO files translate "On sale from {0} pieces": today a French shop prints English
	def test_the_quantity_break_pill_is_translated(self):
		frappe.local.lang = "fr"
		html = render_card(self.get_card(self.second))
		self.assertNotIn("On sale", html)
		self.assertIn("10", html)
