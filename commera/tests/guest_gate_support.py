# //// Neoffice — added file (no upstream equivalent)
"""Fixtures of the visitor-rules tests (guest_gates.py): a published product, the merchant's choices in Commera Settings
(the cart's switch in the webshop's settings), and the three identities a rule is proved with."""

import ast
import re
from pathlib import Path
from unittest.mock import patch

import frappe
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.utils import set_request
from frappe.website.serve import get_response

from commera import guest_gates, merchant_feed_rules, neo_storefront_access
from commera.platform.roles import COMMERA_ADMIN
from commera.storefront import access as storefront_access
from commera.storefront.cache import bump_epochs
from commera.tests import webshop_stand_ins
from commera.tests.webshop_catalog_support import IsolatedOnboarding
from commera.webshop_catalog.fields import install_fields

PACKAGE = Path(__file__).resolve().parents[1]
CUSTOMER = "gate-customer@example.com"
STAFF = "gate-staff@example.com"
VISITOR = "Guest"
IDENTITIES = (VISITOR, CUSTOMER, STAFF)
# The feed as a merchant who turned it on, with no token, has it (merchant_feed_rules.get_settings).
OPEN_FEED = {"on": True, "token": "", "second_hand": True, "weight": True}
PRODUCT = "Style Attribute Variant"
# Who the merchant shows prices to (guest_gates.PRICES_OPTIONS).
EVERYONE, SIGNED_IN, NOBODY = (
	guest_gates.PRICES_EVERYONE,
	guest_gates.PRICES_SIGNED_IN,
	guest_gates.PRICES_NOBODY,
)
DOMAINS = ("catalog", "shop", "prices", "stock", "discounts")
PRICE = 4321.5
SALE_PRICE = 3210.25
# A price printed in any of the ways a page prints one: 4321.50, 4,321.50, 4 321,50, a Swiss apostrophe, "price": 4321.5.
PRICE_DIGITS = r"4[\u2019'\u00a0\u202f ,.]?321|3[\u2019'\u00a0\u202f ,.]?210"
# A date and time as a sitemap or a feed prints it (2099-12-31T10:25:04.321000, with its offset when it has one): the seconds and
# the microseconds can spell the digits of a price, and no price is written inside a date.
TIMESTAMP = r"\d{4}-\d{2}-\d{2}[T ]\d{2}:\d{2}:\d{2}(?:\.\d+)?(?:Z|[+-]\d{2}:\d{2})?"


def prints_a_price(text: str) -> bool:
	"""Whether `text` prints a price of the test product, in any notation, outside the dates it carries."""
	return bool(re.search(PRICE_DIGITS, re.sub(TIMESTAMP, " ", text)))


def find_customer_methods() -> set[str]:
	"""Every method of Commera whitelisted for signed-in people and for no visitor."""
	found = set()
	for path in PACKAGE.rglob("*.py"):
		parts = path.relative_to(PACKAGE).parts
		if "tests" in parts or path.name.startswith("test_"):
			continue
		module = ".".join((*parts[:-1], path.stem))
		for node in ast.walk(ast.parse(path.read_text())):
			if not isinstance(node, ast.FunctionDef):
				continue
			marks = [ast.unparse(decorator) for decorator in node.decorator_list]
			if any("whitelist" in mark.split("(")[0] and "allow_guest=True" not in mark for mark in marks):
				found.add(f"commera.{module}.{node.name}")
	return found


def set_gate(**values) -> None:
	"""Set the merchant's choices for the rest of the test."""
	for fieldname, value in values.items():
		frappe.db.set_single_value(guest_gates.SETTINGS, fieldname, value)
	frappe.clear_document_cache(guest_gates.SETTINGS, guest_gates.SETTINGS)
	frappe.db.value_cache.pop(guest_gates.SETTINGS, None)
	guest_gates.reset()
	bump_epochs(*DOMAINS, immediate=True)


def get_page_of_the_shop(user: str, path: str, home: str = "index", **asked):
	"""The answer to a request on a site whose home is the shop's (or the page `home`), whatever else the site holds (a website
	of its own, the old shop): `get_response` alone runs neither the guards nor the routing that come first (hooks.py, before_request)."""
	frappe.set_user(user)
	frappe.local.form_dict.update(asked)  # set_user forgets them
	set_request(method="GET", path=path)
	neo_storefront_access.install_site_search_guard()
	with patch("frappe.website.path_resolver.get_home_page", return_value=home):
		return get_response()


class GateCase(IsolatedOnboarding):
	"""One published product of two sizes at PRICE, in stock, and the three identities. The merchant's choices start
	off, so a test turns on the one it proves."""

	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.created_stand_ins = webshop_stand_ins.ensure()
		install_fields("shop_rules")
		guest_gates.reset()

	@classmethod
	def tearDownClass(cls):
		super().tearDownClass()
		webshop_stand_ins.drop(cls.created_stand_ins)
		guest_gates.reset()

	def setUp(self):
		super().setUp()
		frappe.local.lang = "en"
		self.addCleanup(frappe.set_user, "Administrator")
		self.addCleanup(guest_gates.reset)
		self.addCleanup(bump_epochs, *DOMAINS, immediate=True)
		guest_gates.reset()
		# //// Neoffice — the feed answers whatever the merchant's Google settings say: these tests prove the visitor rules
		feed_settings = patch.object(merchant_feed_rules, "get_settings", return_value=OPEN_FEED)
		feed_settings.start()
		self.addCleanup(feed_settings.stop)
		create_user(STAFF, COMMERA_ADMIN)
		create_user(CUSTOMER, "Customer")
		frappe.db.set_value("User", CUSTOMER, "user_type", "Website User")
		for item_code in self.size_item_codes:
			self.set_price(item_code, PRICE)
			self.set_sale_price(item_code, SALE_PRICE)
			frappe.get_doc(
				{"doctype": "Bin", "item_code": item_code, "warehouse": self.warehouse, "actual_qty": 5}
			).insert(ignore_permissions=True)
		frappe.db.set_value(PRODUCT, self.variant.name, "is_published", 1)
		frappe.db.set_single_value("Commera Settings", "storefront_published", 1)
		# The gift card of the site is sold at its amounts, whatever the lists of a test.
		frappe.db.set_single_value("Commera Gift Card Settings", "gift_card_item", None)
		self.forget_settings()
		set_gate(
			custom_prices_shown=EVERYONE,
			custom_login_required=0,
			custom_quote_mode=0,
			custom_maintenance=0,
		)
		self.route = frappe.db.get_value(PRODUCT, self.variant.name, "route")

	def set_sale_price(self, item_code, rate):
		price = frappe.new_doc("Item Price")
		price.item_code = item_code
		price.price_list = self.sale_price_list
		price.price_list_rate = rate
		price.insert()

	def as_user(self, user: str) -> None:
		frappe.set_user(user)


def offer_quotes_to_visitors(case) -> None:
	"""A visitor asks for a quote behind the anti-robot check of the theme (guest_forms.py). A site without the theme
	offers him none: the tests that read a page of the shop read it as where the theme is."""
	from types import SimpleNamespace

	from commera import guest_forms
	from commera.b2b import quote_requests

	guarded = SimpleNamespace(**{**vars(guest_forms), "are_offered": lambda: True})
	patcher = patch.object(quote_requests, "guest_forms", guarded)
	patcher.start()
	case.addCleanup(patcher.stop)
