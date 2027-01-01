# //// Neoffice — added file (no upstream equivalent)
"""A reseller's catalogues through their doors: who may make them, what a file holds, a link and a feed read by a stranger, and
two customers who never reach each other's. The jobs are played here, their commits held back."""

import csv
import io
from contextlib import contextmanager
from decimal import Decimal
from unittest import mock
from xml.etree import ElementTree

import frappe
from frappe.utils import add_days, add_to_date, cint, now_datetime, nowdate, set_request

from commera import account_menu
from commera.api.admin import reseller_catalogues as merchant_api
from commera.api.admin import wholesale
from commera.api.storefront import reseller_catalogues as api
from commera.commera_b2b.partner_api import counter
from commera.commera_b2b.reseller_catalogues import (
	CATALOGUE,
	CLOSED_SETTING,
	EXCEPTION,
	FEED,
	GROUP_FIELD,
	PROFILE,
	access,
	book,
	choice,
	feeds,
	lines,
	making,
	margins,
	pdf,
	pictures,
	profile,
	share,
	sheet,
	store,
	words,
)
from commera.commera_b2b.reseller_catalogues import pricing as pricing_of
from commera.commera_b2b.reseller_catalogues.doors import CatalogueDoors
from commera.commera_b2b.reseller_catalogues.files import as_text
from commera.commera_b2b.reseller_catalogues.pricing import Pricing
from commera.customers.party import get_party
from commera.platform.store_config import get_store_company
from commera.shop_themes.doctype.shop_theme_settings.shop_theme_settings import DEFAULT_ROUTES
from commera.storefront.access import PrivateStorefrontPage
from commera.tests.test_admin_markets import make_user
from commera.tests.test_buyer_price_list import RECORD_RATE, BuyerCase
from commera.tests.test_market_taxes import make_tax_account
from commera.tests.test_partner_account_pages import render_page

PEER = "198.51.100.23"
BRAND = {
	"brand_name": "Comptoir & Modèle",
	"primary_colour": "#1F4A3A",
	"secondary_colour": "#e6c34a",
	"contact_email": "bonjour@comptoir.example",
	"contact_phone": "021 000 00 00",
	"contact_website": "comptoir.example",
	"footer_text": "Prix valables jusqu'au 30 juin",
}
# No form takes it: what the pages print is escaped all the same.
TAGGED = "Comptoir <b>du</b> Modèle"
FORMULA = "=1+1"


class ResellerCase(BuyerCase):
	def setUp(self):
		super().setUp()
		self.group = self.in_a_group_priced(None)
		frappe.db.set_value("Customer Group", self.group, GROUP_FIELD, 1)
		frappe.clear_document_cache("Customer Group", self.group)
		self.of_the_buyer(default_price_list=self.record_list)
		self.stranger = self.create_shopper()
		with self.as_user(self.stranger):
			self.strangers_customer = get_party().name
		self.addCleanup(self.forget_the_counters)
		self.forget_the_counters()
		self.chosen = {"products": [self.variant.name]}
		self.in_the_shop()

	def in_the_shop(self):
		# without the theme there is no shop to name, and the site itself is the shop
		if frappe.db.exists("DocType", "Website Profile"):
			super().in_the_shop()

	def forget_the_counters(self):
		for customer in (self.customer, self.strangers_customer):
			for name in ("catalogues-made", "catalogue-looks", "catalogue-mails"):
				counter.reset(name, customer)
		for name in ("catalogue-reads", "catalogue-misses", "feed-reads", "sheets"):
			counter.reset(name, PEER)
		counter.reset("sheets-of-the-shop", frappe.local.site)

	@contextmanager
	def as_user(self, user):
		frappe.set_user(user)
		try:
			yield
		finally:
			frappe.set_user("Administrator")

	@contextmanager
	def held_back(self):
		with (
			mock.patch.object(frappe.db, "commit"),
			mock.patch.object(frappe.db, "rollback"),
			mock.patch.object(frappe, "enqueue"),
		):
			yield

	def set_up_brand_and_margins(self, percent=100, rounding="none", with_vat=0, rules=None):
		with self.as_user(self.buyer):
			api.save_catalogue_brand(BRAND)
			api.save_catalogue_margins(percent, rounding, with_vat, rules or [])
		frappe.db.set_value(PROFILE, {"customer": self.customer}, "brand_name", TAGGED)

	def make(self, title="Printemps", user=None, chosen=None, **options):
		"""A catalogue asked for and made, as its owner: its row."""
		with self.held_back(), self.as_user(user or self.buyer):
			name = api.make_catalogue(title, chosen or self.chosen, options)["name"]
			making.make(name)
		self.addCleanup(store.remove, "book", name)
		return frappe.get_doc(CATALOGUE, name)

	def read_file(self, row) -> bytes:
		content, _name = making.get_file(row)
		return content

	def open(self, path, user="Guest", args=None, headers=None):
		previous = getattr(frappe.local, "request", None)
		form = frappe.local.form_dict
		try:
			with self.held_back(), self.as_user(user):
				set_request(
					method="GET",
					path=f"/{path}",
					query_string=args or {},
					headers={"X-Forwarded-For": PEER, **(headers or {})},
				)
				frappe.local.form_dict = frappe._dict(args or {})
				door = CatalogueDoors(path=path)
				self.assertTrue(door.can_render(), path)
				return door.render()
		finally:
			frappe.local.request, frappe.local.form_dict = previous, form

	def refuses(self, words, call, *args, **kwargs):
		with self.assertRaises(frappe.ValidationError) as caught:
			call(*args, **kwargs)
		self.assertIn(words, str(caught.exception))


