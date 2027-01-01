# //// Neoffice — added file (no upstream equivalent). The quick order of the shop: forty lines at the keyboard.
"""The quick order reads Commera's own catalogue (a model is the product pages of one item, a colour a page, a size a
row of it), prices with the cart's own rule and fills the cart the shop reads. It never imports the old shop."""

import ast
import json
import os
import sys
import types
import unittest
from typing import ClassVar
from unittest.mock import MagicMock, patch

import frappe

import commera
from commera import account_menu, guest_gates, hooks, old_shop_quick_order, quick_order
from commera.tests.stand_ins import stand_in

PACKAGE = os.path.dirname(commera.__file__)


def read(*path):
	with open(os.path.join(PACKAGE, *path), encoding="utf-8") as source:
		return source.read()


def open_cart(is_open=True, quote=False):
	"""The gates of the shop as a buyer meets them."""
	return patch.multiple(
		guest_gates,
		is_cart_closed=lambda: not is_open,
		is_quote_mode=lambda: quote,
	)


def make_shelf(**values):
	shelf = frappe._dict(
		for_sale={"A", "B", "C"},
		priced={"A", "B", "C"},
		stocks={"A": None, "B": None, "C": None},
		card_item=None,
		most=100,
	)
	shelf.update(values)
	return shelf


class TestParseLines(unittest.TestCase):
	def test_the_same_item_is_one_wish(self):
		lines = [{"item_code": "A", "qty": 2}, {"item_code": "A", "qty": 3}, {"item_code": "B", "qty": 1}]

		self.assertEqual(quick_order.parse_lines(json.dumps(lines)), {"A": 5, "B": 1})
		self.assertEqual(quick_order.parse_lines(lines), {"A": 5, "B": 1})

	def test_blank_empty_and_negative_lines_are_dropped(self):
		lines = [
			{"item_code": " ", "qty": 1},
			{"item_code": "A", "qty": 0},
			{"item_code": "B", "qty": -2},
			"junk",
			{"item_code": "C", "qty": "4"},
		]

		self.assertEqual(quick_order.parse_lines(lines), {"C": 4})

	def test_a_batch_over_the_limit_is_refused(self):
		lines = [{"item_code": f"I{number}", "qty": 1} for number in range(quick_order.MAX_LINES + 1)]

		with self.assertRaises(frappe.ValidationError):
			quick_order.parse_lines(lines)
		self.assertEqual(len(quick_order.parse_lines(lines[:-1])), quick_order.MAX_LINES)

	def test_what_is_not_a_list_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			quick_order.parse_lines('{"item_code": "A"}')


class TestTheQuickOrderIsOffered(unittest.TestCase):
	def test_it_is_offered_where_the_cart_is_open(self):
		with open_cart():
			self.assertTrue(quick_order.is_offered())

	def test_it_is_not_offered_where_the_cart_is_closed(self):
		with open_cart(is_open=False):
			self.assertFalse(quick_order.is_offered())
			with self.assertRaises(frappe.PermissionError):
				quick_order.require_offer()

	def test_it_is_not_offered_where_the_cart_is_a_quote_request(self):
		with open_cart(quote=True):
			self.assertFalse(quick_order.is_offered())


