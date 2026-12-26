# //// Neoffice — added file (no upstream equivalent)
"""What the page of the cart and its window say. A line taken out in another tab stayed under « Cart line e57eic3j1e was not
found. », and the window called « Subtotal » the rounded total. Their scripts: packages/storefront/test/starter-cart.test.js."""

import re

from frappe.tests import IntegrationTestCase

import commera.sdk as sdk
from commera.shop_themes.render import render_themed_template


class TestTheCartAndItsWindow(IntegrationTestCase):
	def render_cart(self, in_drawer: bool) -> str:
		template = '{% include "components/cart_contents.html" %}'
		return render_themed_template(template, {"commera": sdk, "in_drawer": in_drawer})

	def test_a_line_that_is_gone_is_said_above_the_lines_even_when_none_is_left(self):
		for in_drawer in (False, True):
			with self.subTest(in_drawer=in_drawer):
				html = self.render_cart(in_drawer)
				notice = re.search(
					r"<template x-if=\"cart_line_gone\(\$store\.cart\)\"><p [^>]*>([^<]*)</p>", html
				)
				self.assertTrue(notice)
				self.assertIn('role="status"', notice.group())
				self.assertEqual(notice[1], "This item had already been removed.")
				# Outside the list, which an empty cart hides.
				self.assertLess(notice.start(), html.index('<ul x-show="$store.cart.count"'))

	def test_the_window_shows_the_subtotal_of_the_page_and_what_is_taken_off(self):
		drawer, page = self.render_cart(True), self.render_cart(False)

		self.assertIn('x-html="$store.cart.money(cart_subtotal($store.cart.cart))"', drawer)
		self.assertNotIn("$store.cart.cart?.total)", drawer)
		self.assertIn("in $store.cart.cart?.discounts ?? []", drawer)
		self.assertIn("$store.cart.signed_money(-discount.amount)", drawer)
		# The cart page has its own summary beside the lines.
		self.assertNotIn("cart_subtotal(", page)
