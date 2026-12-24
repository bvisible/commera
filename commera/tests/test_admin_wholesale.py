# //// Neoffice — added file (no upstream equivalent)
"""The wholesale page and the customer's card: what a group is given, what a customer gets from it, who may change it."""

from unittest.mock import Mock, patch
from urllib.parse import quote

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_fields
from frappe.utils import add_days, getdate, nowdate
from frappe.utils.nestedset import get_root_of

from commera import shop as shops_module
from commera.api.admin import b2b, customers, shops, wholesale
from commera.api.admin.payments import save_payment_integration
from commera.api.admin.settings import get_advanced_settings
from commera.api.storefront.wholesale import apply_for_b2b
from commera.b2b import card
from commera.b2b import groups as wholesale_groups
from commera.commera_b2b.customizations import CUSTOM_FIELDS as B2B_FIELDS
from commera.commera_b2b.method_rules import ACCOUNT_SETTINGS
from commera.commera_b2b.offline import ACCOUNT, TRANSFER, set_order_payment_terms
from commera.commera_ecommerce.customizations import CUSTOM_FIELDS as SHOP_FIELDS
from commera.shipping.customizations import CUSTOM_FIELDS as SHIPPING_FIELDS
from commera.shipping.pricing import get_enabled_services
from commera.tests.guest_gate_support import CUSTOMER
from commera.tests.test_admin_shops import CLERK, GROUP, MERCHANT, TITLE, ShopScreenCase
from commera.tests.test_delivery_audience import keep_option_to, make_group, make_option

HOTELS = "ZZ Screen Hotels"
OTHERS = "ZZ Screen Others"
TRANSFER_SETTINGS = "Transfer Before Shipping Payment Settings"