class TestWhoMakesCatalogues(ResellerCase):
	def state(self):
		return access.is_open(self.customer)

	def test_a_group_the_merchant_ticked_and_no_other(self):
		self.assertTrue(self.state())
		self.assertFalse(access.is_open(self.strangers_customer))
		for user in (self.stranger, "Guest"):
			with self.as_user(user), self.assertRaises(frappe.PermissionError):
				api.get_catalogues()
			with self.as_user(user), self.assertRaises(frappe.PermissionError):
				api.make_catalogue("X", self.chosen, {})
		with self.as_user(self.buyer):
			self.assertEqual(api.get_catalogues(), [])

	def test_every_call_of_the_page_is_behind_the_same_door(self):
		calls = {
			"clean_catalogue_logo": ("x",),
			"preview_catalogue_brand": ({},),
			"save_catalogue_brand": (BRAND,),
			"price_catalogue_examples": (10, "none", 0),
			"save_catalogue_margins": (10, "none", 0),
			"search_catalogue_products": ("verre",),
			"read_catalogue_choice": (self.chosen,),
			"preview_catalogue": ("X", self.chosen, {}),
			"make_catalogue": ("X", self.chosen, {}),
			"make_catalogue_again": ("x",),
			"get_catalogues": (),
			"delete_catalogue": ("x",),
			"get_catalogue_link": ("x",),
			"open_catalogue_link": ("x",),
			"close_catalogue_link": ("x",),
			"send_catalogue": ("x", "a@example.com"),
			"make_catalogue_feed": ("X", self.chosen, {}),
			"get_catalogue_feeds": (),
			"refresh_catalogue_feed": ("x",),
			"change_catalogue_feed_address": ("x",),
			"delete_catalogue_feed": ("x",),
		}
		written = {name for name in vars(api) if getattr(vars(api)[name], "__module__", "") == api.__name__}
		self.assertEqual(set(calls), written - {"as_reseller", "read_json"})
		for name, args in calls.items():
			with self.subTest(name), self.as_user(self.stranger), self.assertRaises(frappe.PermissionError):
				getattr(api, name)(*args)

	def test_cut_given_alone_and_given_back(self):
		access.cut(self.customer)
		self.assertEqual(access.get_state(self.customer), access.CUT)
		self.assertFalse(self.state())
		access.give_back(self.customer)
		self.assertTrue(self.state())
		self.assertFalse(frappe.db.exists(EXCEPTION, {"customer": self.customer}))
		access.give(self.strangers_customer)
		self.assertTrue(access.is_open(self.strangers_customer))

	def test_a_refused_or_a_disabled_customer_has_nothing(self):
		self.of_the_buyer(commera_b2b_status="Rejected")
		self.assertFalse(self.state())
		self.of_the_buyer(commera_b2b_status=None, disabled=1)
		self.assertFalse(self.state())

	def test_the_merchants_switch_closes_everybody(self):
		frappe.db.set_single_value("Commera Settings", CLOSED_SETTING, 1)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")
		self.assertFalse(self.state())

	def test_a_customer_deleted_or_merged(self):
		self.set_up_brand_and_margins()
		access.cut(self.customer)
		access.give(self.strangers_customer)
		access.keep_one_of_each(None, old=self.strangers_customer, new=self.customer, merge=True)
		self.assertFalse(frappe.db.exists(EXCEPTION, {"customer": self.strangers_customer}))
		access.forget_customer(frappe._dict(name=self.customer))
		for doctype in (PROFILE, EXCEPTION):
			self.assertFalse(frappe.db.exists(doctype, {"customer": self.customer}))


