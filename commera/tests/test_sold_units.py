# //// Neoffice — added file (no upstream equivalent)
"""What is sold by the box is counted in boxes: on its page, in the cart, on the order and in the e-mail that confirms it."""

from pathlib import Path
from unittest.mock import patch

import frappe
from babel.messages.pofile import read_po
from frappe.tests import UnitTestCase

from commera import sdk
from commera.b2b import quote_emails, quote_request_page
from commera.checkout.session import save_cart_quotation
from commera.commera.doctype.commera_cart import commera_cart
from commera.customers.party import get_party
from commera.discounts.preview import get_preview_quotation
from commera.emails import notifications
from commera.sdk import cart as cart_sdk
from commera.sdk import catalog, orders
from commera.shop_themes.render import render_themed_template
from commera.tests.test_product_page import get_size
from commera.tests.test_promotion import PRODUCT
from commera.tests.test_shown_prices import ShownPriceCase
from commera.tests.test_web_cart import confirm
from commera.tests.test_webshop_storefront_pages import render_section
from commera.webshop_catalog import quantities
from commera.webshop_catalog.product_page import get_stock_line

CONTEXT = "Unit of measure"
CARTON = "Carton of 12 bottles"  # a unit the merchant made


class TestWords(UnitTestCase):
	def setUp(self):
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		frappe.local.lang = "en"
		self.set_usual("Nos")

	def set_usual(self, unit):
		frappe.db.set_single_value("Stock Settings", "stock_uom", unit)

	def test_a_quantity_is_said_in_its_unit(self):
		for quantity, unit, said in (
			(2, "Box", "2 boxes"),
			(1, "Box", "1 box"),
			(1.0, "Paire", "1 pair"),
			(3, "Set", "3 sets"),
			(1, "Jours", "1 day"),
			(2, "Nuit", "2 nights"),
			(4, "Meter", "4 m"),
			(2.5, "Mètre", "2.50 m"),
			(0.5, "Kg", "0.50 kg"),
			(2, CARTON, f"2 \N{MULTIPLICATION SIGN} {CARTON}"),
			(2, "Nos", "2 pieces"),
			(1, "Stk", "1 piece"),
			(2, None, "2 pieces"),
		):
			with self.subTest(quantity=quantity, unit=unit):
				self.assertEqual(quantities.write_count(quantity, unit), said)

	def test_a_price_says_what_it_buys(self):
		for unit, said in (
			("Box", "per box"),
			("Meter", "per m"),
			("Nos", "per piece"),
			(CARTON, f"per {CARTON}"),
		):
			with self.subTest(unit):
				self.assertEqual(quantities.write_price_unit(unit), said)

	def test_the_usual_unit_of_a_site_is_a_piece_unless_it_names_a_measure(self):
		self.set_usual("ZZ Article")
		self.assertTrue(quantities.is_piece("ZZ Article"))
		self.set_usual("Kg")
		self.assertFalse(quantities.is_piece("Kg"))

	def test_the_stock_of_a_box_is_not_said_in_pieces(self):
		def say(quantity, unit, **settings):
			return get_stock_line(get_size(quantity_available=quantity), settings, unit)["text"]

		self.assertEqual(say(2, "Box"), "Only 2 boxes left")
		self.assertEqual(say(1, "Box"), "Only 1 box left")
		self.assertEqual(say(12, "Box", stock_display="exact_quantity"), "In stock: 12 boxes")
		self.assertEqual(say(2, CARTON), f"Only 2 \N{MULTIPLICATION SIGN} {CARTON} left")

	def test_the_languages_of_the_shop_have_every_name(self):
		"""Without its context, ERPNext's own word is taken: in French, « Set » is a verb there and « Meter » a counter."""
		names = {name for pair in quantities.get_unit_names().values() for name in pair}
		for language in ("fr", "de", "it"):
			path = Path(frappe.get_app_path("commera"), "locale", f"{language}.po")
			with path.open("rb") as file:
				entries = read_po(file, locale=language)
			for name in names:
				with self.subTest(language=language, name=name):
					entry = entries.get(name, context=CONTEXT)
					self.assertTrue(entry and entry.string and not entry.fuzzy)


