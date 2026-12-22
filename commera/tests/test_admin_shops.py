# //// Neoffice — added file (no upstream equivalent)
"""The shops screens' methods: who may, what a new shop is born with, what a save changes, what each shop sells."""

from unittest.mock import patch

import frappe
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.model.base_document import get_controller

from commera import shop as shops_module
from commera.api.admin import shops
from commera.roles import COMMERA_ADMIN, COMMERA_USER
from commera.tests.guest_gate_support import CUSTOMER, GateCase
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


def ensure_theme_stand_ins() -> list:
	created = []
	for name, is_child, fields in STAND_INS:
		if frappe.db.exists("DocType", name):
			continue
		frappe.get_doc(
			{
				"doctype": "DocType",
				"name": name,
				"module": "Commera Ecommerce",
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
			lambda: shops.set_shop_state(TITLE, "offline"),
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
			("offline", DOMAIN, "to_connect", "chosen", 0),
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
		cart = frappe.get_doc({"doctype": "Commera Cart", "name": "zz-screen-cart", "shop": TITLE})
		cart.db_insert()

		saved = shops.save_shop(TITLE, {"title": renamed, "hide_prices": 1})

		self.assertEqual((saved["name"], saved["title"], saved["hide_prices"]), (renamed, renamed, True))
		self.assertFalse(frappe.db.exists(PROFILE, TITLE))
		self.assertEqual(frappe.db.get_value("Commera Cart", cart.name, "shop"), renamed)

	def test_the_name_of_another_shop_is_refused(self):
		self.make_shop()
		self.make_shop("ZZ Second", "zz-second.example.test")

		self.assertRaises(frappe.ValidationError, shops.save_shop, TITLE, {"title": "ZZ Second"})
		self.assertEqual(shops.save_shop(TITLE, {"title": TITLE})["name"], TITLE)

	def test_a_new_domain_is_to_connect_again(self):
		self.make_shop()
		frappe.db.set_value(PROFILE, TITLE, "ssl_status", "Active")
		self.assertEqual(shops.get_shop(TITLE)["domain_state"], "ok")

		saved = shops.save_shop(TITLE, {"domain": "zz-moved.example.test"})

		self.assertEqual((saved["domain_state"], saved["https"]), ("to_connect", False))

	def test_a_price_list_that_does_not_sell_is_refused(self):
		self.make_shop()

		self.assertRaises(frappe.ValidationError, shops.save_shop, TITLE, {"price_list": "ZZ No Such List"})
		self.assertIsNone(shops.save_shop(TITLE, {"price_list": None})["price_list"])

	def test_the_choices_of_the_selectors(self):
		choices = shops.get_shop_choices()

		self.assertIn(GROUP, choices["customer_groups"])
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

	def test_online_maintenance_and_offline(self):
		self.assertEqual(shops.set_shop_state(TITLE, "online")["state"], "online")

		closed = shops.set_shop_state(TITLE, "maintenance", "<b>Back Monday</b>")
		self.assertEqual(
			(closed["state"], closed["maintenance"]), ("maintenance", {"on": True, "message": "Back Monday"})
		)

		self.assertEqual(shops.set_shop_state(TITLE, "offline")["state"], "offline")
		self.assertRaises(frappe.ValidationError, shops.set_shop_state, TITLE, "closed")


class TestWhatAShopSells(ShopScreenCase):
	def test_a_chosen_catalogue_counts_the_products_listed_for_it(self):
		self.make_shop(catalogue="chosen")
		self.assertEqual(shops.get_shop(TITLE)["products"], 0)

		self.list_for(TITLE)

		shop = shops.get_shop(TITLE)
		self.assertEqual((shop["products"], shop["card"]["products_on_sale"]), (1, 1))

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

	def list_for(self, shop: str) -> None:
		row = {"doctype": shops.LISTING, "parent": self.variant.name, "parenttype": shops.PAGE}
		frappe.get_doc(row | {"parentfield": "custom_shops", "shop": shop}).db_insert()


class TestTheDomainOfAShop(ShopScreenCase):
	def check(self, mine: set, theirs: set, certificate: bool = True) -> dict:
		self.make_shop()
		host = shops.own_host()
		with (
			patch.object(shops, "addresses_of", side_effect=lambda name: mine if name == host else theirs),
			patch.object(shops, "has_certificate", return_value=certificate) as probe,
		):
			answer = shops.check_shop_domain(TITLE)
		self.probed = probe.call_args_list
		return answer

	def test_a_domain_that_leads_here_with_its_certificate(self):
		answer = self.check({"192.0.2.10"}, {"192.0.2.10"})

		self.assertEqual(answer, {"domain_state": "ok", "https": True, "message": ""})
		self.assertEqual(shops.get_shop(TITLE)["domain_state"], "ok")

	def test_a_domain_that_leads_elsewhere_is_never_connected_to(self):
		answer = self.check({"192.0.2.10"}, {"10.0.0.5"})

		self.assertEqual((answer["domain_state"], answer["https"]), ("to_connect", False))
		self.assertIn(DOMAIN, answer["message"])
		self.assertEqual(self.probed, [])

	def test_a_certificate_not_ready_is_an_error(self):
		answer = self.check({"192.0.2.10"}, {"192.0.2.10"}, certificate=False)

		self.assertEqual((answer["domain_state"], answer["https"]), ("error", False))
		self.assertTrue(answer["message"])