class TestEveryLineIsJudged(unittest.TestCase):
	def check(self, wanted, held=None, **shelf):
		return quick_order.check_lines(wanted, held or {}, make_shelf(**shelf))

	def test_a_line_the_shop_can_serve_is_accepted_as_asked(self):
		accepted, capped, refused = self.check({"A": 3, "B": 1})

		self.assertEqual(accepted, [("A", 3), ("B", 1)])
		self.assertEqual((capped, refused), ([], []))

	def test_an_item_the_shop_does_not_sell_is_named_and_left_out(self):
		accepted, capped, refused = self.check({"A": 1, "Z": 2})

		self.assertEqual(accepted, [("A", 1)])
		self.assertEqual([line["item_code"] for line in refused], ["Z"])
		self.assertEqual(refused[0]["qty"], 2)
		self.assertIn("not available", refused[0]["reason"])

	def test_the_gift_card_does_not_go_through_the_quick_order(self):
		accepted, _capped, refused = self.check({"A": 1, "B": 1}, card_item="B")

		self.assertEqual(accepted, [("A", 1)])
		self.assertIn("Gift card", refused[0]["reason"])

	def test_an_item_with_no_price_never_enters_the_cart_at_nothing(self):
		accepted, _capped, refused = self.check({"A": 1, "B": 1}, priced={"A"})

		self.assertEqual(accepted, [("A", 1)])
		self.assertEqual([line["item_code"] for line in refused], ["B"])
		self.assertIn("price", refused[0]["reason"])

	def test_a_quantity_over_the_stock_is_brought_down_and_named(self):
		accepted, capped, refused = self.check({"A": 10}, held={"A": 1}, stocks={"A": 5})

		self.assertEqual(accepted, [("A", 4)])
		self.assertEqual(capped, [{"item_code": "A", "asked": 10, "kept": 4, "available": 5}])
		self.assertEqual(refused, [])

	def test_an_item_out_of_stock_is_refused(self):
		accepted, _capped, refused = self.check({"A": 2}, stocks={"A": 0})

		self.assertEqual(accepted, [])
		self.assertIn("Out of stock", refused[0]["reason"])
		self.assertIn("A", refused[0]["reason"])

	def test_an_item_the_cart_already_holds_to_the_stock_says_so(self):
		accepted, _capped, refused = self.check({"A": 2}, held={"A": 3}, stocks={"A": 3})

		self.assertEqual(accepted, [])
		self.assertIn("already in the cart", refused[0]["reason"])
		self.assertIn("A", refused[0]["reason"])

	def test_an_item_with_no_stock_count_has_no_ceiling_but_the_cart_s(self):
		accepted, capped, _refused = self.check({"A": 90}, held={"A": 50}, stocks={"A": None}, most=100)

		self.assertEqual(accepted, [("A", 50)])
		self.assertEqual(capped, [{"item_code": "A", "asked": 90, "kept": 50, "available": 100}])

	def test_the_ceiling_of_a_line_is_refused_once_it_is_reached(self):
		accepted, _capped, refused = self.check({"A": 1}, held={"A": 100}, most=100)

		self.assertEqual(accepted, [])
		self.assertIn("at most 100", refused[0]["reason"])

	def test_the_stock_binds_before_the_ceiling_of_the_line(self):
		accepted, capped, _refused = self.check({"A": 60}, held={"A": 10}, stocks={"A": 30}, most=100)

		self.assertEqual(accepted, [("A", 20)])
		self.assertEqual(capped[0]["available"], 30)


class TestTheLinesFillTheCart(unittest.TestCase):
	def setUp(self):
		self.lines = []
		priced = {"total": 30, "currency": "CHF", "lines": [{"qty": 2}, {"qty": 1}]}
		for target in (
			patch.object(quick_order, "get_shelf", return_value=make_shelf()),
			patch.object(quick_order, "get_held_quantities", return_value={}),
			patch.object(quick_order, "add_one_line", side_effect=self.take),
			patch.object(quick_order.cart_sdk, "get_priced_cart", return_value=priced),
			patch.object(
				quick_order, "money", side_effect=lambda amount, currency=None: f"{currency} {amount}"
			),
			patch.object(quick_order, "url", side_effect=lambda path: path),
			open_cart(),
		):
			target.start()
			self.addCleanup(target.stop)
		self.refused_by_the_cart = {}

	def take(self, line):
		self.lines.append(line)
		return self.refused_by_the_cart.get(line["item_code"])

	def test_every_line_goes_in_and_the_answer_names_the_cart(self):
		answer = quick_order.add_lines(
			json.dumps([{"item_code": "A", "qty": 2}, {"item_code": "B", "qty": 1}])
		)

		self.assertEqual(
			self.lines,
			[
				{"item_code": "A", "qty": 2, "attributes": None},
				{"item_code": "B", "qty": 1, "attributes": None},
			],
		)
		self.assertEqual(answer["added"], [{"item_code": "A", "qty": 2}, {"item_code": "B", "qty": 1}])
		self.assertEqual((answer["capped"], answer["refused"]), ([], []))
		self.assertEqual(answer["cart"]["qty"], 3)
		self.assertEqual(answer["cart"]["total"], 30)
		self.assertEqual(answer["cart"]["formatted_total"], "CHF 30.0")
		self.assertTrue(answer["cart"]["url"].endswith("/cart"))

	def test_a_line_the_cart_refuses_leaves_the_others_in(self):
		self.refused_by_the_cart = {"B": "No price in this market"}

		answer = quick_order.add_lines([{"item_code": "A", "qty": 2}, {"item_code": "B", "qty": 1}])

		self.assertEqual(answer["added"], [{"item_code": "A", "qty": 2}])
		self.assertEqual(
			answer["refused"], [{"item_code": "B", "qty": 1, "reason": "No price in this market"}]
		)

	def test_the_same_item_asked_twice_is_one_line(self):
		quick_order.add_lines([{"item_code": "A", "qty": 2}, {"item_code": "A", "qty": 3}])

		self.assertEqual(self.lines, [{"item_code": "A", "qty": 5, "attributes": None}])

	def test_what_the_shop_refuses_never_reaches_the_cart(self):
		with patch.object(quick_order, "get_shelf", return_value=make_shelf(for_sale={"A"})):
			answer = quick_order.add_lines([{"item_code": "A", "qty": 1}, {"item_code": "Z", "qty": 1}])

		self.assertEqual([line["item_code"] for line in self.lines], ["A"])
		self.assertEqual([line["item_code"] for line in answer["refused"]], ["Z"])

	def test_a_batch_over_the_limit_is_refused_before_the_cart_is_touched(self):
		lines = [{"item_code": f"I{number}", "qty": 1} for number in range(quick_order.MAX_LINES + 1)]

		with self.assertRaises(frappe.ValidationError):
			quick_order.add_lines(lines)
		self.assertEqual(self.lines, [])

	def test_a_closed_cart_takes_no_line(self):
		with open_cart(is_open=False):
			with self.assertRaises(frappe.PermissionError):
				quick_order.add_lines([{"item_code": "A", "qty": 1}])
		self.assertEqual(self.lines, [])