class TestBrandAndMargins(ResellerCase):
	def test_what_a_form_adds_is_dropped_and_what_is_wrong_is_said(self):
		with self.as_user(self.buyer):
			api.save_catalogue_brand({**BRAND, "customer": self.strangers_customer, "margin_percent": 1})
		self.assertFalse(frappe.db.exists(PROFILE, {"customer": self.strangers_customer}))
		self.assertEqual(profile.read(self.customer).brand_name, BRAND["brand_name"])
		with self.as_user(self.buyer):
			for wrong in ({"primary_colour": "red"}, {"contact_email": "nobody"}, {"brand_name": " "}):
				with self.assertRaises(frappe.ValidationError):
					api.save_catalogue_brand({**BRAND, **wrong})
			for field in ("brand_name", "contact_address", "footer_text"):
				with self.subTest(field), self.assertRaises(frappe.ValidationError):
					api.save_catalogue_brand({**BRAND, field: "Bois > Métal & Fils"})

	def test_a_logo_is_a_png_or_a_jpeg(self):
		import base64

		svg = base64.b64encode(b"<svg xmlns='http://www.w3.org/2000/svg'><script>1</script></svg>").decode()
		with self.as_user(self.buyer), self.assertRaises(frappe.ValidationError):
			api.save_catalogue_brand(BRAND, f"data:image/svg+xml;base64,{svg}")

	def test_the_product_before_its_category_before_its_brand(self):
		rules = [
			{"kind": margins.BRAND, "target": "B", "percent": 10},
			{"kind": margins.CATEGORY, "target": "Up", "percent": 20},
			{"kind": margins.PRODUCT, "target": "P", "percent": 30},
		]
		found = margins.Margins(rules, 40, lambda group: ["Low", "Up"] if group == "Low" else [group])
		self.assertEqual(found.find("P", "Low", "B")[0], 30)
		self.assertEqual(found.find("Q", "Low", "B")[0], 20)
		self.assertEqual(found.find("Q", "Other", "B")[0], 10)
		self.assertEqual(found.find("Q", "Other", "C")[0], 40)

	def test_a_price_is_their_cost_their_margin_the_vat_then_the_rounding(self):
		price = margins.get_selling_price
		self.assertEqual(price(Decimal("10"), 50, "none", 8.1, False), Decimal("15.00"))
		self.assertEqual(price(Decimal("10"), 50, "none", 8.1, True), Decimal("16.22"))
		self.assertEqual(price(Decimal("10"), 50, "0.05", 8.1, True), Decimal("16.20"))
		self.assertEqual(price(Decimal("10"), 50, "1.00", 8.1, True), Decimal("16.00"))
		self.assertIsNone(price(None, 50, "none", 8.1, True))

	def test_the_prices_are_made_of_their_own_list(self):
		self.set_up_brand_and_margins()
		with self.as_user(self.buyer):
			kept = profile.read(self.customer)
			pricing = Pricing(self.customer, kept)
			cost, rate = pricing.read([self.code])[self.code]
			whole = cost * (1 + Decimal(str(rate)) / 100) if pricing.holds_vat else cost
			self.assertAlmostEqual(float(whole), RECORD_RATE, 2)
			shown = api.price_catalogue_examples(
				100, "none", 0, [{"kind": margins.PRODUCT, "target": self.variant.name, "percent": 25}]
			)
		row = next(row for row in shown["rows"] if row["percent"] == "25")
		self.assertNotEqual(row["price"], row["cost"])

	def test_the_examples_are_products_they_have_a_price_for(self):
		def names():
			return {row.name for row in choice.pick_examples([], [self.record_list])}

		self.assertEqual(names(), {self.variant.name})
		with self.as_user(self.buyer):
			self.assertEqual(len(api.price_catalogue_examples(70, "none", 0)["rows"]), 1)
		page = frappe.copy_doc(frappe.get_doc("Style Attribute Variant", self.variant.name))
		page.update({"attribute_value": "ZZ Other Colour", "route": None})
		page.insert()
		self.assertEqual(names(), {self.variant.name, page.name}, "one category fills the lines too")

	def test_a_shop_that_holds_its_vat_on_its_items_offers_it(self):
		company = get_store_company()
		account = make_tax_account(company)
		row = {"charge_type": "On Net Total", "account_head": account, "rate": 0, "description": "VAT"}
		general = {"doctype": "Sales Taxes and Charges Template", "title": "ZZ 0", "company": company}
		general = frappe.get_doc({**general, "taxes": [row]}).insert().name
		self.set_up_brand_and_margins(percent=0, with_vat=1)
		with mock.patch.object(pricing_of, "get_page_template", return_value=general):
			self.assertEqual(self.sell(), (False, 0))
			own = {"doctype": "Item Tax Template", "title": "ZZ 8.1", "company": company}
			own = frappe.get_doc({**own, "taxes": [{"tax_type": account, "tax_rate": 8.1}]}).insert().name
			self.assertEqual(self.sell(), (True, 0), "offered, and nothing to add to an item that has none")
			item = frappe.get_doc("Item", self.code)
			item.set("taxes", [{"item_tax_template": own}])
			item.save()
			self.assertEqual(self.sell(), (True, 8.1))

	def sell(self) -> tuple[bool, float]:
		"""(is VAT added to their prices, how much of it on the product of the test)."""
		with self.as_user(self.buyer):
			pricing = Pricing(self.customer, profile.read(self.customer))
			cost, rate = pricing.read([self.code])[self.code]
			sold = pricing.sell(choice.find_pages(self.only_ours())[0], cost, rate)
		self.assertEqual(sold["selling"], margins.get_selling_price(cost, 0, "none", rate, pricing.with_vat))
		return pricing.with_vat, rate

	def only_ours(self):
		return choice.only(**self.chosen)

	def test_a_margin_for_nothing_the_shop_sells_is_refused(self):
		with self.as_user(self.buyer), self.assertRaises(frappe.ValidationError):
			api.save_catalogue_margins(
				10, "none", 0, [{"kind": margins.BRAND, "target": "ZZ None", "percent": 1}]
			)

	def test_a_margin_for_a_product_taken_offline_says_which_one(self):
		rules = [{"kind": margins.PRODUCT, "target": self.variant.name, "percent": 20}]
		self.set_up_brand_and_margins(rules=rules)
		taken_off = {"is_published": 0, "display_name": "Chemise Rust"}
		frappe.db.set_value("Style Attribute Variant", self.variant.name, taken_off)
		with self.as_user(self.buyer):
			self.refuses("Chemise Rust", api.save_catalogue_margins, 70, "none", 0, rules)
			api.save_catalogue_margins(70, "none", 0, [])


class TestWhatACatalogueHolds(ResellerCase):
	def names(self, **lists):
		return {row.name for row in choice.find_pages(choice.only(**lists))}

	def test_a_category_brings_its_products_minus_those_taken_out(self):
		group = (
			frappe.db.get_value("Style Attribute Variant", self.variant.name, "item_group") or self.item_group
		)
		held = self.names(categories=[group])
		self.assertIn(self.variant.name, held)
		without = self.names(categories=[group], removed=[self.variant.name])
		self.assertEqual(held - without, {self.variant.name})
		self.assertEqual(
			choice.count_removed(choice.only(categories=[group], removed=[self.variant.name])), 1
		)

	def test_a_category_out_of_the_menu_has_one_heading(self):
		rows = [
			frappe._dict(name=name, display_name=name, item_group=group)
			for name, group in (("A", "Two"), ("B", "One"), ("C", "Two"), ("D", "Shown"), ("E", None))
		]
		ordered = choice.put_in_order(rows, {"Shown": 0})
		self.assertEqual([row.name for row in ordered], ["D", "E", "B", "A", "C"])

	def test_a_product_the_shop_does_not_show_is_in_no_choice(self):
		frappe.db.set_value("Style Attribute Variant", self.variant.name, "is_published", 0)
		self.assertEqual(self.names(products=[self.variant.name]), set())
		self.set_up_brand_and_margins()
		with self.as_user(self.buyer), self.held_back():
			with self.assertRaises(frappe.ValidationError):
				api.make_catalogue("X", self.chosen, {"format": "CSV"})

	def test_nonsense_is_refused_in_words(self):
		self.set_up_brand_and_margins()
		with self.as_user(self.buyer), self.held_back():
			for chosen in ({}, "[1]", {"products": "x"}, {"categories": [1]}):
				with self.subTest(chosen=chosen), self.assertRaises(frappe.ValidationError):
					api.make_catalogue("X", chosen, {"format": "CSV"})
			for options in ({"format": "DOC"}, {"format": "PDF", "prices": "cost"}, {"language": "xx"}):
				with self.subTest(options=options), self.assertRaises(frappe.ValidationError):
					api.make_catalogue("X", self.chosen, options)

	def test_the_page_shows_what_the_choice_holds(self):
		self.set_up_brand_and_margins()
		with self.as_user(self.buyer):
			self.assertEqual(api.read_catalogue_choice({})["count"], 0)
			shown = api.read_catalogue_choice(self.chosen)
			self.assertEqual((shown["count"], shown["products"][0]["name"]), (1, self.variant.name))
			drawn = api.preview_catalogue("Été", self.chosen, {"order_form": 1})
			self.assertIn("contents" if drawn["count"] > 3 else "products", drawn["pages"])
			self.assertNotIn("<b>du</b>", drawn["covers"]["full"])
			heads = api.preview_catalogue("Été", self.chosen, {"format": "Shopify", "prices": "both"})[
				"heads"
			]
			self.assertIn("Cost per item", heads)


