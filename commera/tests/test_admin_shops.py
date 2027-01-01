# //// Neoffice — added file (no upstream equivalent)
"""The shops screens' methods: who may, what a new shop is born with, what a save changes, what each shop sells."""

import sys
import types
from typing import ClassVar
from unittest.mock import patch

import frappe
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.model.base_document import get_controller
from frappe.utils import now_datetime, today
from frappe.utils.nestedset import get_root_of

from commera import shop as shops_module
from commera import shop_names
from commera.api.admin import catalog, shops
from commera.api.admin import closure as admin_closure
from commera.localization.market_prices import MarketPrices
from commera.platform.roles import COMMERA_ADMIN, COMMERA_USER
from commera.tests.guest_gate_support import CUSTOMER, GateCase
from commera.tests.stand_ins import stand_in
from commera.webshop_catalog.fields import install_fields

MERCHANT = "shops-merchant@example.com"
CLERK = "shops-clerk@example.com"
PROFILE = "Website Profile"
TITLE = "ZZ Screen Shop"
DOMAIN = "zz-screen.example.test"
GROUP = "ZZ Screen Resellers"
# The theme's records where the theme is not installed (CI): the fields these methods read and write.
STAND_INS = (
	("Website Profile Customer Group", True, [("customer_group", "Link", "Customer Group")]),
	("Site Language", True, [("language", "Link", "Language"), ("enabled", "Check", None)]),
	(
		PROFILE,
		False,
		[
			("title", "Data", None),
			("enabled", "Check", None),
			("website_online", "Check", None),
			("maintenance_mode", "Check", None),
			("maintenance_message", "Small Text", None),
			("maintenance_ends", "Datetime", None),
			("primary_domain", "Data", None),
			("is_default", "Check", None),
			("site_kind", "Data", None),
			("b2b_only", "Check", None),
			("allowed_customer_groups", "Table MultiSelect", "Website Profile Customer Group"),
			("default_customer_group", "Link", "Customer Group"),
			("price_list", "Link", "Price List"),
			("hide_price_for_guest", "Check", None),
			("home_page", "Data", None),
			("site_languages", "Table", "Site Language"),
			("ssl_status", "Data", None),
			("dns_checked_on", "Datetime", None),
		],
	),
)


class FakeDNS:
	"""The names of dnspython that addresses_of uses."""

	class DNSException(Exception):
		pass

	class Timeout(DNSException):
		pass

	class NXDOMAIN(DNSException):
		pass

	class NoAnswer(DNSException):
		pass

	class NoNameservers(DNSException):
		pass

	class Resolver:
		def __init__(self, filename=None):
			self.lifetime = None

	modules: ClassVar[dict] = {}


def make_module(name: str, **names) -> types.ModuleType:
	module = types.ModuleType(name)
	module.__dict__.update(names)
	return module


FakeDNS.modules = {
	"dns.exception": make_module("dns.exception", DNSException=FakeDNS.DNSException, Timeout=FakeDNS.Timeout),
	"dns.resolver": make_module(
		"dns.resolver", Resolver=FakeDNS.Resolver, NoNameservers=FakeDNS.NoNameservers
	),
}
FakeDNS.modules["dns"] = make_module(
	"dns", exception=FakeDNS.modules["dns.exception"], resolver=FakeDNS.modules["dns.resolver"]
)


def ensure_theme_stand_ins() -> list:
	created = []
	for name, is_child, fields in STAND_INS:
		if frappe.db.exists("DocType", name):
			continue
		frappe.get_doc(
			{
				"doctype": "DocType",
				"name": name,
				"module": "Commera",
				"custom": 1,
				"istable": int(is_child),
				"autoname": None if is_child else "field:title",
				"naming_rule": None if is_child else "By fieldname",
				"fields": [
					{"fieldname": field, "fieldtype": kind, "label": field.replace("_", " ").title()}
					| ({"options": options} if options else {})
					for field, kind, options in fields
				],
				"permissions": [{"role": "System Manager", "read": 1, "write": 1, "create": 1}],
			}
		).insert(ignore_permissions=True)
		created.append(name)
	return created