class TestTheGridOfAModel(unittest.TestCase):
	RED = frappe._dict(
		name="P-RED",
		route="tee-red",
		attribute_value="Red",
		display_name="Tee",
		configurator="TEE Colour",
		item_style="TEE",
	)
	BLUE = frappe._dict(
		name="P-BLUE",
		route="tee-blue",
		attribute_value="Blue",
		display_name="Tee",
		configurator="TEE Colour",
		item_style="TEE",
	)
	SIZES: ClassVar = {
		"P-RED": [{"size": "M", "item_code": "TEE-RED-M"}, {"size": "S", "item_code": "TEE-RED-S"}],
		"P-BLUE": [{"size": "S", "item_code": "TEE-BLUE-S"}],
	}
	RATES: ClassVar = {"TEE-RED-M": (20.0, 25.0), "TEE-RED-S": (20.0, None), "TEE-BLUE-S": (None, None)}
	STOCKS: ClassVar = {"TEE-RED-M": 12.0, "TEE-RED-S": None, "TEE-BLUE-S": 0.0}

	def serve(self, pages=None, sizes=None, colour="Colour", rates=None, stocks=None):
		self.rates_asked = []
		sizes = self.SIZES if sizes is None else sizes
		rates = self.RATES if rates is None else rates

		def read_rates(item_codes, prices):
			self.rates_asked.append((list(item_codes), prices))
			return {code: rates.get(code, (None, None)) for code in item_codes}

		prices = MagicMock(currency="CHF")
		for target in (
			patch.object(
				quick_order, "get_pages", return_value=[self.RED, self.BLUE] if pages is None else pages
			),
			patch.object(quick_order, "get_sizes", return_value=sizes),
			patch.object(quick_order, "get_rates", side_effect=read_rates),
			patch.object(quick_order, "get_stocks", return_value=self.STOCKS if stocks is None else stocks),
			patch.object(quick_order, "get_sales_units", return_value={"TEE-RED-M": "Nos"}),
			patch.object(quick_order, "get_images", return_value={"P-RED": "/files/red.png"}),
			patch.object(quick_order, "get_item_name", return_value="Tee"),
			patch.object(
				quick_order, "get_swatches", return_value={"Red": {"color": "#C81E1E", "image": None}}
			),
			patch.object(quick_order, "get_colour_attribute", return_value=colour),
			patch.object(quick_order, "translate_term", side_effect=lambda term: term),
			patch.object(quick_order.MarketPrices, "current", return_value=prices),
			patch.object(
				quick_order, "money", side_effect=lambda amount, currency=None: f"{currency} {amount:.2f}"
			),
			patch.object(quick_order, "product_url", side_effect=lambda handle: f"/products/{handle}"),
			open_cart(),
		):
			target.start()
			self.addCleanup(target.stop)
		self.prices = prices

	def test_colours_are_the_rows_and_sizes_the_columns_in_the_trade_s_order(self):
		self.serve()

		matrix = quick_order.get_matrix("TEE")

		colour, size = matrix["attributes"]
		self.assertEqual((colour["attribute"], colour["values"]), ("Colour", ["Red", "Blue"]))
		self.assertEqual((size["attribute"], size["values"]), ("Size", ["S", "M"]))
		self.assertEqual(colour["swatches"]["Red"]["color"], "#C81E1E")
		self.assertFalse(matrix["simple"])
		self.assertEqual(matrix["currency"], "CHF")

	def test_a_colour_the_name_of_the_page_already_says_is_not_said_twice(self):
		said = frappe._dict(**{**self.RED, "display_name": "Tee - Red"})
		self.serve(pages=[said, self.BLUE])

		cells = {cell["item_code"]: cell for cell in quick_order.get_matrix("TEE")["variants"]}

		self.assertEqual(cells["TEE-RED-M"]["item_name"], "Tee - Red · M")
		self.assertEqual(cells["TEE-BLUE-S"]["item_name"], "Tee · Blue · S")

	def test_a_model_of_several_colours_is_not_called_by_its_first_one(self):
		red = frappe._dict(**{**self.RED, "display_name": "Tee - Red"})
		blue = frappe._dict(**{**self.BLUE, "display_name": "Tee - Blue"})
		self.serve(pages=[red, blue])

		self.assertEqual(quick_order.get_matrix("TEE")["template"]["name"], "Tee")

	def test_the_model_carries_its_name_picture_and_page(self):
		self.serve()

		model = quick_order.get_matrix("TEE")["template"]

		self.assertEqual(model["item_code"], "TEE")
		self.assertEqual(model["name"], "Tee")
		self.assertEqual(model["route"], "/products/tee-red")
		self.assertEqual(model["image"], "/files/red.png")

	def test_each_cell_has_its_price_its_struck_price_and_its_stock(self):
		self.serve()

		cells = {cell["item_code"]: cell for cell in quick_order.get_matrix("TEE")["variants"]}

		medium = cells["TEE-RED-M"]
		self.assertEqual(medium["attrs"], {"Colour": "Red", "Size": "M"})
		self.assertEqual((medium["price"], medium["formatted_price"]), (20.0, "CHF 20.00"))
		self.assertEqual((medium["list_price"], medium["formatted_list_price"]), (25.0, "CHF 25.00"))
		self.assertEqual((medium["stock"], medium["uom"]), (12.0, "Nos"))
		self.assertIsNone(cells["TEE-RED-S"]["list_price"])
		self.assertIsNone(cells["TEE-RED-S"]["stock"])

	def test_a_size_with_no_price_is_on_request_and_nothing_is_priced_for_it(self):
		self.serve()

		cell = {cell["item_code"]: cell for cell in quick_order.get_matrix("TEE")["variants"]}["TEE-BLUE-S"]

		self.assertIsNone(cell["price"])
		self.assertIsNone(cell["formatted_price"])
		self.assertEqual(cell["stock"], 0.0)

	def test_the_prices_are_the_ones_the_cart_charges_this_buyer(self):
		self.serve()

		quick_order.get_matrix("TEE")

		codes, prices = self.rates_asked[0]
		self.assertEqual(sorted(codes), ["TEE-BLUE-S", "TEE-RED-M", "TEE-RED-S"])
		self.assertIs(prices, self.prices)

	def test_no_purchase_figure_leaves_with_the_grid(self):
		self.serve()

		matrix = quick_order.get_matrix("TEE")

		allowed = {
			"item_code",
			"item_name",
			"attrs",
			"price",
			"formatted_price",
			"list_price",
			"formatted_list_price",
			"stock",
			"uom",
		}
		for cell in matrix["variants"]:
			self.assertLessEqual(set(cell), allowed)

	def test_a_model_without_colours_or_sizes_is_one_cell(self):
		page = frappe._dict(
			name="P-MUG",
			route="mug",
			attribute_value="Standard",
			display_name="Mug",
			configurator="MUG Title",
			item_style="MUG",
		)
		self.serve(
			pages=[page],
			sizes={"P-MUG": [{"size": "One Size", "item_code": "MUG"}]},
			colour="Title",
			rates={"MUG": (9.0, None)},
			stocks={"MUG": None},
		)

		matrix = quick_order.get_matrix("MUG")

		self.assertEqual(matrix["attributes"], [])
		self.assertTrue(matrix["simple"])
		self.assertEqual([cell["item_code"] for cell in matrix["variants"]], ["MUG"])

	def test_a_model_of_one_colour_shows_its_sizes_only(self):
		page = frappe._dict(
			name="P-CAP",
			route="cap",
			attribute_value="Standard",
			display_name="Cap",
			configurator="CAP Colour",
			item_style="CAP",
		)
		self.serve(
			pages=[page],
			sizes={"P-CAP": [{"size": "L", "item_code": "CAP-L"}, {"size": "M", "item_code": "CAP-M"}]},
			rates={"CAP-L": (5.0, None), "CAP-M": (5.0, None)},
			stocks={"CAP-L": 1.0, "CAP-M": 2.0},
		)

		matrix = quick_order.get_matrix("CAP")

		self.assertEqual([axis["attribute"] for axis in matrix["attributes"]], ["Size"])
		self.assertEqual(matrix["attributes"][0]["values"], ["M", "L"])
		self.assertFalse(matrix["simple"])

	def test_a_model_the_shop_does_not_sell_is_not_found(self):
		self.serve(pages=[])

		with self.assertRaises(frappe.DoesNotExistError):
			quick_order.get_matrix("TEE")

	def test_a_closed_cart_shows_no_price(self):
		self.serve()

		with open_cart(is_open=False):
			with self.assertRaises(frappe.PermissionError):
				quick_order.get_matrix("TEE")