class TestTheFiles(ResellerCase):
	def setUp(self):
		super().setUp()
		self.set_up_brand_and_margins()

	def test_a_csv_holds_their_prices_and_never_what_they_pay_unless_asked(self):
		row = self.make(format="CSV")
		self.assertEqual((row.status, row.reason), ("Ready", ""), row.reason)
		read = list(csv.DictReader(io.StringIO(self.read_file(row).decode())))
		mine = next(line for line in read if line["code"] == self.code)
		self.assertNotIn("purchase_price", mine)
		with self.as_user(self.buyer):
			cost = Pricing(self.customer, profile.read(self.customer)).read([self.code])[self.code][0]
		self.assertEqual(Decimal(mine["price"]), (cost * 2).quantize(Decimal("0.01")))
		both = self.make(format="CSV", prices="both")
		mine = next(
			line
			for line in csv.DictReader(io.StringIO(self.read_file(both).decode()))
			if line["code"] == self.code
		)
		self.assertAlmostEqual(float(mine["purchase_price"]), float(cost), 2)

	def test_an_excel_never_runs_what_a_name_holds(self):
		from openpyxl import load_workbook

		frappe.db.set_value("Style Attribute Variant", self.variant.name, "display_name", FORMULA)
		row = self.make(format="Excel")
		book = load_workbook(io.BytesIO(self.read_file(row)))
		cells = [cell for line in book.worksheets[0].iter_rows() for cell in line if cell.value == FORMULA]
		self.assertTrue(cells)
		self.assertEqual({cell.data_type for cell in cells}, {"s"})

	def test_nor_does_a_csv_opened_by_hand(self):
		frappe.db.set_value("Style Attribute Variant", self.variant.name, "display_name", FORMULA)
		for kind, column in (("CSV", "name"), ("Shopify", "Title")):
			row = self.make(format=kind)
			read = csv.DictReader(io.StringIO(self.read_file(row).decode()))
			self.assertIn(f"'{FORMULA}", [line[column] for line in read], kind)
		for text in ("@SUM(A1)", "+HYPERLINK(1)", "-2+3+cmd|' /C calc'!A0", "\t=1"):
			self.assertEqual(as_text(text), f"'{text}")
		for text in ("+2.00", "-5 °C", "Chemise (coton)", "", "80.00"):
			self.assertEqual(as_text(text), text)
		self.assertEqual(as_text("- Coton (100 %)"), "\u2013 Coton (100 %)")

	def test_one_that_lost_its_worker_says_so_the_same_day(self):
		row = self.make(format="CSV")
		asked = add_to_date(now_datetime(), minutes=-making.STALLED_MINUTES - 1)
		frappe.db.set_value(CATALOGUE, row.name, {"status": "Working", "creation": asked})
		said = words.describe_catalogue(words.list_catalogues(self.customer)[0])
		self.assertEqual((said["working"], said["stopped"]), (False, True))
		self.assertTrue(said["reason"])

	def test_shopify_reads_its_own_columns(self):
		row = self.make(format="Shopify", prices="both")
		read = list(csv.DictReader(io.StringIO(self.read_file(row).decode())))
		self.assertTrue(read[0]["Title"])
		mine = next(line for line in read if line["SKU"] == self.code)
		self.assertGreater(float(mine["Price"]), float(mine["Cost per item"]))

	def test_one_at_a_time_and_ten_a_day(self):
		with self.as_user(self.buyer), self.held_back():
			api.make_catalogue("One", self.chosen, {"format": "CSV"})
			with self.assertRaises(frappe.ValidationError):
				api.make_catalogue("Two", self.chosen, {"format": "CSV"})
		frappe.db.set_value(CATALOGUE, {"customer": self.customer}, "status", "Ready")
		for _count in range(making.DAILY_LIMIT):
			counter.hit("catalogues-made", self.customer, 86400)
		with self.as_user(self.buyer), self.held_back(), self.assertRaises(frappe.ValidationError):
			api.make_catalogue("Many", self.chosen, {"format": "CSV"})

	def test_cut_while_it_waits(self):
		with self.as_user(self.buyer), self.held_back():
			name = api.make_catalogue("X", self.chosen, {"format": "CSV"})["name"]
		access.cut(self.customer)
		with self.held_back(), self.as_user(self.buyer):
			making.make(name)
		self.assertEqual(frappe.db.get_value(CATALOGUE, name, ["status", "reason"]), ("Stopped", "closed"))

	def test_each_night_the_old_ones_go(self):
		row = self.make(format="CSV")
		frappe.db.set_value(
			CATALOGUE,
			row.name,
			"creation",
			add_days(now_datetime(), -making.KEEP_DAYS - 1),
			update_modified=False,
		)
		with self.held_back():
			making.clean_up()
		self.assertFalse(frappe.db.exists(CATALOGUE, row.name))
		self.assertFalse(store.exists("book", row.name, "csv"))


