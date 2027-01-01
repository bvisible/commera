# //// Neoffice — added file (no upstream equivalent). A cart line that takes a choice which sets its price.
"""Another app offers a choice that prices a line (a course's duration) through three hooks: the page shows it,
a new line must name one, and the quotation prices the line with it. This app never imports that app."""

import os
import unittest
from typing import ClassVar
from unittest.mock import MagicMock, patch

import frappe

import commera
from commera import line_choices
from commera.checkout import prices as cart_prices

PACKAGE = os.path.dirname(commera.__file__)
FIRST, SECOND = "app_one.choices.offer", "app_two.choices.offer"


def read(*path):
	with open(os.path.join(PACKAGE, *path), encoding="utf-8") as source:
		return source.read()


def hooked(**by_hook):
	"""frappe.get_hooks answering these hooks, and nothing for the others."""
	return patch("frappe.get_hooks", side_effect=lambda hook, *args, **kwargs: by_hook.get(hook, []))


def attrs(**functions):
	return patch("frappe.get_attr", side_effect=lambda path: functions[path])


class TestAppsOfferAChoice(unittest.TestCase):
	PRODUCT: ClassVar = {"variants": [{"id": "COURSE-1"}, {"id": "COURSE-2"}]}
	CHOICE: ClassVar = {"key": "duration", "options": [{"id": "a", "label": "A", "price": 5}], "start": "a"}

	def test_no_app_offers_no_choice(self):
		with hooked():
			self.assertIsNone(line_choices.get_line_choice_of(self.PRODUCT))
			self.assertIsNone(line_choices.get_line_choice_of(None))

	def test_the_first_app_that_offers_one_gives_it_with_the_items_of_the_page(self):
		first, second = MagicMock(return_value=None), MagicMock(return_value=self.CHOICE)
		with hooked(commera_line_choices=[FIRST, SECOND]), attrs(**{FIRST: first, SECOND: second}):
			self.assertEqual(line_choices.get_line_choice_of(self.PRODUCT), self.CHOICE)
		first.assert_called_once_with(["COURSE-1", "COURSE-2"])
		second.assert_called_once_with(["COURSE-1", "COURSE-2"])

	def test_the_apps_after_the_one_that_offers_one_are_not_asked(self):
		first, second = MagicMock(return_value=self.CHOICE), MagicMock(return_value={"key": "other"})
		with hooked(commera_line_choices=[FIRST, SECOND]), attrs(**{FIRST: first, SECOND: second}):
			self.assertEqual(line_choices.get_line_choice_of(self.PRODUCT), self.CHOICE)
		second.assert_not_called()

	def test_every_app_checks_a_new_line(self):
		first, second = MagicMock(), MagicMock()
		with hooked(commera_line_checks=[FIRST, SECOND]), attrs(**{FIRST: first, SECOND: second}):
			line_choices.check_line_choices("COURSE-1", {"duration": "a"})
		for check in (first, second):
			check.assert_called_once_with("COURSE-1", {"duration": "a"})

	def test_an_app_that_refuses_a_line_stops_it(self):
		refusing = MagicMock(side_effect=frappe.ValidationError("Choose a duration."))
		with hooked(commera_line_checks=[FIRST]), attrs(**{FIRST: refusing}):
			with self.assertRaises(frappe.ValidationError):
				line_choices.check_line_choices("COURSE-1", None)

	def test_no_app_checks_nothing(self):
		with hooked():
			line_choices.check_line_choices("ANY", None)
			line_choices.price_choice_lines(object())

	def test_every_app_prices_its_lines_of_the_quotation(self):
		first, second, quotation = MagicMock(), MagicMock(), object()
		with hooked(commera_line_prices=[FIRST, SECOND]), attrs(**{FIRST: first, SECOND: second}):
			line_choices.price_choice_lines(quotation)
		first.assert_called_once_with(quotation)
		second.assert_called_once_with(quotation)


class TestTheCartAsksTheApps(unittest.TestCase):
	def test_the_lines_are_priced_by_the_apps_before_the_sale_list_is_read(self):
		order = []
		quotation = MagicMock(items=[])
		with (
			patch.object(cart_prices, "price_gift_card_lines", side_effect=lambda q: order.append("card")),
			patch.object(cart_prices, "price_choice_lines", side_effect=lambda q: order.append("choice")),
		):
			cart_prices.price_regular_lines(quotation, MagicMock(price_lists=[]))
		self.assertEqual(order, ["card", "choice"])

	def test_a_new_cart_line_is_checked_by_the_apps_before_anything_else_reads_it(self):
		source = read("commera", "doctype", "commera_cart", "commera_cart.py")
		add_lines = source[source.index("def add_lines") : source.index("def update_lines")]
		self.assertIn('check_line_choices(line["item_code"], attributes)', add_lines)
		self.assertLess(add_lines.index("check_line_choices("), add_lines.index("sources.choose_warehouse("))

	def test_a_cart_set_by_quantities_checks_a_new_line_before_it_picks_its_stock(self):
		source = read("commera", "doctype", "commera_cart", "commera_cart.py")
		body = source[source.index("def set_quantities") : source.index("def set_selection")]
		self.assertIn("check_line_choices(item_code, None)", body)
		self.assertLess(body.index("check_line_choices("), body.index("sources.choose_warehouse("))

	def test_a_program_never_orders_a_line_that_takes_a_choice(self):
		from commera.commera_b2b.partner_api import orders

		for check, sold in ((MagicMock(side_effect=frappe.ValidationError), False), (MagicMock(), True)):
			with (
				patch.object(orders.shop, "refuse_unsold"),
				patch.object(orders, "validate_items_for_sale"),
				patch.object(orders, "check_card_line"),
				patch.object(orders, "check_line_choices", check),
			):
				self.assertEqual(orders.sells("ANY"), sold)
			check.assert_called_once_with("ANY", None)

	def test_the_theme_gets_the_choice_of_the_page_through_a_jinja_method(self):
		from commera import hooks

		self.assertIn("commera.line_choices.get_line_choice_of", hooks.jinja["methods"])


class TestThePageOffersTheChoice(unittest.TestCase):
	def test_the_product_page_hands_the_choice_to_the_script_and_draws_it_for_a_product_on_sale(self):
		page = read("themes", "commera_standard", "sections", "main_product.html")
		self.assertIn("{% set choice = get_line_choice_of(product) %}", page)
		self.assertIn('"line_choice": choice', page)
		self.assertIn(
			'{% if choice and for_sale %}{% include "components/line_choice.html" %}{% endif %}', page
		)

	def test_each_option_is_a_chip_that_picks_it_by_its_place(self):
		picker = read("themes", "commera_standard", "components", "line_choice.html")
		self.assertIn("{% for option in choice.options %}", picker)
		self.assertIn('@click="pick_choice({{ loop.index0 }})"', picker)
		self.assertIn("chosen_choice === line_choice.options[{{ loop.index0 }}].id", picker)

	def test_the_script_prices_and_sends_the_option_picked(self):
		script = read("public", "themes", "commera_standard", "scripts", "neo_storefront.js")
		self.assertIn("chosen_choice: product.line_choice?.start ?? null,", script)
		self.assertIn("if (this.chosen_option) return this.chosen_option.price;", script)
		self.assertIn("[product.line_choice.key]: this.chosen_choice,", script)
		sale = read("public", "themes", "commera_standard", "scripts", "storefront.js")
		self.assertIn("add_lines([{ ...line, ...this.line_extras }])", " ".join(sale.split()))