class TestACodeFindsItsItem(unittest.TestCase):
	def find(self, code, barcode=None, item_exists=False, references=()):
		def get_value(doctype, filters, fieldname=None, *args, **kwargs):
			return barcode if doctype == "Item Barcode" else None

		with (
			patch.object(frappe.db, "get_value", side_effect=get_value),
			patch.object(frappe.db, "exists", return_value=item_exists),
			patch.object(quick_order.references, "referenced_items", return_value=list(references)) as asked,
		):
			return quick_order.find_items(code), asked

	def test_a_barcode_comes_first(self):
		found, asked = self.find("7612345678901", barcode="TEE-RED-M", item_exists=True)

		self.assertEqual(found, ["TEE-RED-M"])
		asked.assert_not_called()

	def test_an_item_code_comes_next(self):
		found, asked = self.find("TEE-RED-M", item_exists=True)

		self.assertEqual(found, ["TEE-RED-M"])
		asked.assert_not_called()

	def test_a_reference_comes_last(self):
		found, asked = self.find("REF-42", references=["TEE-RED-M"])

		self.assertEqual(found, ["TEE-RED-M"])
		asked.assert_called_once_with("REF-42")

	def test_a_fragment_is_not_a_reference(self):
		found, asked = self.find("XL", references=["TEE-RED-M"])

		self.assertEqual(found, [])
		asked.assert_not_called()

	def test_a_reference_two_items_carry_is_not_taken_for_one_of_them(self):
		with (
			patch.object(quick_order, "find_items", return_value=["A", "B"]),
			patch.object(quick_order, "locate") as locate,
		):
			found = quick_order.resolve("REF-42")

		self.assertTrue(found.ambiguous)
		locate.assert_not_called()

	def test_nothing_found_is_nothing(self):
		with patch.object(quick_order, "find_items", return_value=[]):
			self.assertIsNone(quick_order.resolve("nope"))
			self.assertIsNone(quick_order.resolve("  "))

	def test_a_size_of_a_model_with_several_cells_opens_the_model_on_that_cell(self):
		place = frappe._dict(
			style="TEE",
			page=TestTheGridOfAModel.RED,
			size="M",
			cells=3,
			route="tee-red",
			image="/files/red.png",
		)
		with (
			patch.object(quick_order, "find_items", return_value=["TEE-RED-M"]),
			patch.object(quick_order, "locate", return_value=place),
			patch.object(quick_order, "get_item_name", return_value="Tee"),
			patch.object(quick_order, "get_colour_attribute", return_value="Colour"),
		):
			found = quick_order.resolve("TEE-RED-M")

		self.assertEqual(found.template, "TEE")
		self.assertEqual(found.attrs, {"Colour": "Red", "Size": "M"})
		self.assertEqual(found.item_code, "TEE-RED-M")

	def test_a_simple_item_is_a_model_of_its_own(self):
		place = frappe._dict(
			style="MUG",
			page=frappe._dict(attribute_value="Standard", route="mug"),
			size="One Size",
			cells=1,
			route="mug",
			image=None,
		)
		with (
			patch.object(quick_order, "find_items", return_value=["MUG"]),
			patch.object(quick_order, "locate", return_value=place),
			patch.object(quick_order, "get_item_name", return_value="Mug"),
			patch.object(quick_order, "get_colour_attribute", return_value="Title"),
		):
			found = quick_order.resolve("MUG")

		self.assertEqual((found.template, found.attrs), ("MUG", {}))

	def test_a_code_the_shop_does_not_sell_is_unknown(self):
		with (
			patch.object(quick_order, "find_items", return_value=["TEE-RED-M"]),
			patch.object(quick_order, "locate", return_value=None),
		):
			self.assertIsNone(quick_order.resolve("TEE-RED-M"))

	def test_a_scanned_code_is_answered_by_the_same_rule(self):
		with open_cart(), patch.object(quick_order, "resolve", return_value=None):
			self.assertEqual(quick_order.resolve_code(" 123 "), {"unknown": True, "code": "123"})
		with open_cart(), patch.object(quick_order, "resolve", return_value=frappe._dict(ambiguous=True)):
			self.assertEqual(quick_order.resolve_code("REF"), {"ambiguous": True, "code": "REF"})
		found = frappe._dict(
			item_code="TEE-RED-M",
			item_name="Tee",
			template="TEE",
			attrs={"Size": "M"},
			route="/products/tee-red",
			image=None,
		)
		with open_cart(), patch.object(quick_order, "resolve", return_value=found):
			answer = quick_order.resolve_code("TEE-RED-M")
		self.assertEqual(answer["template"], "TEE")
		self.assertEqual(answer["attrs"], {"Size": "M"})