class TestThePdf(ResellerCase):
	def test_it_has_the_pages_it_was_counted_and_never_what_they_pay(self):
		if not pdf.is_available():
			self.skipTest("no print engine here")
		from pypdf import PdfReader

		self.set_up_brand_and_margins()
		row = self.make(format="PDF", order_form=1)
		self.assertEqual((row.status, row.reason), ("Ready", ""))
		reader = PdfReader(io.BytesIO(self.read_file(row)))
		self.assertEqual(len(reader.pages), row.pages)
		self.assertTrue(row.face)
		text = "\n".join(page.extract_text() for page in reader.pages)
		with self.as_user(self.buyer):
			cost = Pricing(self.customer, profile.read(self.customer)).read([self.code])[self.code][0]
		self.assertNotIn(f"{cost:.2f}", text)
		self.assertIn(self.code, text.replace("\n", ""))  # a long reference takes two lines
		# a sign without a letter: what is copied from the PDF, or searched in it, would be unreadable
		self.assertNotRegex(text, "[\ue000-\uf8ff]")

	def test_a_line_to_order_always_says_which_size(self):
		product = {
			"title": "Checked shirt with a very long name that no column holds",
			"option": ("Colour", "Rust"),
		}
		items = [{"code": f"SHIRT-RUST-{size}", "size": size, "selling": 66.3} for size in ("S", "XL")]
		small, large = book.get_order_lines([{**product, "items": items}], "CHF")
		self.assertTrue(small.name.endswith("…, Rust, S"), small.name)
		self.assertTrue(large.name.endswith("…, Rust, XL"), large.name)
		self.assertLessEqual(len(large.name), book.LINE_NAME + 2)
		self.assertEqual(book.name_line("Plain shirt", "S"), "Plain shirt, S")
		self.assertEqual(book.name_line("Plain shirt - Rust", "Rust, S"), "Plain shirt, Rust, S")
		self.assertEqual(book.name_line("Rust", "Rust, S"), "Rust, Rust, S")

	def test_only_the_public_pictures_of_the_site_and_its_apps_are_read(self):
		shown = "/assets/commera/images/cod.png"
		self.assertTrue(pictures.get_path(shown))
		for address in (
			"/assets/commera/../hooks.py",
			"/assets/commera/%2e%2e/hooks.py",
			"/assets/not_an_app/a.png",
			"/files/../../private/files/a.png",
			"/private/files/a.png",
			"/assets/",
			"/files/",
			"",
		):
			self.assertIsNone(pictures.get_path(address), address)
			self.assertEqual(book.at_width(address, 320), "")
		self.assertEqual(book.at_width(shown, 320), shown)

	def test_the_shops_sheet_shows_the_public_price_to_a_reseller_too(self):
		if not pdf.is_available():
			self.skipTest("no print engine here")
		from pypdf import PdfReader

		self.set_up_brand_and_margins()
		with mock.patch.object(sheet, "is_offered", return_value=False):
			self.assertEqual(self.open(f"product-sheet/{self.route}.pdf").status_code, 404)
		texts = []
		with mock.patch.object(sheet, "is_offered", return_value=True):
			for user in ("Guest", self.buyer):
				answer = self.open(f"product-sheet/{self.route}.pdf", user=user)
				self.assertEqual(answer.status_code, 200)
				texts.append(PdfReader(io.BytesIO(answer.get_data())).pages[0].extract_text())
		self.assertEqual(texts[0], texts[1])
		self.assertEqual(self.open(f"account/product-sheet/{self.route}.pdf").status_code, 404)
		self.assertEqual(
			self.open(f"account/product-sheet/{self.route}.pdf", user=self.buyer).status_code, 200
		)
		# the shop as a whole prints so many a minute: one of today is given all the same
		for _count in range(sheet.PRINTS_A_MINUTE):
			counter.hit("sheets-of-the-shop", frappe.local.site, 60)
		with mock.patch.object(sheet, "is_offered", return_value=True):
			self.assertEqual(self.open(f"product-sheet/{self.route}.pdf").status_code, 200)
			with mock.patch.object(store, "read", return_value=None):
				self.assertEqual(self.open(f"product-sheet/{self.route}.pdf").status_code, 429)

	def test_a_shop_closed_to_visitors_gives_no_sheet(self):
		path = f"product-sheet/{self.route}.pdf"
		with (
			mock.patch.object(sheet, "is_offered", return_value=True),
			mock.patch.object(sheet, "make_shops", return_value=(b"%PDF", "Chemise")),
		):
			self.assertEqual(self.open(path).status_code, 200)
			for closure in ("login", "closed", "unpublished"):
				with mock.patch(
					"commera.commera_b2b.reseller_catalogues.doors.get_closure", return_value=closure
				):
					self.assertEqual(self.open(path).status_code, 404, closure)


