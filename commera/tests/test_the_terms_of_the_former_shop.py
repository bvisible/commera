# //// Neoffice — added file (no upstream equivalent)
"""The terms of sale of the shop Commera replaces: its takeover read a list of settings that forgot them, and the tests that
answered in place of that list said all was well. Here the former settings are saved, then read by the takeover itself."""

import ast
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_field
from frappe.tests.utils import FrappeTestCase
from frappe.utils import set_request
from frappe.website.serve import get_response

from commera.api.storefront.browser_checkout import generate_quotation_for_cart
from commera.checkout.quotation import get_cart_quotation
from commera.commera_b2b import terms
from commera.patches import bring_back_the_terms_of_the_former_shop
from commera.tests.test_the_welcome_before_the_takeover import BUYER, FORMER, MERCHANT, SETTINGS, WelcomeCase
from commera.webshop_catalog import former_shop, migration

ADDRESSES = ("/terms-and-conditions", "/cgv")


class TermsOfTheFormerShopCase(WelcomeCase):
	def setUp(self):
		super().setUp()
		if not frappe.get_meta(FORMER).has_field("checkout_cgv"):  # the stand-in of the former settings
			field = {"fieldname": "checkout_cgv", "fieldtype": "Link", "options": "Terms and Conditions"}
			create_custom_field(FORMER, {**field, "label": "Terms of Sale"})
		frappe.db.set_single_value(SETTINGS, terms.SETTING, None)
		self.former = self.make_terms("Exchanged within 14 days.")
		frappe.db.set_single_value(FORMER, "checkout_cgv", self.former)
		self.forget()

	def make_terms(self, text) -> str:
		title = f"ZZ Terms {frappe.generate_hash(length=8)}"
		record = {"doctype": "Terms and Conditions", "title": title, "selling": 1, "terms": f"<p>{text}</p>"}
		return frappe.get_doc(record).insert(ignore_permissions=True).name

	def name_terms(self, name):
		"""The merchant names them in his settings, or takes them away."""
		with self.run_as(MERCHANT):
			settings = frappe.get_doc(SETTINGS)
			settings.set(terms.SETTING, name)
			settings.save()

	def get_terms(self):
		return frappe.db.get_single_value(SETTINGS, terms.SETTING)

	def ask(self, address):
		"""The page a visitor gets there, sent on or not: a site that still has the former shop sends one address to the other."""
		with self.run_as("Guest"):
			set_request(method="GET", path=address)
			page = get_response()
		return self.ask(page.headers["Location"]) if page.status_code == 301 else page

	def leave_as_before(self):
		"""The journal of a takeover that could not read the terms, and did not know it had to look again."""
		journal = migration.get_journal()
		self.assertIn(terms.SETTING, journal["settings_seen"])
		journal["settings"].pop(terms.SETTING, None)
		journal.pop(former_shop.TERMS_LOOKED_AT, None)
		migration.save_journal(journal)
		frappe.db.set_single_value(SETTINGS, terms.SETTING, None)
		self.forget()

	def update(self):
		bring_back_the_terms_of_the_former_shop.execute()
		self.forget()


class TestTheTermsComeOver(TermsOfTheFormerShopCase):
	def test_the_buyer_reads_them_at_their_addresses_and_accepts_them_before_he_orders(self):
		self.welcome()
		self.take_over()
		self.assertEqual(self.get_terms(), self.former)
		frappe.db.set_single_value(SETTINGS, "storefront_published", 1)
		for address in ADDRESSES:
			with self.subTest(address):
				page = self.ask(address)
				self.assertEqual(page.status_code, 200)
				self.assertIn("Exchanged within 14 days.", page.get_data(as_text=True))

		with self.run_as(BUYER):
			generate_quotation_for_cart({"items": [{"variant": {"item_code": self.plain}, "qty": 1}]})
			# What each way to pay calls first.
			unread = (terms.require_accepted_terms, get_cart_quotation())
			self.assertRaisesRegex(frappe.ValidationError, "accept the terms", *unread)
			with patch.object(frappe.local, "request_ip", "192.0.2.7", create=True):
				terms.accept_terms()
			terms.require_accepted_terms(get_cart_quotation())
		order = self.order()
		self.assertEqual(order.tc_name, self.former)
		self.assertIn("Exchanged within 14 days.", order.terms)

	def test_a_former_shop_without_terms_asks_for_none(self):
		frappe.db.set_single_value(FORMER, "checkout_cgv", None)
		self.welcome()
		self.take_over()
		self.assertIsNone(terms.get_checkout_terms())
		self.assertTrue(self.order().name)

	def test_what_the_merchant_took_away_stays_away(self):
		self.welcome()
		self.take_over()
		self.name_terms(None)
		self.replay()
		self.update()
		self.assertFalse(self.get_terms())

	def test_a_rollback_takes_them_back(self):
		self.welcome()
		self.take_over()
		self.roll_back()
		self.assertFalse(self.get_terms())
		self.take_over()
		self.assertEqual(self.get_terms(), self.former)