class TestTheSearchBar(unittest.TestCase):
	CARD: ClassVar = {
		"kind": "template",
		"item_code": "MUG",
		"name": "Mug",
		"image": None,
		"route": "/products/mug",
		"variant_count": 3,
	}

	def search(self, query, resolved=None, styles=(), **kwargs):
		cards = {"MUG": self.CARD, "TEE": {**self.CARD, "item_code": "TEE", "name": "Tee"}}
		with (
			open_cart(),
			patch.object(quick_order, "resolve", return_value=resolved) as resolve,
			patch.object(quick_order, "find_styles", return_value=list(styles)) as find,
			patch.object(
				quick_order, "build_cards", side_effect=lambda codes: [cards[code] for code in codes]
			) as build,
		):
			result = quick_order.search_references(query, **kwargs)
		self.calls = (resolve, find, build)
		return result

	def test_a_fragment_suggests_nothing(self):
		self.assertEqual(self.search("a", styles=["MUG"]), [])
		self.calls[1].assert_not_called()

	def test_the_models_that_match_come_as_cards(self):
		result = self.search("mug", styles=["MUG", "TEE"])

		self.assertEqual([card["item_code"] for card in result], ["MUG", "TEE"])

	def test_a_code_typed_whole_comes_first_as_the_cell_of_its_model(self):
		found = frappe._dict(
			item_code="TEE-RED-M",
			item_name="Tee",
			template="TEE",
			attrs={"Colour": "Red", "Size": "M"},
			route="/products/tee-red",
			image="/files/red.png",
		)

		result = self.search("TEE-RED-M", resolved=found, styles=["MUG", "TEE"])

		self.assertEqual([card["kind"] for card in result], ["variant", "template"])
		self.assertEqual(result[0]["template"], "TEE")
		self.assertEqual(result[0]["attrs"], {"Colour": "Red", "Size": "M"})
		self.assertEqual(result[0]["variant_count"], 0)
		self.assertEqual([card["item_code"] for card in result[1:]], ["MUG"])

	def test_a_code_typed_whole_for_a_simple_item_comes_first_as_its_card(self):
		found = frappe._dict(
			item_code="MUG", item_name="Mug", template="MUG", attrs={}, route="/products/mug", image=None
		)

		result = self.search("MUG", resolved=found, styles=["MUG", "TEE"])

		self.assertEqual([card["item_code"] for card in result], ["MUG", "TEE"])

	def test_a_reference_two_items_carry_adds_no_exact_card(self):
		result = self.search("REF", resolved=frappe._dict(ambiguous=True), styles=["TEE"])

		self.assertEqual([card["item_code"] for card in result], ["TEE"])

	def test_the_list_is_cut_at_the_limit_of_the_shop(self):
		self.search("mug", styles=["MUG"], limit=100)

		self.assertEqual(self.calls[1].call_args.args[1], quick_order.SEARCH_LIMIT_MAX)

	def test_a_closed_cart_suggests_nothing(self):
		with open_cart(is_open=False):
			with self.assertRaises(frappe.PermissionError):
				quick_order.search_references("mug")