class ShopScreenCase(GateCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		cls.stand_ins = ensure_theme_stand_ins()
		install_fields()
		frappe.db.commit()

	@classmethod
	def tearDownClass(cls):
		frappe.db.rollback()
		for name, *_rest in reversed(STAND_INS):
			if name in cls.stand_ins:
				frappe.delete_doc("DocType", name, force=True, ignore_permissions=True)
		frappe.db.commit()
		super().tearDownClass()

	def setUp(self):
		super().setUp()
		for user, role in ((MERCHANT, COMMERA_ADMIN), (CLERK, COMMERA_USER)):
			create_user(user, role)
		if not frappe.db.exists("Customer Group", GROUP):
			group = {"doctype": "Customer Group", "customer_group_name": GROUP, "is_group": 0}
			frappe.get_doc(group).insert(ignore_permissions=True)
		frappe.set_user(MERCHANT)

	def make_shop(self, title=TITLE, domain=DOMAIN, **values):
		return shops.create_shop(title, domain, **values)


class TestWhoRunsTheShops(ShopScreenCase):
	def test_the_shop_admin_needs_no_system_manager(self):
		self.assertNotIn("System Manager", frappe.get_roles())
		made = self.make_shop()

		self.assertTrue(made["created"])
		self.assertIn(TITLE, [row["name"] for row in shops.get_shops()["shops"]])
		self.assertEqual(shops.save_shop(TITLE, {"hide_prices": 1})["hide_prices"], True)

	def test_a_commera_user_reads_and_changes_nothing(self):
		self.make_shop()
		frappe.set_user(CLERK)

		self.assertEqual(shops.get_shop(TITLE)["title"], TITLE)
		for call in (
			lambda: self.make_shop("ZZ Other", "zz-other.example.test"),
			lambda: shops.save_shop(TITLE, {"title": "Taken"}),
			lambda: shops.put_site_online(TITLE),
			lambda: shops.check_shop_domain(TITLE),
		):
			self.assertRaises(frappe.PermissionError, call)

	def test_a_buyer_reads_nothing(self):
		frappe.set_user(CUSTOMER)

		for call in (shops.get_shops, shops.get_shop_choices, lambda: shops.get_shop(TITLE)):
			self.assertRaises(frappe.PermissionError, call)

	def test_without_the_theme_the_screens_hide_and_nothing_is_written(self):
		with patch.object(shops_module, "has_profiles", return_value=False):
			self.assertEqual(shops.get_shops(), {"available": False})
			self.assertRaises(frappe.ValidationError, self.make_shop)
			self.assertRaises(frappe.ValidationError, shops.get_shop_choices)


class TestMakingAndChangingAShop(ShopScreenCase):
	def test_a_new_shop_is_born_offline_with_what_was_chosen(self):
		made = self.make_shop(domain="WWW.ZZ-Screen.example.test", catalogue="chosen")

		self.assertEqual(
			(made["state"], made["domain"], made["domain_state"], made["catalogue"], made["products"]),
			("offline", DOMAIN, "unchecked", "chosen", 0),
		)
		self.assertEqual(
			(made["audience"], made["price_label"], made["is_main"]), ("everyone", "public", False)
		)

	def test_a_name_or_a_domain_already_taken_is_refused(self):
		self.make_shop()

		for title, domain in ((TITLE, "zz-second.example.test"), ("ZZ Second", DOMAIN)):
			self.assertRaises(frappe.ValidationError, self.make_shop, title, domain)
		for domain in ("https://zz-third.example.test", "zz-third.example.test/shop", ""):
			self.assertRaises(frappe.ValidationError, self.make_shop, "ZZ Third", domain)

	def test_an_address_half_typed_does_not_take_the_shop_off_its_own(self):
		self.make_shop()

		for domain in ("x", "zz-moved", "zz moved.example.test", "zz-moved..test", ".test"):
			with self.subTest(domain=domain), self.assertRaises(frappe.ValidationError):
				shops.save_shop(TITLE, {"domain": domain})
		self.assertEqual(shops.get_shop(TITLE)["domain"], DOMAIN)

	def test_a_name_wider_than_its_field_is_refused_in_words(self):
		self.make_shop()
		for call in (
			lambda: self.make_shop("Z" * 141, "zz-long.example.test"),
			lambda: shops.save_shop(TITLE, {"title": "Z" * 141}),
		):
			with self.assertRaisesRegex(frappe.ValidationError, "140 characters at most"):
				call()

		self.assertEqual(shops.save_shop(TITLE, {"title": "Z" * 140})["name"], "Z" * 140)

	def test_a_shop_for_businesses_needs_an_admitted_group(self):
		self.assertRaises(frappe.ValidationError, self.make_shop, audience="business")

		made = self.make_shop(audience="business", groups=[GROUP])
		self.assertEqual((made["audience"], made["groups"]), ("business", [GROUP]))
		self.assertRaises(frappe.ValidationError, shops.save_shop, TITLE, {"groups": []})

	def test_a_save_changes_only_what_it_was_sent(self):
		self.make_shop(audience="business", groups=[GROUP], catalogue="chosen")

		saved = shops.save_shop(TITLE, {"hide_prices": 1, "new_account_group": GROUP, "languages": ["fr"]})

		self.assertEqual(
			(saved["audience"], saved["groups"], saved["catalogue"], saved["domain"], saved["hide_prices"]),
			("business", [GROUP], "chosen", DOMAIN, True),
		)
		self.assertEqual((saved["new_account_group"], saved["language_codes"]), (GROUP, ["fr"]))
		self.assertRaises(frappe.ValidationError, shops.save_shop, TITLE, {"is_default": 1})

	def test_a_new_name_renames_the_shop_and_what_names_it_follows(self):
		renamed = "ZZ Screen Shop Renamed"
		self.make_shop()
		name = "zz-screen-named"
		fields = [
			(doctype, field)
			for doctype, field in shop_names.SHOP_NAME_FIELDS
			if frappe.db.has_column(doctype, field)
		]
		self.assertIn(("Commera Partner Access", "shop"), fields)
		for doctype, field in fields:
			frappe.get_doc({"doctype": doctype, "name": name, field: TITLE}).db_insert()

		saved = shops.save_shop(TITLE, {"title": renamed, "hide_prices": 1})

		self.assertEqual((saved["name"], saved["title"], saved["hide_prices"]), (renamed, renamed, True))
		self.assertFalse(frappe.db.exists(PROFILE, TITLE))
		for doctype, field in fields:
			with self.subTest(doctype=doctype):
				self.assertEqual(frappe.db.get_value(doctype, name, field), renamed)

	def test_a_shop_a_partner_reads_is_not_deleted(self):
		self.make_shop()
		access = {"doctype": "Commera Partner Access", "name": "zz-screen-partner", "shop": TITLE}
		frappe.get_doc(access | {"status": "Active"}).db_insert()

		with self.assertRaises(frappe.LinkExistsError) as refused:
			shop_names.refuse_while_cited(frappe.get_doc(PROFILE, TITLE))
		self.assertIn("zz-screen-partner", str(refused.exception))

		frappe.db.set_value("Commera Partner Access", "zz-screen-partner", "status", "Refused")
		shop_names.refuse_while_cited(frappe.get_doc(PROFILE, TITLE))

	def test_the_name_of_another_shop_is_refused(self):
		self.make_shop()
		self.make_shop("ZZ Second", "zz-second.example.test")

		self.assertRaises(frappe.ValidationError, shops.save_shop, TITLE, {"title": "ZZ Second"})
		self.assertEqual(shops.save_shop(TITLE, {"title": TITLE})["name"], TITLE)

	def test_a_new_domain_has_not_been_checked(self):
		self.make_shop()
		frappe.db.set_value(PROFILE, TITLE, "ssl_status", "Active")
		self.assertEqual(shops.get_shop(TITLE)["domain_state"], "ok")

		saved = shops.save_shop(TITLE, {"domain": "zz-moved.example.test"})

		self.assertEqual((saved["domain_state"], saved["https"]), ("unchecked", False))

	def test_a_domain_changed_on_the_desk_has_not_been_checked(self):
		self.make_shop()
		found = {"ssl_status": "Active", "dns_checked_on": now_datetime()}
		frappe.db.set_value(PROFILE, TITLE, found)

		doc = frappe.get_doc(PROFILE, TITLE)
		doc.hide_price_for_guest = 1
		shops.save_profile(doc)
		self.assertEqual(shops.get_shop(TITLE)["domain_state"], "ok")

		doc.primary_domain = "zz-moved.example.test"
		shops.save_profile(doc)
		moved = shops.get_shop(TITLE)
		self.assertEqual((moved["domain_state"], moved["domain_checked_on"]), ("unchecked", None))

	def test_a_price_list_that_does_not_sell_is_refused(self):
		self.make_shop()

		self.assertRaises(frappe.ValidationError, shops.save_shop, TITLE, {"price_list": "ZZ No Such List"})
		self.assertIsNone(shops.save_shop(TITLE, {"price_list": None})["price_list"])

	def test_the_main_shop_keeps_the_public_price(self):
		self.make_shop()
		name = self.make_list("ZZ Screen Rates")
		self.assertEqual(shops.save_shop(TITLE, {"price_list": name})["price_list"], name)

		frappe.db.set_value(PROFILE, TITLE, "is_default", 1)

		shop = shops.get_shop(TITLE)
		self.assertEqual((shop["price_list"], shop["price_label"]), (None, "public"))
		other = self.make_list("ZZ Screen Other Rates")
		self.assertRaises(frappe.ValidationError, shops.save_shop, TITLE, {"price_list": other})

	def test_a_list_no_market_sells_in_is_refused(self):
		self.make_shop()
		name = self.make_list("ZZ Screen Yen", "JPY")

		self.assertRaises(frappe.ValidationError, shops.save_shop, TITLE, {"price_list": name})

		frappe.db.set_value(PROFILE, TITLE, "price_list", name)
		self.assertEqual(shops.get_shop(TITLE)["price_label"], "public")

	def test_the_kind_of_the_site_follows_whom_it_is_open_to(self):
		self.make_shop()
		self.assertEqual(frappe.db.get_value(PROFILE, TITLE, "site_kind"), "B2C")

		shops.save_shop(TITLE, {"audience": "business", "groups": [GROUP]})
		self.assertEqual(frappe.db.get_value(PROFILE, TITLE, "site_kind"), "B2B")

	def test_a_group_of_groups_admitted_from_the_desk_is_kept(self):
		self.make_shop(audience="business", groups=[GROUP])
		above = get_root_of("Customer Group")
		self.assertRaises(frappe.ValidationError, shops.save_shop, TITLE, {"groups": [above]})

		doc = frappe.get_doc(PROFILE, TITLE)
		doc.append("allowed_customer_groups", {"customer_group": above})
		shops.save_profile(doc)

		saved = shops.save_shop(TITLE, {"groups": [GROUP, above]})
		self.assertEqual(saved["groups"], [GROUP, above])

	def test_what_cannot_be_read_is_refused(self):
		self.make_shop()

		for values in ("{not json", "[1]", '"text"'):
			with self.subTest(values=values):
				self.assertRaises(frappe.ValidationError, shops.save_shop, TITLE, values)
		self.assertRaises(frappe.ValidationError, shops.save_shop, TITLE, {"languages": "fr"})

	def make_list(self, title: str, currency: str | None = None) -> str:
		values = {"doctype": "Price List", "price_list_name": title, "selling": 1, "enabled": 1}
		values["currency"] = currency or MarketPrices.of(None).currency
		return frappe.get_doc(values).insert(ignore_permissions=True).name

	def test_the_choices_of_the_selectors(self):
		choices = shops.get_shop_choices()

		self.assertIn(GROUP, choices["customer_groups"])
		self.assertIn(choices["new_customer_group"], choices["customer_groups"])
		self.assertTrue(choices["price_lists"] and choices["public_price_label"])
		self.assertEqual(sorted(choices["languages"][0]), ["code", "name"])


class TestTheStateOfAShop(ShopScreenCase):
	def setUp(self):
		super().setUp()
		self.make_shop()
		# The theme's guard of going online (a published page, a home that resolves) is the theme's to prove.
		self.guard = patch.object(get_controller(PROFILE), "_validate_can_go_online", create=True)
		self.guard_mock = self.guard.start()
		self.addCleanup(self.guard.stop)

	def test_the_website_first_then_the_shop(self):
		self.assertEqual(shops.get_shop(TITLE)["state"], "offline")
		self.assertEqual(shops.put_site_online(TITLE)["state"], "open")

		admin_closure.close_shop(TITLE, "<b>Back Monday</b>")
		sheet = shops.get_shop(TITLE)
		self.assertEqual(
			(sheet["state"], sheet["closed"]),
			("closed", {"by": "shop", "message": "Back Monday", "ends": None}),
		)

		frappe.db.set_value(PROFILE, TITLE, "maintenance_mode", 1)
		self.assertEqual(shops.get_shop(TITLE)["state"], "maintenance")
		self.assertEqual(shops.put_site_online(TITLE)["state"], "closed")


class TestWhatAShopSells(ShopScreenCase):
	def test_a_chosen_catalogue_counts_the_products_listed_for_it(self):
		self.make_shop(catalogue="chosen")
		self.assertEqual(shops.get_shop(TITLE)["products"], 0)

		self.list_for(TITLE)

		shop = shops.get_shop(TITLE)
		self.assertEqual((shop["products"], shop["card"]["products_on_sale"]), (1, 1))

	def test_an_archived_product_is_not_counted(self):
		self.make_shop()
		before = shops.get_shop(TITLE)

		catalog.update_product(self.variant.item_style, disabled=1)

		after = shops.get_shop(TITLE)
		self.assertEqual(after["products"], before["products"] - 1)
		self.assertEqual(after["card"]["products_on_sale"], before["card"]["products_on_sale"] - 1)

	def test_a_whole_catalogue_leaves_out_what_another_shop_keeps(self):
		self.make_shop()
		everything = shops.get_shop(TITLE)["products"]
		self.assertGreaterEqual(everything, 1)

		self.list_for("ZZ Another Shop")

		self.assertEqual(shops.get_shop(TITLE)["products"], everything - 1)

	def test_the_card_counts_the_resellers_who_have_an_account(self):
		self.make_shop(audience="business", groups=[GROUP])
		self.assertEqual(shops.get_shop(TITLE)["card"]["resellers"], 0)

		frappe.set_user("Administrator")
		customer = frappe.get_doc({"doctype": "Customer", "customer_name": "ZZ Screen Reseller"})
		customer.customer_group = GROUP
		customer.append("portal_users", {"user": CUSTOMER})
		customer.insert(ignore_permissions=True)
		frappe.set_user(MERCHANT)

		self.assertEqual(shops.get_shop(TITLE)["card"]["resellers"], 1)

	def test_the_main_shop_counts_the_orders_of_the_web_alone(self):
		if not frappe.get_meta("Sales Order").has_field(shops_module.STAMP_FIELD):
			self.skipTest("an order says its shop with the theme's field")
		self.make_shop()
		frappe.db.set_value(PROFILE, {"is_default": 1}, "is_default", 0)
		frappe.db.set_value(PROFILE, TITLE, "is_default", 1)
		before = shops.get_shop(TITLE)["card"]["orders_this_month"]

		for kind in ("Sales", "Shopping Cart"):
			row = {"doctype": "Sales Order", "name": f"ZZ-SCREEN-{kind}", "order_type": kind}
			frappe.get_doc(row | {"docstatus": 1, "transaction_date": today()}).db_insert()

		self.assertEqual(shops.get_shop(TITLE)["card"]["orders_this_month"], before + 1)

	def list_for(self, shop: str) -> None:
		row = {"doctype": shops.LISTING, "parent": self.variant.name, "parenttype": shops.PAGE}
		frappe.get_doc(row | {"parentfield": "custom_shops", "shop": shop}).db_insert()


class TestTheDomainOfAShop(ShopScreenCase):
	def check(self, theirs: set, held=(), ours=(), certificate=True, complete=True, own="own.test") -> dict:
		"""Check the shop's domain: it answers `theirs`, the machine holds `held`, its own name `own` answers `ours`."""
		if not frappe.db.exists(PROFILE, TITLE):
			self.make_shop()

		def answer_for(name):
			return (theirs, complete) if name == DOMAIN else (set(ours), True)

		with (
			patch.object(shops, "addresses_of", side_effect=answer_for),
			patch.object(shops, "own_host", return_value=own),
			patch.object(shops, "holds_a_public_address", return_value=bool(held)),
			patch.object(shops, "is_carried_here", side_effect=lambda address: address in held),
			patch.object(shops, "has_certificate", return_value=certificate) as probe,
		):
			answer = shops.check_shop_domain(TITLE)
		self.probed = probe.call_args_list
		return answer

	def test_a_domain_nobody_checked_is_not_said_to_connect(self):
		before = shops.get_shops()["totals"]["to_connect"]
		made = self.make_shop()

		self.assertEqual((made["domain_state"], made["domain_checked_on"]), ("unchecked", None))
		self.assertEqual(shops.get_shops()["totals"]["to_connect"], before)

		self.check({"192.0.2.99"}, held={"192.0.2.10"})
		listed = next(row for row in shops.get_shops()["shops"] if row["name"] == TITLE)
		self.assertEqual(listed["domain_state"], "to_connect")
		self.assertTrue(listed["domain_checked_on"])
		self.assertEqual(shops.get_shops()["totals"]["to_connect"], before + 1)

	def test_a_domain_on_an_address_of_this_machine(self):
		answer = self.check({"192.0.2.10"}, held={"192.0.2.10"})

		self.assertEqual((answer["domain_state"], answer["https"], answer["message"]), ("ok", True, ""))
		self.assertTrue(answer["domain_checked_on"])
		self.assertEqual(shops.get_shop(TITLE)["domain_state"], "ok")

	def test_a_domain_on_the_floating_address_of_this_server(self):
		answer = self.check({"192.0.2.10"}, ours={"192.0.2.10"})

		self.assertEqual((answer["domain_state"], answer["https"]), ("ok", True))

	def test_a_domain_that_leads_elsewhere_is_never_connected_to(self):
		answer = self.check({"192.0.2.99"}, held={"192.0.2.10"}, ours={"192.0.2.10"})

		self.assertEqual((answer["domain_state"], answer["https"]), ("to_connect", False))
		self.assertIn(DOMAIN, answer["message"])
		self.assertEqual(self.probed, [])

	def test_a_domain_without_address_is_to_connect(self):
		self.assertEqual(self.check(set())["domain_state"], "to_connect")
		self.assertEqual(self.probed, [])

	def test_an_address_of_the_domain_that_leads_elsewhere_loses_visitors(self):
		answer = self.check({"192.0.2.10", "2001:db8::99"}, held={"192.0.2.10"})

		self.assertEqual(answer["domain_state"], "to_connect")

	def test_a_domain_is_no_proof_of_itself(self):
		"""The server's own name, moved to another host: nothing here says whether that address is this server's."""
		self.make_shop()

		answer = self.check({"192.0.2.99"}, ours={"192.0.2.99"}, own=DOMAIN)

		self.assertEqual((answer["domain_state"], answer["domain_checked_on"]), ("unchecked", None))
		self.assertEqual(
			self.check({"192.0.2.99"}, held={"192.0.2.10"}, own=DOMAIN)["domain_state"], "to_connect"
		)

	def test_a_silent_name_service_changes_nothing(self):
		self.check({"192.0.2.10"}, held={"192.0.2.10"})
		known = shops.get_shop(TITLE)

		for theirs in (set(), {"2001:db8::99"}):
			with self.subTest(theirs=theirs):
				answer = self.check(theirs, held={"192.0.2.10"}, complete=False)

				self.assertEqual((answer["domain_state"], answer["https"]), ("ok", True))
				self.assertEqual(answer["domain_checked_on"], known["domain_checked_on"])
				self.assertTrue(answer["message"])

	def test_a_machine_without_https_says_nothing_of_the_certificate(self):
		with patch.object(shops.socket, "create_connection", side_effect=ConnectionRefusedError):
			self.assertRaises(shops.NoAnswer, shops.has_certificate, DOMAIN)

	def test_a_name_service_that_times_out_is_not_a_missing_address(self):
		self.assertEqual(self.ask({"A": self.dns.Timeout, "AAAA": self.dns.Timeout}), (set(), False))
		self.assertEqual(self.ask({"A": self.dns.NXDOMAIN, "AAAA": self.dns.NXDOMAIN}), (set(), True))
		self.assertEqual(self.ask({"A": ["9.9.9.9"], "AAAA": self.dns.Timeout}), ({"9.9.9.9"}, False))
		self.assertEqual(self.ask({"A": ["9.9.9.9"], "AAAA": self.dns.NoAnswer}), ({"9.9.9.9"}, True))

	def test_a_certificate_not_ready_is_an_error(self):
		answer = self.check({"192.0.2.10"}, held={"192.0.2.10"}, certificate=False)

		self.assertEqual((answer["domain_state"], answer["https"]), ("error", False))
		self.assertTrue(answer["message"])

	def test_the_servers_own_hosts_file_is_not_believed(self):
		"""The system's resolver answers 127.0.1.1 for the server's own name: no loopback is ever an address."""
		answers = {"A": ["127.0.1.1", "10.0.0.5", "9.9.9.9"], "AAAA": ["::1"]}

		self.assertEqual(self.ask(answers), ({"9.9.9.9"}, True))

	def ask(self, answers: dict) -> tuple:
		"""addresses_of with a name service that gives `answers`: addresses, or the error it raises."""

		def resolve(_resolver, _host, kind):
			if isinstance(answers[kind], list):
				return [frappe._dict(address=address) for address in answers[kind]]
			raise answers[kind]

		# //// Neoffice — read once, before the stand-in modules are in place: read again after, they pass for the real ones.
		service = self.dns
		with (
			stand_in(service.modules),
			patch.object(service.Resolver, "resolve", resolve, create=True),
		):
			return shops.addresses_of(DOMAIN)

	@property
	def dns(self):
		"""dnspython, or its few names where the theme, which brings it, is not installed (CI)."""
		try:
			import dns.exception
			import dns.resolver
		except ImportError:
			return FakeDNS
		names = ("NXDOMAIN", "NoAnswer", "Resolver")
		found = {name: getattr(dns.resolver, name) for name in names}
		return frappe._dict(found, Timeout=dns.exception.Timeout, modules={})

	def test_the_night_checks_every_shop_and_survives_one_that_fails(self):
		self.make_shop()
		seen = []

		def look(name):
			seen.append(name)
			if name == TITLE:
				raise ValueError("no network")

		with (
			patch.object(shops, "check_domain", side_effect=look),
			patch.object(frappe.db, "commit"),
			patch.object(frappe.db, "rollback"),
			patch.object(frappe, "log_error") as logged,
		):
			shops.check_shop_domains()
		self.assertEqual(
			sorted(seen), sorted(frappe.get_all(PROFILE, {"primary_domain": ["is", "set"]}, pluck="name"))
		)
		self.assertEqual(logged.call_count, 1)


class TestHomeSaysWhetherVisitorsReachTheShop(ShopScreenCase):
	def test_home_says_what_closes_the_shop_of_its_address(self):
		from commera.api.admin.home import get_home
		from commera.tests.shop_support import leave_shop, use_shop

		self.make_shop()
		use_shop(self, TITLE)
		said = get_home()["closure"]
		self.assertEqual((said["shop"], said["closed"]["by"]), (TITLE, "site_offline"))

		with patch.object(get_controller(PROFILE), "_validate_can_go_online", create=True):
			shops.put_site_online(TITLE)
		self.assertIsNone(admin_closure.get_closure()["closed"])
		admin_closure.close_shop()
		self.assertEqual(admin_closure.get_closure()["closed"]["by"], "every_shop")

		leave_shop(self)
		with patch.object(shops_module, "get_default_name", return_value=TITLE):
			self.assertEqual(admin_closure.get_closure()["shop"], TITLE)
		with patch.object(shops_module, "get_default_name", return_value=""):
			self.assertIsNone(admin_closure.get_closure()["shop"])