class TestTheLink(ResellerCase):
	def setUp(self):
		super().setUp()
		self.set_up_brand_and_margins()
		self.row = self.make(format="CSV")

	def give_link(self, **kwargs) -> str:
		with self.as_user(self.buyer):
			address = api.open_catalogue_link(self.row.name, **kwargs)["address"]
		return address.split("//", 1)[1].split("/", 1)[1]

	def test_a_stranger_opens_it_until_it_is_closed(self):
		path = self.give_link()
		page = self.open(path)
		self.assertEqual(page.status_code, 200)
		text = page.get_data(as_text=True)
		self.assertIn("Printemps", text)
		self.assertNotIn("<b>du</b>", text)
		self.assertIn("no-store", page.headers["Cache-Control"])
		self.assertEqual(self.open(f"{path}/file").get_data(), self.read_file(self.row))
		self.assertTrue(frappe.db.get_value(CATALOGUE, self.row.name, "share_opened_on"))
		with self.as_user(self.buyer):
			api.close_catalogue_link(self.row.name)
		self.assertEqual(self.open(path).status_code, 404)
		self.assertEqual(self.open(f"{path}/file").status_code, 404)

	def test_a_link_given_before_the_brand_says_who_it_is_from(self):
		frappe.db.set_value(PROFILE, {"customer": self.customer}, "brand_name", None)
		frappe.db.set_value("Customer", self.customer, "customer_name", "Comptoir du Lac")
		frappe.clear_document_cache("Customer", self.customer)
		text = self.open(self.give_link()).get_data(as_text=True)
		self.assertIn("Comptoir du Lac", text)
		self.assertNotIn("Your brand", text)

	def test_a_wrong_an_ended_and_a_cut_link_answer_alike(self):
		path = self.give_link()
		wrong = self.open(f"{share.ADDRESS}/{'x' * 32}").get_data()
		frappe.db.set_value(CATALOGUE, self.row.name, "share_until", add_days(nowdate(), -1))
		self.assertEqual(self.open(path).get_data(), wrong)
		frappe.db.set_value(CATALOGUE, self.row.name, "share_until", nowdate())
		self.assertEqual(self.open(path).status_code, 200)
		access.cut(self.customer)
		self.assertEqual(self.open(path).get_data(), wrong)
		access.give_back(self.customer)
		self.assertEqual(self.open(path).status_code, 200)

	def test_another_address_stops_the_first(self):
		first = self.give_link()
		self.assertEqual(self.give_link(days=30), first)
		second = self.give_link(renew=1)
		self.assertNotEqual(first, second)
		self.assertEqual(self.open(first).status_code, 404)

	def test_a_file_with_what_they_pay_gets_none(self):
		for prices in ("cost", "both"):
			row = self.make(format="CSV", prices=prices)
			with self.as_user(self.buyer), self.assertRaises(frappe.ValidationError):
				api.open_catalogue_link(row.name)

	def test_whoever_tries_secrets_is_slowed(self):
		answers = [self.open(f"{share.ADDRESS}/{'y' * 32}").status_code for _count in range(32)]
		self.assertEqual((answers[0], answers[-1]), (404, 429))

	def test_the_mail_is_in_their_name_and_answered_to_them(self):
		with self.as_user(self.buyer), mock.patch("frappe.sendmail") as sendmail:
			with self.assertRaises(frappe.ValidationError):
				api.send_catalogue(self.row.name, "cafe@example.com", "Voir www.ailleurs.example")
			with self.assertRaises(frappe.ValidationError):
				api.send_catalogue(self.row.name, "a@example.com, b@example.com")
			sendmail.assert_not_called()
			api.send_catalogue(self.row.name, "cafe@example.com", "Bonjour <i>vous</i>")
		sent = sendmail.call_args.kwargs
		self.assertEqual(sent["reply_to"], BRAND["contact_email"])
		body = str(sent.get("message") or sent.get("content"))
		self.assertNotIn("<i>vous</i>", body)
		self.assertIn(share.ADDRESS, body)


class TestTheFeed(ResellerCase):
	def setUp(self):
		super().setUp()
		self.set_up_brand_and_margins()

	def make_feed(self, kind="CSV", title="Ma boutique"):
		with self.held_back(), self.as_user(self.buyer):
			made = api.make_catalogue_feed(title, self.chosen, {"format": kind})
			feeds.make(made["name"])
		self.addCleanup(store.remove, "feed", made["name"])
		return made["name"], made["address"].split("//", 1)[1].split("/", 1)[1]

	def test_whoever_holds_the_address_reads_it_until_it_is_cut(self):
		name, path = self.make_feed()
		answer = self.open(path)
		self.assertEqual(answer.status_code, 200)
		self.assertIn(self.code, answer.get_data(as_text=True))
		self.assertNotIn("purchase_price", answer.get_data(as_text=True))
		again = self.open(path, headers={"If-None-Match": answer.headers["ETag"]})
		self.assertEqual(again.status_code, 304)
		self.assertTrue(frappe.db.get_value(FEED, name, "read_on"))
		access.cut(self.customer)
		self.assertEqual(self.open(path).status_code, 404)
		access.give_back(self.customer)
		self.assertEqual(self.open(path.replace(".csv", ".xml")).status_code, 404)

	def test_the_address_is_told_once_and_a_new_one_stops_it(self):
		name, path = self.make_feed()
		secret = path.split("/")[1]
		with self.as_user(self.buyer):
			self.assertNotIn(secret, frappe.as_json(api.get_catalogue_feeds()))
			self.assertNotIn(secret, frappe.as_json(frappe.db.get_value(FEED, name, "*", as_dict=True)))
			new = api.change_catalogue_feed_address(name)["address"]
		self.assertEqual(self.open(path).status_code, 404)
		self.assertEqual(self.open(new.split("//", 1)[1].split("/", 1)[1]).status_code, 200)

	def test_a_shop_for_signed_in_customers_still_gives_links_and_feeds(self):
		_name, path = self.make_feed()
		with mock.patch("commera.neo_storefront_access.get_standing_closure", return_value="login"):
			for address, closed in (
				(path, False),
				(f"{share.ADDRESS}/{'x' * 32}", False),
				("feeds/x.xml", True),
			):
				set_request(method="GET", path=f"/{address}")
				self.assertEqual(PrivateStorefrontPage(address).can_render(), closed, address)

	def test_no_other_app_answers_their_addresses_first(self):
		secret = "x" * 32
		for address in (
			f"{share.ADDRESS}/{secret}",
			f"{feeds.ADDRESS}/{secret}/products.csv",
			"product-sheet/x.pdf",
		):
			set_request(method="GET", path=f"/{address}")
			first = next(
				renderer
				for renderer in map(frappe.get_attr, frappe.get_hooks("page_renderer"))
				if renderer(address, None).can_render()
			)
			self.assertIs(first, CatalogueDoors, address)

	def test_google_reads_an_id_a_price_and_a_picture(self):
		_name, path = self.make_feed("Google")
		feed = ElementTree.fromstring(self.open(path).get_data())
		item = next(item for item in feed.iter("item"))
		space = "{http://base.google.com/ns/1.0}"
		self.assertRegex(item.find(f"{space}price").text, r"^\d+\.\d\d [A-Z]{3}$")
		self.assertTrue(item.find(f"{space}id").text)

	def test_three_at_most(self):
		for number in range(feeds.MAX_FEEDS):
			self.make_feed(title=f"N{number}")
		with self.as_user(self.buyer), self.held_back(), self.assertRaises(frappe.ValidationError):
			api.make_catalogue_feed("N4", self.chosen, {})

	def test_a_refresh_that_fails_keeps_the_last_file(self):
		name, path = self.make_feed()
		before = self.open(path).get_data()
		frappe.db.set_value("Style Attribute Variant", self.variant.name, "is_published", 0)
		with self.held_back():
			feeds.make(name)
		self.assertEqual(frappe.db.get_value(FEED, name, "reason"), "empty")
		self.assertEqual(self.open(path).get_data(), before)

	def test_one_nobody_reads_is_left_alone_at_night(self):
		name, _path = self.make_feed()
		with mock.patch.object(feeds, "queue") as queue, self.held_back():
			feeds.refresh_all()
			self.assertIn(mock.call(name), queue.call_args_list)
			frappe.db.set_value(FEED, name, {"refreshing": 1, "refresh_asked_on": now_datetime()})
			queue.reset_mock()
			feeds.refresh_all()
			self.assertNotIn(mock.call(name), queue.call_args_list, "already being made")
			frappe.db.set_value(FEED, name, "refreshing", 0)
			long_ago = add_to_date(now_datetime(), days=-feeds.UNREAD_DAYS - 1)
			frappe.db.set_value(FEED, name, {"address_given_on": long_ago, "read_on": None})
			queue.reset_mock()
			feeds.refresh_all()
			self.assertNotIn(mock.call(name), queue.call_args_list)