class TestThePageOfTheQuickOrder(unittest.TestCase):
	def page(self, visitor=False, is_open=True, refuses_visitors=False, hides_prices=False, no_order=False):
		with (
			open_cart(is_open=is_open),
			patch.object(guest_gates, "is_visitor", return_value=visitor),
			patch.object(guest_gates, "takes_no_order", return_value=no_order),
			patch.object(guest_gates, "shows_no_price", return_value=False),
			patch.object(guest_gates, "hides_public_prices", return_value=hides_prices),
			patch.object(quick_order.shop, "refuses_visitor_orders", return_value=refuses_visitors),
			patch.object(quick_order.MarketPrices, "current", return_value=MagicMock(currency="CHF")),
			patch.object(quick_order, "url", side_effect=lambda path: path),
		):
			return quick_order.get_page()

	def test_a_shopper_gets_the_page_open(self):
		page = self.page()

		self.assertEqual(page["state"], "open")
		self.assertTrue(page["signed_in"])
		self.assertEqual(page["max_lines"], quick_order.MAX_LINES)
		self.assertTrue(page["cart_url"].endswith("/cart"))

	def test_a_visitor_of_an_open_shop_orders_as_one(self):
		page = self.page(visitor=True)

		self.assertEqual((page["state"], page["signed_in"]), ("open", False))

	def test_a_visitor_of_a_shop_for_businesses_is_asked_to_sign_in(self):
		page = self.page(visitor=True, is_open=False, refuses_visitors=True)

		self.assertEqual(page["state"], "sign_in")
		self.assertIn("login", page["login_url"])

	def test_a_visitor_who_may_not_see_the_prices_is_asked_to_sign_in(self):
		page = self.page(visitor=True, is_open=False, hides_prices=True)

		self.assertEqual(page["state"], "sign_in")

	def test_a_shop_that_takes_no_order_has_no_page(self):
		self.assertIsNone(self.page(visitor=True, is_open=False, no_order=True))
		self.assertIsNone(self.page(is_open=False))

	def test_the_words_of_the_page_are_the_server_s(self):
		labels = quick_order.get_labels()

		self.assertTrue(labels)
		for key, text in labels.items():
			self.assertIsInstance(text, str, key)
			self.assertTrue(text.strip(), key)