class WholesaleCase(ShopScreenCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		for doctype, fields in (
			("Customer", SHOP_FIELDS),
			("Customer Group", B2B_FIELDS),
			("Commera Settings", B2B_FIELDS),
			("Shipping Service", SHIPPING_FIELDS),
		):
			create_custom_fields({doctype: fields[doctype]}, update=True)
		frappe.db.commit()

	def setUp(self):
		super().setUp()
		frappe.set_user("Administrator")
		self.addCleanup(get_enabled_services.clear_cache)
		for name in (HOTELS, OTHERS):
			make_group(name, get_root_of("Customer Group"))
		for slug in ("transfer_before_shipping", "on_account"):
			save_payment_integration(slug, 1, {})
		self.wholesale_list = self.make_list("ZZ Screen Wholesale")
		self.hotel_list = self.make_list("ZZ Screen Hotel Rates")
		self.set_commera(b2b_enabled=1, b2b_default_price_list=None)
		self.keep_method_to(TRANSFER_SETTINGS)
		self.keep_method_to(ACCOUNT_SETTINGS)
		frappe.set_user(MERCHANT)

	def set_commera(self, **values):
		frappe.db.set_single_value("Commera Settings", values)
		frappe.clear_document_cache("Commera Settings", "Commera Settings")

	def make_list(self, title: str, currency: str | None = None) -> str:
		values = {"doctype": "Price List", "price_list_name": title, "selling": 1, "enabled": 1}
		currency = currency or card.MarketPrices.of(None).currency
		return frappe.get_doc(values | {"currency": currency}).insert(ignore_permissions=True).name

	def keep_method_to(self, settings_doctype: str, *groups):
		settings = frappe.get_single(settings_doctype)
		settings.set("neo_shops", [])
		settings.set("neo_customer_groups", [{"customer_group": group} for group in groups])
		settings.save(ignore_permissions=True)

	def make_buyer(self, group=HOTELS, **values) -> str:
		row = {"doctype": "Customer", "customer_name": "ZZ Screen Hotel", "customer_group": group}
		return frappe.get_doc(row | values).insert(ignore_permissions=True).name

	def row_of(self, group: str) -> dict:
		return next(row for row in wholesale.get_wholesale()["groups"] if row["group"] == group)


class TestTheGroupsOfThePage(WholesaleCase):
	def test_a_group_is_put_on_the_page_and_taken_off(self):
		self.assertNotIn(HOTELS, wholesale_groups.get_groups())

		page = wholesale.add_wholesale_group(HOTELS)
		self.assertIn(HOTELS, [row["group"] for row in page["groups"]])
		self.assertEqual(page["totals"]["groups"], len(page["groups"]))

		page = wholesale.remove_wholesale_group(HOTELS)
		self.assertNotIn(HOTELS, [row["group"] for row in page["groups"]])
		self.assertRaises(frappe.ValidationError, wholesale.add_wholesale_group, "ZZ no such group")

	def test_a_group_a_shop_admits_is_on_the_page_until_the_shop_lets_it_go(self):
		self.make_shop(audience="business", groups=[GROUP])

		self.assertEqual(self.row_of(GROUP)["group"], GROUP)
		with self.assertRaises(frappe.ValidationError) as refused:
			wholesale.remove_wholesale_group(GROUP)
		self.assertIn(TITLE, str(refused.exception))

	def test_a_group_of_groups_shows_the_groups_that_hold_customers(self):
		above, below = self.make_family()
		self.assertRaises(frappe.ValidationError, wholesale.add_wholesale_group, above)
		self.assertRaises(frappe.ValidationError, wholesale.save_wholesale_group, above, {"payment_days": 10})
		self.make_shop(audience="business", groups=[GROUP])
		doc = frappe.get_doc(shops.PROFILE, TITLE)
		doc.append("allowed_customer_groups", {"customer_group": above})
		shops.save_profile(doc)

		shown = wholesale_groups.get_groups()

		self.assertIn(below, shown)
		self.assertNotIn(above, shown)
		self.assertRaises(frappe.ValidationError, wholesale.remove_wholesale_group, below)

	def test_an_invoice_at_once_is_refused_under_a_group_that_asks_a_transfer(self):
		above, below = self.make_family()
		frappe.db.set_value("Customer Group", above, wholesale_groups.FIRST_ORDER_FIELD, 1)
		self.assertEqual(wholesale.get_wholesale_group(below)["first_order"], "transfer_first")

		with self.assertRaises(frappe.ValidationError) as refused:
			wholesale.save_wholesale_group(below, {"first_order": "invoice_now"})
		self.assertIn(above, str(refused.exception))
		self.assertEqual(
			wholesale.save_wholesale_group(below, {"first_order": "transfer_first"})["first_order"],
			"transfer_first",
		)

	def test_a_payment_on_receipt_is_saved(self):
		saved = wholesale.save_wholesale_group(HOTELS, {"payment_days": 0})

		self.assertEqual((saved["payment_days"], saved["payment_label"]), (0, "On receipt of the invoice"))

	def test_a_list_no_market_sells_in_is_refused(self):
		name = self.make_list("ZZ Screen Yen", "JPY")

		self.assertRaises(
			frappe.ValidationError, wholesale.save_wholesale_group, HOTELS, {"price_list": name}
		)
		self.assertRaises(
			frappe.ValidationError, wholesale.save_wholesale_settings, {"default_wholesale_list": name}
		)
		# The ERP's own choice for the group is not the page's to throw away.
		frappe.db.set_value("Customer Group", HOTELS, "default_price_list", name)
		saved = wholesale.save_wholesale_group(HOTELS, {"price_list": name, "payment_days": 10})
		self.assertEqual(frappe.db.get_value("Customer Group", HOTELS, "default_price_list"), name)
		self.assertIsNone(saved["price_list"], "nobody is charged that list: the group pays the public price")
		wholesale.save_wholesale_group(HOTELS, {"price_list": None, "payment_days": 12})
		self.assertEqual(frappe.db.get_value("Customer Group", HOTELS, "default_price_list"), name)
		self.set_commera(b2b_default_price_list=name)
		self.assertIsNone(wholesale.get_wholesale()["default_wholesale_list"])

	def make_family(self) -> tuple:
		frappe.set_user("Administrator")
		above = make_group("ZZ Screen Chains", get_root_of("Customer Group"))
		frappe.db.set_value("Customer Group", above, "is_group", 1)
		below = make_group("ZZ Screen Chain Hotels", above)
		frappe.set_user(MERCHANT)
		return above, below

	def test_a_save_changes_the_list_and_the_terms_it_was_sent(self):
		saved = wholesale.save_wholesale_group(
			HOTELS, {"price_list": self.hotel_list, "payment_days": 17, "first_order": "transfer_first"}
		)
		self.assertEqual(
			(saved["price_list"], saved["payment_days"], saved["payment_label"], saved["first_order"]),
			(self.hotel_list, 17, "17 days net", "transfer_first"),
		)
		template = frappe.db.get_value("Customer Group", HOTELS, "payment_terms")

		wholesale.save_wholesale_group(OTHERS, {"payment_days": "17"})
		self.assertEqual(frappe.db.get_value("Customer Group", OTHERS, "payment_terms"), template)

		saved = wholesale.save_wholesale_group(HOTELS, {"payment_days": None})
		self.assertEqual(
			(saved["price_list"], saved["payment_days"], saved["first_order"]),
			(self.hotel_list, None, "transfer_first"),
		)

	def test_terms_in_several_payments_are_named_and_not_counted_in_days(self):
		frappe.set_user("Administrator")
		template = frappe.new_doc("Payment Terms Template")
		template.template_name = "ZZ Half and half"
		for days in (10, 40):
			row = {"invoice_portion": 50, "due_date_based_on": "Day(s) after invoice date"}
			template.append("terms", row | {"credit_days": days})
		template.insert()
		frappe.db.set_value("Customer Group", HOTELS, "payment_terms", template.name)
		frappe.set_user(MERCHANT)

		group = wholesale.get_wholesale_group(HOTELS)

		self.assertEqual((group["payment_days"], group["payment_label"]), (None, template.name))

	def test_what_cannot_be_saved_is_refused(self):
		for values in (
			{"price_list": "ZZ no such list"},
			{"payment_days": -1},
			{"payment_days": "ten"},
			{"payment_days": 1.5},
			{"payment_days": 366},
			{"first_order": "later"},
			{"customers": 3},
			{},
		):
			with self.subTest(values=values):
				self.assertRaises(frappe.ValidationError, wholesale.save_wholesale_group, HOTELS, values)


class TestWhatAGroupIsOffered(WholesaleCase):
	def test_the_boxes_of_the_methods_say_it(self):
		frappe.set_user("Administrator")
		self.keep_method_to(ACCOUNT_SETTINGS, HOTELS)
		self.keep_method_to(TRANSFER_SETTINGS, HOTELS, OTHERS)
		frappe.set_user(MERCHANT)
		with patch.object(wholesale_groups, "get_groups", return_value=[HOTELS, OTHERS]):
			hotels = self.scopes(wholesale.get_wholesale_group(HOTELS)["payments"])
			others = self.scopes(wholesale.get_wholesale_group(OTHERS)["payments"])

		self.assertEqual((hotels[ACCOUNT], hotels[TRANSFER]), ("business_only", "both_groups"))
		self.assertEqual((others.get(ACCOUNT), others[TRANSFER]), (None, "both_groups"))

	def test_the_table_names_only_what_is_kept_to_someone(self):
		wholesale.add_wholesale_group(HOTELS)
		self.assertNotIn(TRANSFER, self.row_of(HOTELS)["payments"])

		frappe.set_user("Administrator")
		self.keep_method_to(TRANSFER_SETTINGS, HOTELS)
		frappe.set_user(MERCHANT)
		self.assertIn(TRANSFER, self.row_of(HOTELS)["payments"])

	def test_a_delivery_kept_to_a_group_is_not_the_others(self):
		frappe.set_user("Administrator")
		mine, everyone = make_option("ZZ Screen Truck"), make_option("ZZ Screen Post")
		keep_option_to(mine, groups=[HOTELS])
		get_enabled_services.clear_cache()
		frappe.set_user(MERCHANT)

		hotels = self.scopes(wholesale.get_wholesale_group(HOTELS)["deliveries"])
		others = self.scopes(wholesale.get_wholesale_group(OTHERS)["deliveries"])

		self.assertEqual((hotels[mine], hotels[everyone]), ("group", "everyone"))
		self.assertNotIn(mine, others)

	def scopes(self, offers: list) -> dict:
		return {offer["name"]: offer["scope"] for offer in offers}


class TestTheChoicesAndTheRequests(WholesaleCase):
	def test_the_choices_of_the_page(self):
		page = wholesale.save_wholesale_settings(
			{"order_reference_required": True, "default_wholesale_list": self.wholesale_list}
		)
		self.assertEqual(page["default_wholesale_list"], self.wholesale_list)
		self.assertTrue(page["settings"]["order_reference_required"])

		page = wholesale.save_wholesale_settings(frappe.as_json({"order_reference_required": False}))
		self.assertFalse(page["settings"]["order_reference_required"])
		# Who may ask for a quote is chosen for every buyer at once, in the settings of the checkout.
		self.assertNotIn("quotes", page["settings"])
		for values in ({"quotes": True}, {"default_wholesale_list": "ZZ no such list"}, {"b2b_enabled": 0}):
			self.assertRaises(frappe.ValidationError, wholesale.save_wholesale_settings, values)

	def test_the_page_shows_what_is_saved_when_the_cache_kept_the_former_settings(self):
		former = frappe.get_doc("Commera Settings")
		former.update({"custom_account_request_emails": "former@example.com", "b2b_require_po_number": 1})
		self.set_commera(custom_account_request_emails=None, b2b_require_po_number=0)
		read_cached = frappe.get_cached_doc

		def read_former(*args, **kwargs):
			return former if args[:1] == ("Commera Settings",) else read_cached(*args, **kwargs)

		with (
			patch.object(wholesale, "theme_installed", return_value=True),
			patch.object(frappe, "get_cached_doc", side_effect=read_former),
		):
			settings = wholesale.get_wholesale()["settings"]
		self.assertEqual((settings["request_recipients"], settings["order_reference_required"]), ("", False))

	def test_the_shop_chooses_who_is_told_of_a_request(self):
		self.set_commera(custom_account_request_emails=None, custom_shop_notice_emails=None)
		with (
			patch.object(wholesale, "theme_installed", return_value=True),
			patch("commera.b2b.visitor_request.read_contact_address", return_value="contact@example.com"),
		):
			settings = wholesale.get_wholesale()["settings"]
			self.assertEqual(settings["request_recipients"], "")
			self.assertEqual(settings["request_recipients_default"], "contact@example.com")
			# The shop's own notices first: a request without its own addresses is one of them.
			self.set_commera(custom_shop_notice_emails="shop@example.com, second@example.com")
			settings = wholesale.get_wholesale()["settings"]
			self.assertEqual(settings["request_recipients_default"], "shop@example.com, second@example.com")

			typed = " Pro@example.com;second@example.com\npro@example.com, "
			settings = wholesale.save_wholesale_settings({"request_recipients": typed})["settings"]
			self.assertEqual(settings["request_recipients"], "Pro@example.com, second@example.com")
			self.assertEqual(
				frappe.db.get_single_value("Commera Settings", "custom_account_request_emails"),
				"Pro@example.com, second@example.com",
			)

			for refused in ("pro@example.com, somebody", ", ".join(f"p{n}@example.com" for n in range(11))):
				self.assertRaises(
					frappe.ValidationError, wholesale.save_wholesale_settings, {"request_recipients": refused}
				)
			settings = wholesale.save_wholesale_settings({"order_reference_required": True})["settings"]
			self.assertEqual(settings["request_recipients"], "Pro@example.com, second@example.com")
			settings = wholesale.save_wholesale_settings({"request_recipients": ""})["settings"]
			self.assertEqual(settings["request_recipients"], "")

	def test_who_is_told_is_set_on_this_page_alone(self):
		# The advanced settings write what they are given: a wrong address would pass there unseen.
		shown = [
			field["fieldname"] for group in get_advanced_settings()["groups"] for field in group["fields"]
		]
		self.assertTrue(shown)
		self.assertNotIn("custom_account_request_emails", shown)

	def test_a_shop_where_nothing_files_a_request_has_nobody_to_choose(self):
		with (
			patch("commera.b2b.visitor_request.theme_installed", return_value=False),
			patch.object(wholesale, "theme_installed", return_value=False),
		):
			settings = wholesale.get_wholesale()["settings"]
		self.assertIsNone(settings["request_recipients"])
		self.assertIsNone(settings["request_recipients_default"])

	def ask(self, customer, company="ZZ Hotel Company", tell=None):
		"""CUSTOMER asks for a business account from the shop's own form; `tell` stands for the theme's notice."""
		with (
			self.set_user(CUSTOMER),
			patch("commera.api.storefront.wholesale.get_existing_party_ref", return_value=None),
			patch(
				"commera.api.storefront.wholesale.get_party",
				return_value=frappe.get_doc("Customer", customer),
			),
			patch.object(shops_module, "get_profile", return_value={"name": TITLE}),
			patch("commera.b2b.visitor_request.theme_installed", return_value=True),
			patch.dict(
				"sys.modules",
				{"neoffice_theme.b2b_requests": Mock(announce_customer_application=tell or Mock())},
			),
		):
			return apply_for_b2b(company)["status"]

	def a_buyer_with_an_account(self, **values):
		frappe.set_user("Administrator")
		return self.make_buyer(portal_users=[{"user": CUSTOMER}], **values)

	def test_the_shop_is_told_once_of_a_signed_in_customer_s_request(self):
		customer = self.a_buyer_with_an_account(customer_name="ZZ Screen Hotel & Spa / Nord")
		tell = Mock()
		self.assertEqual(self.ask(customer, tell=tell), "Pending")
		self.assertEqual(self.ask(customer, "Another name", tell=tell), "Pending")
		tell.assert_called_once()
		told = tell.call_args.kwargs
		self.assertEqual(
			(told["customer"], told["company_name"], told["email"]), (customer, "ZZ Hotel Company", CUSTOMER)
		)
		# The page of the shop where the merchant answers, whatever the customer is called.
		request = quote(f"customer:{customer}", safe="")
		self.assertEqual(told["path"], f"/commera/customers?tab=b2b_pending&request={request}")
		self.assertNotIn(" ", told["path"])
		self.assertTrue(told["may_open"](MERCHANT))
		self.assertFalse(told["may_open"](CUSTOMER))

	def test_an_approved_customer_tells_nobody_and_a_refused_one_who_asks_again_does(self):
		customer = self.a_buyer_with_an_account(commera_b2b_status="Approved")
		tell = Mock()
		self.assertEqual(self.ask(customer, tell=tell), "Approved")
		tell.assert_not_called()
		frappe.db.set_value("Customer", customer, "commera_b2b_status", "Rejected")
		self.assertEqual(self.ask(customer, tell=tell), "Pending")
		tell.assert_called_once()

	def test_a_notice_that_fails_does_not_cost_the_request(self):
		customer = self.a_buyer_with_an_account()
		with patch.object(frappe, "log_error") as logged:
			self.assertEqual(self.ask(customer, tell=Mock(side_effect=RuntimeError("no mail"))), "Pending")
		logged.assert_called_once()
		self.assertEqual(frappe.db.get_value("Customer", customer, "commera_b2b_status"), "Pending")

	def test_a_request_says_who_asked_when_and_where(self):
		customer = self.a_buyer_with_an_account()
		self.assertEqual(self.ask(customer), "Pending")
		frappe.set_user(MERCHANT)

		request = next(row for row in wholesale.get_account_requests() if row["customer"] == customer)

		self.assertEqual(
			(request["title"], request["received"][:10], request["shop"]),
			("ZZ Hotel Company", nowdate(), TITLE),
		)
		listed = [row["customer"] for row in wholesale.get_wholesale()["requests"]]
		self.assertIn(customer, listed)

	def test_a_commera_user_and_a_buyer_change_nothing(self):
		for user in (CLERK, CUSTOMER):
			frappe.set_user(user)
			for call in (
				lambda: wholesale.save_wholesale_group(HOTELS, {"payment_days": 10}),
				lambda: wholesale.add_wholesale_group(HOTELS),
				lambda: wholesale.remove_wholesale_group(HOTELS),
				lambda: wholesale.save_wholesale_settings({"order_reference_required": 1}),
				lambda: wholesale.save_wholesale_settings({"request_recipients": "x@example.com"}),
			):
				self.assertRaises(frappe.PermissionError, call)
		# The page tells who the customers are: the shop's staff without the right to read them does not open it.
		for user in (CLERK, CUSTOMER, "Guest"):
			frappe.set_user(user)
			for call in (
				wholesale.get_wholesale,
				wholesale.get_account_requests,
				lambda: wholesale.get_wholesale_group(HOTELS),
			):
				self.assertRaises(frappe.PermissionError, call)


class TestTheCardOfACustomer(WholesaleCase):
	def test_the_list_comes_from_the_customer_then_the_group_then_the_shop_then_the_default(self):
		self.make_shop(audience="business", groups=[HOTELS])
		frappe.set_user("Administrator")
		customer = self.make_buyer()
		frappe.set_user(MERCHANT)
		self.assertIsNone(self.list_of(customer))

		wholesale.save_wholesale_settings({"default_wholesale_list": self.wholesale_list})
		self.assertEqual(self.list_of(customer), {"name": self.wholesale_list, "from": "default"})
		shops.save_shop(TITLE, {"price_list": self.wholesale_list})
		self.assertEqual(self.list_of(customer), {"name": self.wholesale_list, "from": "shop"})
		wholesale.save_wholesale_group(HOTELS, {"price_list": self.hotel_list})
		self.assertEqual(self.list_of(customer), {"name": self.hotel_list, "from": "group"})
		b2b.save_customer_b2b(customer, "Approved", self.wholesale_list)
		self.assertEqual(self.list_of(customer), {"name": self.wholesale_list, "from": "customer"})

	def test_the_list_of_the_group_is_enough_to_approve(self):
		frappe.set_user("Administrator")
		customer = self.make_buyer()
		frappe.set_user(MERCHANT)
		self.assertRaises(frappe.ValidationError, b2b.save_customer_b2b, customer, "Approved")

		wholesale.save_wholesale_group(HOTELS, {"price_list": self.hotel_list})

		self.assertEqual(b2b.save_customer_b2b(customer, "Approved")["b2b_status"], "Approved")
		self.assertEqual(self.list_of(customer), {"name": self.hotel_list, "from": "group"})

	def test_a_waiting_request_is_approved_in_one_click_with_the_default_list(self):
		"""The card names the list they will be charged once approved: it named none, and hid « Approve »."""
		customer = self.make_waiting_buyer()
		self.assertIsNone(self.list_of(customer))

		wholesale.save_wholesale_settings({"default_wholesale_list": self.wholesale_list})
		named = self.list_of(customer)
		self.assertEqual(named, {"name": self.wholesale_list, "from": "default"})

		approved = b2b.save_customer_b2b(customer, "Approved")
		self.assertEqual((approved["b2b_status"], approved["price_list_effective"]), ("Approved", named))

		refused = b2b.save_customer_b2b(customer, "Rejected")
		self.assertIsNone(refused["price_list_effective"])

	def test_every_list_the_card_names_is_enough_to_approve(self):
		self.make_shop(audience="business", groups=[HOTELS])
		shops.save_shop(TITLE, {"price_list": self.hotel_list})
		of_the_shop = self.make_waiting_buyer()
		of_their_own = self.make_waiting_buyer(
			customer_name="ZZ Screen Inn", default_price_list=self.wholesale_list
		)

		for customer, named in (
			(of_the_shop, {"name": self.hotel_list, "from": "shop"}),
			(of_their_own, {"name": self.wholesale_list, "from": "customer"}),
		):
			with self.subTest(named=named):
				self.assertEqual(self.list_of(customer), named)
				self.assertEqual(b2b.save_customer_b2b(customer, "Approved")["price_list_effective"], named)

	def test_the_store_s_own_list_is_the_public_price(self):
		frappe.set_user("Administrator")
		customer = self.make_buyer()
		public = card.MarketPrices.of(None).sale_price_list
		frappe.db.set_value("Customer Group", HOTELS, "default_price_list", public)
		frappe.clear_document_cache("Customer Group", HOTELS)
		frappe.set_user(MERCHANT)

		self.assertIsNone(self.list_of(customer))

	def test_the_terms_of_the_invoice_method_come_before_the_group_s(self):
		frappe.set_user("Administrator")
		customer = self.make_buyer(commera_b2b_status="Approved")
		self.keep_method_to(ACCOUNT_SETTINGS, HOTELS)
		frappe.set_user(MERCHANT)
		wholesale.save_wholesale_group(HOTELS, {"payment_days": 14, "first_order": "invoice_now"})
		self.assertEqual(b2b.get_customer_b2b(customer)["payment_label"], "14 days net")
		self.assertIsNone(wholesale.get_wholesale()["invoice_method"]["payment_label"])

		frappe.set_user("Administrator")
		settings = frappe.get_single(ACCOUNT_SETTINGS)
		settings.payment_terms_template = wholesale_groups.find_terms(21)
		settings.save()
		frappe.set_user(MERCHANT)

		self.assertEqual(b2b.get_customer_b2b(customer)["payment_label"], "21 days net")
		self.assertEqual(wholesale.get_wholesale()["invoice_method"]["payment_days"], 21)

	def test_an_order_on_an_invoice_falls_due_as_the_group_says_today(self):
		frappe.set_user("Administrator")
		customer = self.make_buyer(commera_b2b_status="Approved")
		self.keep_method_to(ACCOUNT_SETTINGS, HOTELS)
		wholesale.save_wholesale_group(HOTELS, {"payment_days": 45})
		opened = [{"due_date": nowdate(), "invoice_portion": 100, "payment_amount": 100}]

		order = self.make_order(customer, opened)
		set_order_payment_terms(order, ACCOUNT, frappe._dict(commera_is_b2b_quote=0))

		self.assertEqual(wholesale_groups.read_terms(order.payment_terms_template)[0], 45)
		self.assertEqual(getdate(order.payment_schedule[0].due_date), getdate(add_days(nowdate(), 45)))
		self.assertEqual(b2b.get_customer_b2b(customer)["payment_label"], "45 days net")

		quoted = self.make_order(customer, opened)
		set_order_payment_terms(quoted, ACCOUNT, frappe._dict(commera_is_b2b_quote=1))
		self.assertEqual(getdate(quoted.payment_schedule[0].due_date), getdate(nowdate()), "as agreed on it")

	def make_order(self, customer: str, schedule: list):
		values = {"doctype": "Sales Order", "customer": customer, "company": card.get_company()}
		values |= {"transaction_date": nowdate(), "grand_total": 100, "base_grand_total": 100}
		return frappe.get_doc(values | {"payment_schedule": schedule})

	def test_a_customer_who_pays_by_transfer_reads_the_terms_of_the_transfer(self):
		frappe.set_user("Administrator")
		customer = self.make_buyer()
		wholesale.save_wholesale_group(HOTELS, {"payment_days": 14})
		settings = frappe.get_single(TRANSFER_SETTINGS)
		settings.payment_terms_template = wholesale_groups.find_terms(3)
		settings.save()

		self.assertEqual(
			card.get_terms(customer, card.get_company(), [TRANSFER]), settings.payment_terms_template
		)
		self.assertEqual(
			wholesale_groups.read_terms(card.get_terms(customer, card.get_company(), [ACCOUNT]))[0], 14
		)

	def test_a_group_without_terms_has_those_of_the_company(self):
		template = wholesale_groups.find_terms(23)
		with patch.object(wholesale_groups.frappe, "get_cached_value", return_value=template):
			self.assertEqual(
				wholesale_groups.read_company_terms(), {"payment_days": 23, "payment_label": "23 days net"}
			)
		self.assertIn("payment_days", wholesale.get_wholesale()["company_terms"])

	def test_the_latest_order_says_the_shop_even_the_main_one(self):
		if not frappe.get_meta("Sales Order").has_field(shops_module.STAMP_FIELD):
			self.skipTest("an order says its shop with the theme's field")
		self.make_shop(audience="business", groups=[HOTELS])
		frappe.set_user("Administrator")
		customer = frappe.get_doc("Customer", self.make_buyer())
		self.assertEqual(card.get_shop_name(customer), TITLE)
		row = {"doctype": "Sales Order", "customer": customer.name, "order_type": "Shopping Cart"}
		older = frappe.get_doc(row | {"name": "ZZ-SCREEN-1", shops_module.STAMP_FIELD: TITLE, "docstatus": 1})
		older.creation = "2026-01-01 10:00:00"
		older.db_insert()
		latest = frappe.get_doc(row | {"name": "ZZ-SCREEN-2", "docstatus": 1})
		latest.creation = "2026-02-01 10:00:00"
		latest.db_insert()

		self.assertEqual(card.get_shop_name(customer), shops_module.get_default_name() or None)

	def test_the_first_order_by_transfer_opens_the_invoice(self):
		frappe.set_user("Administrator")
		customer = self.make_buyer(commera_b2b_status="Approved")
		self.keep_method_to(ACCOUNT_SETTINGS, HOTELS)
		frappe.set_user(MERCHANT)
		wholesale.save_wholesale_group(HOTELS, {"first_order": "transfer_first", "payment_days": 14})

		before = b2b.get_customer_b2b(customer)
		self.assertEqual(
			before["first_order"], {"rule": "transfer_first", "paid_on": None, "on_account": False}
		)
		self.assertNotIn(ACCOUNT, before["payments"])

		self.write_a_paid_invoice(customer)
		after = b2b.get_customer_b2b(customer)
		self.assertEqual(str(after["first_order"]["paid_on"]), nowdate())
		self.assertTrue(after["first_order"]["on_account"] and ACCOUNT in after["payments"])
		self.assertEqual((after["group"], after["payment_label"]), (HOTELS, "14 days net"))
		with patch.object(card.frappe, "has_permission", return_value=False):
			self.assertIsNone(card.get_paid_on(customer, card.get_company()))

	def test_the_credit_is_what_the_cart_counts(self):
		"""An order not billed yet is owed too: the cart refuses the next one on the same sum."""
		frappe.set_user("Administrator")
		company = card.get_company()
		customer = self.make_buyer(credit_limits=[{"company": company, "credit_limit": 5000}])
		order = {"doctype": "Sales Order", "name": "ZZ-SCREEN-OWED", "customer": customer, "company": company}
		order |= {"docstatus": 1, "status": "To Bill", "base_grand_total": 240, "per_billed": 25}
		frappe.get_doc(order).db_insert()
		frappe.set_user(MERCHANT)

		credit = b2b.get_customer_b2b(customer)["credit"]

		self.assertEqual((credit["owed"], credit["limit"]), (180.0, 5000.0))
		self.assertEqual(credit["currency"], frappe.get_cached_value("Company", company, "default_currency"))

	def test_an_order_says_by_which_way_it_came(self):
		order = frappe._dict(name="ZZ-SO", creation="2026-01-01", currency="CHF", grand_total=1, docstatus=1)
		with (
			patch.object(customers, "describe_state", return_value={}),
			patch.object(customers, "payable_total", return_value=1),
			patch.object(customers, "get_shops", return_value=[frappe._dict(name=TITLE, title="ZZ Title")]),
		):
			sent = customers.read_customer_orders(
				[frappe._dict(order, commera_via_api=1, neo_website_profile=TITLE)], None
			)
			placed = customers.read_customer_orders([order], None)

		self.assertEqual((sent[0]["channel"], sent[0]["shop"]), ("api", "ZZ Title"))
		self.assertEqual((placed[0]["channel"], placed[0]["shop"]), ("shop", None))

	def make_waiting_buyer(self, **values) -> str:
		frappe.set_user("Administrator")
		customer = self.make_buyer(commera_b2b_status="Pending", **values)
		frappe.set_user(MERCHANT)
		return customer

	def list_of(self, customer: str) -> dict | None:
		return b2b.get_customer_b2b(customer)["price_list_effective"]

	def write_a_paid_invoice(self, customer: str):
		"""The books after the accountant took the money: the row alone, its entries are ERPNext's to prove."""
		values = {"doctype": "Sales Invoice", "name": "ZZ-SCREEN-PAID", "customer": customer}
		values |= {"company": card.get_company(), "docstatus": 1, "status": "Paid", "posting_date": nowdate()}
		frappe.get_doc(values).db_insert()