class TestTwoResellers(ResellerCase):
	def test_neither_reaches_what_the_other_made(self):
		self.set_up_brand_and_margins()
		row = self.make(format="CSV")
		access.give(self.strangers_customer)
		with self.held_back(), self.as_user(self.buyer):
			feed = api.make_catalogue_feed("Flux", self.chosen, {})["name"]
		calls = (
			(api.delete_catalogue, row.name),
			(api.get_catalogue_link, row.name),
			(api.open_catalogue_link, row.name),
			(api.close_catalogue_link, row.name),
			(api.make_catalogue_again, row.name),
			(api.refresh_catalogue_feed, feed),
			(api.change_catalogue_feed_address, feed),
			(api.delete_catalogue_feed, feed),
		)
		with self.as_user(self.stranger):
			self.assertEqual(api.get_catalogues(), [])
			self.assertEqual(api.get_catalogue_feeds(), [])
			for call, name in calls:
				with self.subTest(call.__name__), self.assertRaises(frappe.DoesNotExistError):
					call(name)
		path = f"account/catalogues/{row.name}/file"
		self.assertEqual(self.open(path, user=self.stranger).status_code, 404)
		self.assertEqual(self.open(path).status_code, 404)
		self.assertEqual(self.open(path, user=self.buyer).status_code, 200)
		self.assertEqual(cint(frappe.db.count(CATALOGUE, {"customer": self.strangers_customer})), 0)


PAGES = ("catalogues", "catalogue_brand", "catalogue_margins", "catalogue_feeds", "catalogue_new")


class TestThePagesOfTheAccount(ResellerCase):
	def page(self, template, user=None, **args):
		form = frappe.local.form_dict
		frappe.flags.redirect_location = None
		try:
			with self.held_back(), self.as_user(user or self.buyer):
				frappe.local.form_dict = frappe._dict(args)  # after: a session begins with an empty form
				return render_page(f"account/{template}")
		finally:
			frappe.local.form_dict = form

	def leads_to(self, address, template, user=None):
		with self.assertRaises(frappe.Redirect):
			self.page(template, user)
		self.assertTrue(frappe.flags.redirect_location.endswith(address), frappe.flags.redirect_location)

	def test_each_page_has_its_address_and_asks_who_is_there(self):
		routes = {row["template_path"]: row for row in DEFAULT_ROUTES}
		for template in PAGES:
			self.assertEqual(routes[f"pages/account/{template}.html"]["requires_auth"], 1, template)

	def test_who_may_not_make_any_is_led_to_their_account(self):
		for template in PAGES:
			with self.subTest(template):
				self.leads_to("/account", template, self.stranger)

	def test_the_first_steps_then_every_page_once_the_brand_and_the_margins_are_there(self):
		status, html = self.page("catalogues")
		self.assertEqual(status, 200)
		self.assertIn("A first catalogue", html)
		self.leads_to("/account/catalogues", "catalogue_new")
		self.set_up_brand_and_margins()
		for template in PAGES:
			with self.subTest(template):
				status, html = self.page(template)
				self.assertEqual(status, 200)
				self.assertNotIn("Comptoir <b>", html)
				self.assertIn("noindex", html)

	def test_the_list_shows_what_was_made_and_never_what_the_stranger_sees(self):
		self.set_up_brand_and_margins()
		self.make(title="Printemps d'ici", format="CSV")
		_status, html = self.page("catalogues")
		self.assertIn("Printemps d\\u0027ici", html)
		access.give(self.strangers_customer)
		_status, html = self.page("catalogues", self.stranger)
		self.assertNotIn("Printemps", html)

	def test_the_switch_of_the_order_form_shows_what_the_file_will_hold(self):
		self.set_up_brand_and_margins()
		_status, html = self.page("catalogue_new")
		self.assertRegex(html, r'"order_form": ?true')
		kept = self.make(format="CSV", order_form=0)
		_status, html = self.page("catalogue_new", **{"from": kept.name})
		self.assertRegex(html, r'"order_form": ?false')

	def test_a_cut_says_so_on_the_only_page_left(self):
		self.set_up_brand_and_margins()
		access.cut(self.customer)
		status, html = self.page("catalogues")
		self.assertEqual(status, 200)
		self.assertIn("Your catalogues are closed", html)
		self.leads_to("/account/catalogues", "catalogue_new")

	def test_one_entry_of_the_menu(self):
		def has_entry(user):
			with self.as_user(user), mock.patch.object(account_menu, "theme_draws", return_value=True):
				return "catalogues" in account_menu.get_shop_pages()

		self.assertTrue(has_entry(self.buyer))
		self.assertFalse(has_entry(self.stranger))