class TestTheOldPageStaysWhereTheThemeHasNone(unittest.TestCase):
	def fake_old_shop(self, **functions):
		api = types.ModuleType("webshop.webshop.quick_order.api")
		for name, function in functions.items():
			setattr(api, name, function)
		names = {
			"webshop": types.ModuleType("webshop"),
			"webshop.webshop": types.ModuleType("webshop.webshop"),
			"webshop.webshop.quick_order": types.ModuleType("webshop.webshop.quick_order"),
			"webshop.webshop.quick_order.api": api,
		}
		names["webshop.webshop.quick_order"].api = api
		return stand_in(names)

	def test_the_shop_s_account_gets_the_new_engine(self):
		with (
			patch.object(account_menu, "shop_account_is_on", return_value=True),
			patch.object(quick_order, "add_lines", return_value={"added": []}) as new,
			patch.object(quick_order, "get_matrix", return_value={"variants": []}) as grid,
		):
			old_shop_quick_order.add_lines("[]")
			old_shop_quick_order.get_matrix("TEE")

		new.assert_called_once_with("[]")
		grid.assert_called_once_with("TEE")

	def test_a_site_without_the_shop_s_account_fills_the_old_cart_as_long_as_that_shop_serves(self):
		old_add, old_grid = MagicMock(return_value={"added": []}), MagicMock(return_value={"variants": []})
		with (
			self.fake_old_shop(add_lines=old_add, get_matrix=old_grid),
			patch.object(old_shop_quick_order.takeover, "is_serving", return_value=True),
			patch.object(account_menu, "shop_account_is_on", return_value=False),
			patch.object(quick_order, "add_lines") as new,
		):
			old_shop_quick_order.add_lines("[]")
			old_shop_quick_order.get_matrix("TEE")

		old_add.assert_called_once_with("[]")
		old_grid.assert_called_once_with("TEE")
		new.assert_not_called()

	def test_the_old_page_is_offered_by_its_own_rule_where_it_is_drawn(self):
		with (
			patch.object(old_shop_quick_order.frappe, "get_installed_apps", return_value=["webshop"]),
			self.fake_old_shop(quick_order_offered=lambda: True),
		):
			self.assertTrue(old_shop_quick_order.is_offered())
		with (
			patch.object(old_shop_quick_order.frappe, "get_installed_apps", return_value=["webshop"]),
			self.fake_old_shop(quick_order_offered=lambda: False),
		):
			self.assertFalse(old_shop_quick_order.is_offered())

	def test_a_site_without_the_old_shop_is_offered_no_old_page(self):
		with patch.object(old_shop_quick_order.frappe, "get_installed_apps", return_value=["frappe"]):
			self.assertFalse(old_shop_quick_order.is_offered())

	def test_the_menu_offers_the_page_the_theme_draws_by_the_new_rule(self):
		with (
			patch.object(account_menu, "theme_draws", return_value=True),
			patch.object(quick_order, "is_offered", return_value=True),
			patch.object(old_shop_quick_order, "is_offered", return_value=False),
		):
			self.assertTrue(account_menu.quick_order_is_offered())
		with (
			patch.object(account_menu, "theme_draws", return_value=True),
			patch.object(quick_order, "is_offered", return_value=False),
			patch.object(old_shop_quick_order, "is_offered", return_value=True),
		):
			self.assertFalse(account_menu.quick_order_is_offered())

	def test_the_menu_offers_the_old_page_where_the_theme_has_none(self):
		with (
			patch.object(account_menu, "theme_draws", return_value=False),
			patch.object(quick_order, "is_offered", return_value=True),
			patch.object(account_menu, "is_cart_closed", return_value=False),
			patch.object(old_shop_quick_order, "is_offered", return_value=True),
		):
			self.assertTrue(account_menu.quick_order_is_offered())
		with (
			patch.object(account_menu, "theme_draws", return_value=False),
			patch.object(account_menu, "is_cart_closed", return_value=True),
			patch.object(old_shop_quick_order, "is_offered", return_value=True),
		):
			self.assertFalse(account_menu.quick_order_is_offered())