class TestSoldByTheBox(ShownPriceCase):
	"""`self.second_size` is kept in pieces and sold by the box of six."""

	def setUp(self):
		super().setUp()
		self.addCleanup(setattr, frappe.local, "lang", frappe.local.lang)
		frappe.local.lang = "en"
		frappe.db.set_single_value("Stock Settings", "stock_uom", "Nos")
		self.sell_by_the_box()
		self.set_list_price(self.second_size, 5)
		self.piece = self.size_item_codes[0]
		self.buyer = self.create_shopper()
		frappe.set_user(self.buyer)
		self.customer = get_party().name
		frappe.set_user("Administrator")

	def test_the_unit_of_an_article_is_the_one_it_is_sold_in(self):
		codes = [self.second_size, self.piece]

		self.assertEqual(quantities.get_measured_units(codes), {self.second_size: "Box"})
		self.assertEqual(quantities.get_measured_units(codes, in_stock_units=True), {})

	def test_the_page_and_the_card_say_the_price_of_a_box(self):
		product = catalog.get_product(frappe.db.get_value(PRODUCT, self.second.name, "route"))

		card = '{% from "components/macros/price.html" import price with context %}{{ price(product) }}'
		card = render_themed_template(card, {"product": product, "commera": sdk})
		for html in (render_section(product), card):
			self.assertIn("per box", html)
			self.assertNotIn("per Box", html)

	def test_what_is_kept_and_sold_by_the_night_says_so_on_its_page(self):
		if not frappe.db.exists("UOM", "Night"):
			frappe.get_doc({"doctype": "UOM", "uom_name": "Night"}).insert(ignore_permissions=True)
		frappe.db.set_value("Item", self.second_size, {"stock_uom": "Night", "sales_uom": None})
		frappe.clear_document_cache("Item", self.second_size)

		product = catalog.get_product(frappe.db.get_value(PRODUCT, self.second.name, "route"))

		self.assertIn("per night", render_section(product))
		self.assertEqual(catalog.get_items([self.second_size])[self.second_size]["unit"], "Night")
		self.assertIsNone(catalog.get_items([self.piece])[self.piece]["unit"])

	def test_a_line_of_the_cart_says_its_unit(self):
		frappe.set_user(self.buyer)

		with patch.object(commera_cart, "validate_stock_available"):
			box, piece = cart_sdk.add_lines([{"item_code": code, "qty": 2} for code in self.sold()])["lines"]

		self.assertEqual(box["sold_by"], {"unit": "Box", "count": "2 boxes", "price": "per box"})
		self.assertNotIn("sold_by", piece)

	def sold(self) -> tuple[str, str]:
		return self.second_size, self.piece

	def make_quotation(self):
		lines = [{"item_code": code, "qty": 2} for code in self.sold()]
		return get_preview_quotation(lines, user=self.buyer, fields={"party_name": self.customer})

	def make_order(self):
		cart = save_cart_quotation(self.make_quotation())
		cart.submit()
		return confirm(cart)

	def test_the_order_and_its_email_say_the_unit_that_was_sold(self):
		order = self.make_order()
		# The article changes its unit later: the order keeps the one it was sold in.
		frappe.db.set_value("Item", self.second_size, "sales_uom", "Nos")

		box, piece = orders.get_order(order.name)["items"]
		self.assertEqual(box["sold_by"]["count"], "2 boxes")
		self.assertNotIn("sold_by", piece)

		items = notifications.get_order_items(order)
		html = self.write_email(items)
		self.assertIn("2 boxes", html)
		self.assertEqual(html.count("qty"), 1)

		# A parcel that leaves with one box says one, not what was ordered.
		[parcel] = notifications.get_parcel_items(order, items, [{"item_code": self.second_size, "qty": 1}])
		self.assertIn("1 box<", self.write_email([parcel]))

	def test_a_quote_is_asked_and_answered_by_the_box(self):
		asked = quote_request_page.describe_product(self.second_size, 2)
		self.assertEqual(asked["sold_by"]["price"], "per box")
		self.assertNotIn("sold_by", quote_request_page.describe_product(self.piece, 2))

		box, piece = quote_emails.get_lines(self.make_quotation())
		self.assertRegex(box["unit_text"], "^2 \N{MULTIPLICATION SIGN} .*30\\.00.* per box$")
		self.assertNotIn("per", piece["unit_text"])

	def write_email(self, items) -> str:
		macros = '{% import "commera/templates/emails/macros.html" as email %}'
		return frappe.render_template(macros + '{{ email.item_list("", items, "CHF") }}', {"items": items})