class TestTheSheetsOnTheProductPage(ResellerCase):
	def handle(self):
		return frappe.db.get_value("Style Attribute Variant", self.variant.name, "route").rsplit("/", 1)[-1]

	def sheets(self, user, offered):
		with self.as_user(user), mock.patch.object(pdf, "is_available", return_value=True):
			return [row["address"].split("/")[1] for row in sheet.get_product_sheets(self.handle(), offered)]

	def test_the_shops_sheet_when_offered_and_the_resellers_own_when_ready(self):
		self.assertEqual(self.sheets("Guest", True), ["product-sheet"])
		self.assertEqual(self.sheets("Guest", False), [])
		self.assertEqual(self.sheets(self.buyer, False), [])
		self.set_up_brand_and_margins()
		self.assertEqual(self.sheets(self.buyer, False), ["account"])
		self.assertEqual(self.sheets(self.buyer, True), ["product-sheet", "account"])
		access.cut(self.customer)
		self.assertEqual(self.sheets(self.buyer, False), [])


class TestTheMerchant(ResellerCase):
	def setUp(self):
		super().setUp()
		self.merchant = make_user("Commera Admin")

	def as_merchant(self, call, *args):
		with self.held_back(), self.as_user(self.merchant):
			return getattr(merchant_api, call)(*args)

	def test_only_who_runs_the_shop(self):
		calls = {
			"get_reseller_catalogue_settings": (),
			"save_reseller_catalogue_settings": (0,),
			"get_customer_catalogues": (self.customer,),
			"list_customer_catalogues": (self.customer,),
			"give_customer_catalogues": (self.customer,),
			"cut_customer_catalogues": (self.customer,),
			"restore_customer_catalogues": (self.customer,),
			"close_customer_catalogue_link": (self.customer, "x"),
			"stop_customer_catalogue_feed": (self.customer, "x"),
		}
		for user in (self.buyer, self.stranger, "Guest"):
			for name, args in calls.items():
				with (
					self.subTest(name, user=user),
					self.as_user(user),
					self.assertRaises(frappe.PermissionError),
				):
					getattr(merchant_api, name)(*args)

	def test_what_a_reseller_made_without_a_price_nor_a_margin(self):
		# With its decimal: two digits alone also turn up in the random name of a row.
		self.set_up_brand_and_margins(percent=77.7)
		row = self.make(format="CSV", title="Printemps")
		with self.held_back(), self.as_user(self.buyer):
			api.open_catalogue_link(row.name, 14)
			api.make_catalogue_feed("Flux", self.chosen, {})
		said = self.as_merchant("list_customer_catalogues", self.customer)
		self.assertEqual((said["state"], said["catalogues"], said["links"], said["feeds"]), ("open", 1, 1, 1))
		self.assertIn("Link open until", said["list"][0]["link"])
		self.assertEqual(said["feed_list"][0]["read"], "not read yet")
		kept = frappe.as_json(said)
		for hidden in ("77.7", "share_hash", "token", "percent", "margin", str(RECORD_RATE)):
			self.assertNotIn(hidden, kept)

	def test_a_link_closed_and_a_feed_stopped_are_this_customers(self):
		self.set_up_brand_and_margins()
		row = self.make(format="CSV")
		with self.held_back(), self.as_user(self.buyer):
			api.open_catalogue_link(row.name, 14)
			feed = api.make_catalogue_feed("Flux", self.chosen, {})["name"]
		for call, name in (
			("close_customer_catalogue_link", row.name),
			("stop_customer_catalogue_feed", feed),
		):
			with self.assertRaises(frappe.DoesNotExistError):
				self.as_merchant(call, self.strangers_customer, name)
		self.assertFalse(self.as_merchant("close_customer_catalogue_link", self.customer, row.name)["links"])
		self.assertFalse(
			self.as_merchant("stop_customer_catalogue_feed", self.customer, feed)["feed_list"][0]["open"]
		)

	def test_cut_then_given_back(self):
		said = self.as_merchant("cut_customer_catalogues", self.customer)
		self.assertEqual(said["state"], "cut")
		self.assertTrue(said["cut_by"] and said["cut_on"])
		self.assertIn(
			self.customer,
			[row["customer"] for row in self.as_merchant("get_reseller_catalogue_settings")["cut"]],
		)
		self.assertEqual(self.as_merchant("restore_customer_catalogues", self.customer)["state"], "open")
		self.assertEqual(
			self.as_merchant("give_customer_catalogues", self.strangers_customer)["state"], "open"
		)

	def test_the_box_of_a_group_and_the_switch_of_the_shop(self):
		with self.held_back(), self.as_user(self.merchant):
			self.assertTrue(wholesale.get_wholesale_group(self.group)["catalogues"])
			self.assertFalse(wholesale.save_wholesale_group(self.group, {"catalogues": 0})["catalogues"])
		self.assertFalse(access.is_open(self.customer))
		self.assertFalse(self.as_merchant("save_reseller_catalogue_settings", 0)["enabled"])
		self.assertTrue(self.as_merchant("save_reseller_catalogue_settings", 1)["enabled"])