class TestTheQuickOrderIsWiredIn(unittest.TestCase):
	def test_the_engine_imports_nothing_of_the_old_shop(self):
		tree = ast.parse(read("quick_order.py"))
		imported = []
		for node in ast.walk(tree):
			if isinstance(node, ast.ImportFrom):
				imported.append(node.module or "")
			elif isinstance(node, ast.Import):
				imported.extend(alias.name for alias in node.names)

		self.assertEqual([name for name in imported if name.split(".")[0] == "webshop"], [])

	def test_the_old_methods_lead_to_the_bridge_and_the_bridge_to_the_engine(self):
		overrides = hooks.override_whitelisted_methods

		self.assertEqual(
			overrides["webshop.webshop.quick_order.api.add_lines"], "commera.old_shop_quick_order.add_lines"
		)
		self.assertEqual(
			overrides["webshop.webshop.quick_order.api.get_matrix"], "commera.old_shop_quick_order.get_matrix"
		)

	def test_every_method_a_visitor_may_call_is_a_buying_one(self):
		for method in (
			"quick_order.add_lines",
			"quick_order.get_matrix",
			"quick_order.resolve_code",
			"quick_order.search_references",
			"old_shop_quick_order.add_lines",
			"old_shop_quick_order.get_matrix",
		):
			self.assertEqual(guest_gates.METHOD_CLASS[f"commera.{method}"], guest_gates.BUYING, method)

	def test_the_theme_draws_the_page_in_the_account_shell_with_its_script(self):
		page = read("themes", "commera_standard", "pages", "quick_order.html")

		self.assertIn('account_shell("quick_order"', page)
		self.assertIn('x-data="quick_order(', page)
		self.assertIn("scripts/quick_order.js", page)
		script = read("public", "themes", "commera_standard", "scripts", "quick_order.js")
		self.assertIn("function quick_order(", script)