class TestAShopTakenOverWithoutThem(TermsOfTheFormerShopCase):
	def setUp(self):
		super().setUp()
		self.welcome()
		self.take_over()
		self.leave_as_before()

	def test_the_next_takeover_or_an_update_brings_them_and_it_can_be_undone(self):
		for again in (self.replay, self.update):
			with self.subTest(again.__name__):
				again()
				self.assertEqual(self.get_terms(), self.former)
				self.roll_back()
				self.assertFalse(self.get_terms())
				self.take_over()
				self.leave_as_before()

	def test_his_own_terms_are_kept(self):
		his = self.make_terms("No exchange.")
		self.name_terms(his)
		self.replay()
		self.update()
		self.assertEqual(self.get_terms(), his)
		self.name_terms(None)
		self.replay()
		self.assertFalse(self.get_terms())

	def test_the_page_he_wrote_since_at_the_address_is_kept(self):
		page = {"doctype": "Web Page", "title": "ZZ Terms", "route": terms.ROUTE, "published": 1}
		page = frappe.get_doc(
			{**page, "content_type": "HTML", "main_section_html": "<p>His page.</p>"}
		).insert()
		self.update()
		self.assertFalse(self.get_terms())
		page.delete()
		self.replay()
		self.assertFalse(self.get_terms())

	def test_they_are_brought_once(self):
		self.update()
		self.name_terms(None)
		self.replay()
		self.update()
		self.assertFalse(self.get_terms())

	def test_a_shop_not_taken_over_yet_waits_for_its_takeover(self):
		migration.save_journal({})
		self.update()
		self.assertFalse(self.get_terms())
		self.assertEqual(migration.get_journal(), {})


class Asked(dict):
	"""The former settings, all empty, that note the name of each one asked for."""

	def __init__(self):
		self.names = set()

	def get(self, name, default=None):
		self.names.add(name)
		return default

	def __contains__(self, name):
		self.names.add(name)
		return False


class TestEveryFormerSettingWritten(FrappeTestCase):
	"""A name the takeover reads and `FORMER_SETTINGS` lacks is always empty: the choice is lost in silence."""

	def test_the_names_written_in_the_code(self):
		read = {}
		for path in Path(migration.__file__).parent.glob("*.py"):
			for node in ast.walk(ast.parse(path.read_text(encoding="utf-8"))):
				if name := self.get_name_read(node):
					read.setdefault(name, f"{path.name}:{node.lineno}")
		self.assertIn("price_list", read)
		self.assertEqual({name: at for name, at in read.items() if name not in migration.FORMER_SETTINGS}, {})

	def get_name_read(self, node):
		"""`webshop.get("x")`, `webshop["x"]` and `"x" in webshop`."""
		if isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute) and node.args:
			owner, name = (node.func.value if node.func.attr == "get" else None), node.args[0]
		elif isinstance(node, ast.Subscript):
			owner, name = node.value, node.slice
		elif isinstance(node, ast.Compare) and isinstance(node.ops[0], ast.In):
			owner, name = node.comparators[0], node.left
		else:
			return None
		is_former = isinstance(owner, ast.Name) and owner.id == "webshop"
		return name.value if is_former and isinstance(name, ast.Constant) else None


class TestEveryFormerSettingRead(TermsOfTheFormerShopCase):
	def test_the_names_the_takeover_asks_for_as_it_runs(self):
		asked = Asked()
		with patch.object(migration, "get_webshop_settings", return_value=asked):
			migration.run_settings({}, [], {})
			migration.show_attribute_filters()
		self.assertIn("enable_price_filter", asked.names)
		self.assertEqual(asked.names - set(migration.FORMER_SETTINGS), set())
