# //// Neoffice — added file (no upstream equivalent)
"""Every business account asked for is in one list and answered from Commera: a visitor's request, one filled in through an
opening link, and a customer's own. What an answer creates, what it changes, what it writes, and who may give one."""

import unittest
from unittest.mock import patch

import frappe
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.model.base_document import get_controller
from frappe.permissions import add_user_permission
from frappe.utils import add_to_date, now_datetime
from frappe.utils.nestedset import get_root_of
from werkzeug.test import EnvironBuilder
from werkzeug.wrappers import Request

from commera.api.admin import account_requests as api
from commera.api.admin import b2b, customers, shops, wholesale
from commera.commera_b2b import account_requests
from commera.commera_b2b.customizations import CUSTOM_FIELDS
from commera.commera_b2b.refused_accounts import REFUSAL_REASON, REFUSED_ON
from commera.neo_storefront_access import get_login_url
from commera.tests.guest_gate_support import CUSTOMER
from commera.tests.test_admin_shops import CLERK, MERCHANT, TITLE
from commera.tests.test_admin_wholesale import HOTELS, OTHERS, WholesaleCase
from commera.webshop_catalog.item_fields import create_custom_fields

SELLER = "requests-desk-seller@example.com"
READER = "requests-shop-reader@example.com"


class RequestCase(WholesaleCase):
	@classmethod
	def setUpClass(cls):
		super().setUpClass()
		create_custom_fields({"Customer": CUSTOM_FIELDS["Customer"]}, update=True)
		frappe.db.commit()

	def setUp(self):
		super().setUp()
		self.mail = self.enterContext(patch("frappe.sendmail"))
		self.group_priced(HOTELS, self.hotel_list)
		frappe.set_user(MERCHANT)

	def group_priced(self, group: str, price_list: str | None):
		frappe.db.set_value("Customer Group", group, "default_price_list", price_list)
		frappe.clear_document_cache("Customer Group", group)

	def a_customer_asks(self, **values) -> str:
		with self.set_user("Administrator"):
			asked = {
				"commera_b2b_status": "Pending",
				"commera_b2b_company_name": "ZZ Cafe Company",
				"commera_b2b_notes": "May we pay on an invoice?",
				"commera_b2b_requested_on": now_datetime(),
			}
			return self.make_buyer(**(asked | {"portal_users": [{"user": CUSTOMER}]} | values))

	def in_the_tab(self, **kwargs) -> dict:
		return customers.get_customers(tab="b2b_pending", page_length=100, **kwargs)

	def keys_of_the_tab(self, **kwargs) -> list[str]:
		return [row["key"] for row in self.in_the_tab(**kwargs)["requests"]]

	def status(self, customer: str) -> str:
		return frappe.db.get_value("Customer", customer, "commera_b2b_status")

	def words_sent(self) -> str:
		self.mail.assert_called_once()
		sent = self.mail.call_args.kwargs
		return f"{sent['subject']} {sent['message']}"


class TestACustomerWhoAsks(RequestCase):
	def test_the_request_is_in_the_list_the_page_and_the_count(self):
		before = shops.count_account_requests()
		customer = self.a_customer_asks()
		key = f"customer:{customer}"

		row = next(row for row in self.in_the_tab()["requests"] if row["key"] == key)
		self.assertEqual(
			(row["title"], row["origin"], row["look_alike"]), ("ZZ Cafe Company", "customer", False)
		)
		self.assertEqual(shops.count_account_requests(), before + 1)
		page = wholesale.get_wholesale()
		self.assertEqual(page["totals"]["requests"], before + 1)
		self.assertIn(key, [request["key"] for request in page["requests"]])
		self.assertEqual(self.keys_of_the_tab(search="zz cafe"), [key])
		self.assertEqual(self.keys_of_the_tab(search="zz cafe nobody"), [])

	def test_a_name_is_found_with_or_without_its_accents(self):
		key = f"customer:{self.a_customer_asks(commera_b2b_company_name='ZZ Épicerie Sàrl')}"

		for words in ("zz epicerie sarl", "ZZ ÉPICERIE", "sàrl zz"):
			with self.subTest(words=words):
				self.assertEqual(self.keys_of_the_tab(search=words), [key])

	def test_accepting_gives_the_prices_of_the_group_and_tells_them(self):
		wholesale.add_wholesale_group(
			HOTELS
		)  # a site that already has groups on that page offers those alone
		customer = self.a_customer_asks(customer_group=OTHERS)
		asked = api.get_account_request(f"customer:{customer}")
		self.assertEqual(
			(asked["state"], asked["group"], asked["message"]),
			("waiting", OTHERS, "May we pay on an invoice?"),
		)
		self.assertIsNone(asked["pays"])

		answer = api.accept_account_request(f"customer:{customer}", customer_group=HOTELS)

		self.assertEqual((answer["request"]["state"], answer["told"]), ("accepted", True))
		self.assertEqual(frappe.db.get_value("Customer", customer, "customer_group"), HOTELS)
		given = b2b.get_customer_b2b(customer)
		self.assertEqual(
			(given["b2b_status"], given["price_list_effective"]),
			("Approved", {"name": self.hotel_list, "from": "group"}),
		)
		self.assertEqual(self.mail.call_args.kwargs["recipients"], [CUSTOMER])
		self.assertNotIn(f"customer:{customer}", self.keys_of_the_tab())
		self.assertRaises(
			frappe.ValidationError, api.accept_account_request, f"customer:{customer}", customer_group=HOTELS
		)

	def test_without_any_price_nobody_is_told_that_it_is_accepted(self):
		customer = self.a_customer_asks(customer_group=OTHERS)
		self.group_priced(OTHERS, None)

		self.assertRaises(
			frappe.ValidationError, api.accept_account_request, f"customer:{customer}", customer_group=OTHERS
		)
		self.mail.assert_not_called()
		self.assertEqual(self.status(customer), "Pending")

	def test_the_window_knows_whose_price_list_makes_the_answer_possible(self):
		self.group_priced(OTHERS, None)
		alone = api.get_account_request(f"customer:{self.a_customer_asks(customer_group=OTHERS)}")
		self.assertFalse(alone["has_list"])
		self.assertIsNone(next(row["price_list"] for row in alone["groups"] if row["group"] == OTHERS))

		frappe.db.set_value("Customer", alone["customer"], "default_price_list", self.hotel_list)
		frappe.clear_document_cache("Customer", alone["customer"])

		self.assertTrue(api.get_account_request(alone["key"])["has_list"])
		answer = api.accept_account_request(alone["key"], customer_group=OTHERS)
		self.assertEqual(answer["request"]["state"], "accepted")

	def test_a_refusal_keeps_its_reason_from_the_customer(self):
		customer = self.a_customer_asks()
		key = f"customer:{customer}"
		shown = api.get_account_request(key)["refusal"]

		answer = api.refuse_account_request(key, reason="Outside our delivery area", notify=1)

		self.assertEqual((answer["told"], answer["request"]["state"]), (True, "refused"))
		self.assertEqual(answer["request"]["reason"], "Outside our delivery area")
		sent = self.words_sent()
		self.assertNotIn("delivery area", sent)
		for line in (shown["subject"], *shown["lines"]):
			self.assertIn(frappe.utils.escape_html(line), sent)
		self.assertIn(key, [row["key"] for row in api.get_refused_account_requests()])
		self.assertRaises(frappe.ValidationError, api.refuse_account_request, key)

	def test_a_refusal_may_say_nothing_and_be_taken_back(self):
		customer = self.a_customer_asks()
		key = f"customer:{customer}"
		self.assertIsNone(api.refuse_account_request(key, notify=0)["told"])
		self.mail.assert_not_called()

		api.accept_account_request(key, customer_group=HOTELS, shown="refused")

		self.assertEqual(self.status(customer), "Approved")
		self.assertEqual(
			frappe.db.get_value("Customer", customer, [REFUSED_ON, REFUSAL_REASON]), (None, None)
		)

	def test_a_window_left_open_does_not_undo_what_a_colleague_answered(self):
		"""The second window still says « To answer »: accepting from it would open the account just refused, and the
		person would get both e-mails. Who sees that it was refused may still accept it."""
		customer = self.a_customer_asks()
		key = f"customer:{customer}"
		api.refuse_account_request(key, shown="waiting")
		self.mail.reset_mock()

		for shown in ("waiting", None, "", "anything"):
			with self.subTest(shown=shown):
				self.assertRaisesRegex(
					frappe.ValidationError,
					"just answered",
					api.accept_account_request,
					key,
					customer_group=HOTELS,
					shown=shown,
				)
		self.assertRaisesRegex(
			frappe.ValidationError, "just answered", api.accept_account_request, key, customer_group=HOTELS
		)
		self.assertEqual(self.status(customer), "Rejected")
		self.mail.assert_not_called()

		api.accept_account_request(key, customer_group=HOTELS, shown="refused")
		self.assertEqual(self.status(customer), "Approved")

	def test_an_access_taken_back_is_no_refused_request(self):
		customer = self.a_customer_asks()
		api.accept_account_request(f"customer:{customer}", customer_group=HOTELS)

		b2b.save_customer_b2b(customer, "Rejected")

		self.assertEqual(self.status(customer), "Rejected")
		self.assertNotIn(f"customer:{customer}", [row["key"] for row in api.get_refused_account_requests()])

	def test_a_request_declined_on_the_customer_s_page_is_a_refused_one(self):
		customer = self.a_customer_asks()

		b2b.save_customer_b2b(customer, "Rejected")

		self.assertIn(f"customer:{customer}", [row["key"] for row in api.get_refused_account_requests()])

	def test_the_reason_of_an_earlier_refusal_is_not_that_of_the_next_one(self):
		customer = self.a_customer_asks()
		api.refuse_account_request(f"customer:{customer}", reason="No proof of a business", notify=0)
		frappe.db.set_value("Customer", customer, "commera_b2b_status", "Pending")

		b2b.save_customer_b2b(customer, "Rejected")

		self.assertIsNone(api.get_account_request(f"customer:{customer}")["reason"])

	def test_a_shop_that_sells_to_no_business_counts_none_of_them(self):
		customer = self.a_customer_asks()
		self.set_commera(b2b_enabled=0)

		self.assertNotIn(f"customer:{customer}", [row["key"] for row in account_requests.read_list()])

	def test_only_who_runs_the_shop_answers(self):
		"""Nor does anybody else read it there: a seller of the desk reads the customers, and has no part in the shop."""
		key = f"customer:{self.a_customer_asks()}"
		frappe.set_user("Administrator")
		create_user(SELLER, "Sales User")
		calls = (
			lambda: api.get_account_request(key),
			api.get_refused_account_requests,
			lambda: api.accept_account_request(key, customer_group=HOTELS),
			lambda: api.refuse_account_request(key),
			lambda: api.correct_account_request(key, "Another"),
		)
		for user in (CLERK, SELLER, CUSTOMER, "Guest"):
			frappe.set_user(user)
			for index, call in enumerate(calls):
				with self.subTest(user=user, call=index):
					self.assertRaises(frappe.PermissionError, call)

	def test_who_only_reads_the_customers_is_offered_no_answer(self):
		key = f"customer:{self.a_customer_asks()}"
		self.assertTrue(api.get_account_request(key)["can_answer"])
		frappe.set_user("Administrator")
		create_user(READER, "Commera User", "Sales User")
		frappe.set_user(READER)

		self.assertFalse(api.get_account_request(key)["can_answer"])
		self.assertRaises(frappe.PermissionError, api.accept_account_request, key, customer_group=HOTELS)

	def test_who_is_kept_to_one_customer_reads_no_other_request(self):
		theirs, other = self.a_customer_asks(), self.a_customer_asks(customer_name="ZZ Screen Other")
		frappe.set_user("Administrator")
		create_user(READER, "Commera User", "Sales User")
		add_user_permission("Customer", theirs, READER, ignore_permissions=True)
		frappe.set_user(READER)

		self.assertEqual(api.get_account_request(f"customer:{theirs}")["customer"], theirs)
		self.assertNotIn(f"customer:{other}", [row["key"] for row in account_requests.read_list()])
		self.assertRaises(frappe.PermissionError, api.get_account_request, f"customer:{other}")

	def test_who_reads_no_address_reads_the_requests_without_a_city(self):
		key = f"customer:{self.a_customer_asks()}"
		allowed = frappe.has_permission

		def no_address(doctype, *args, **kwargs):
			return doctype != "Address" and allowed(doctype, *args, **kwargs)

		with patch.object(frappe, "has_permission", side_effect=no_address):
			row = next(row for row in account_requests.read_list() if row["key"] == key)
		self.assertIsNone(row["city"])

	def test_their_own_record_is_not_a_way_around_the_group(self):
		customer = self.a_customer_asks(customer_group=OTHERS)
		key = f"customer:{customer}"

		for group in (None, "ZZ no such group", HOTELS):
			with self.subTest(group=group):
				self.assertRaises(
					frappe.ValidationError,
					api.accept_account_request,
					key,
					customer_group=group,
					customer=customer,
				)
		self.assertEqual(self.status(customer), "Pending")
		self.assertEqual(frappe.db.get_value("Customer", customer, "customer_group"), OTHERS)

	def test_of_two_answers_given_at_once_the_second_is_told_and_changes_nothing(self):
		customer = self.a_customer_asks(default_price_list=self.hotel_list)
		key = f"customer:{customer}"
		as_it_was = api.get_account_request(key)
		api.accept_account_request(key, customer_group=HOTELS)
		self.mail.reset_mock()

		# The second call began before the first one ended: what it reads is the request as it was then.
		with patch.object(account_requests, "read_request", return_value=as_it_was):
			self.assertRaises(frappe.ValidationError, api.refuse_account_request, key)
			self.assertRaises(frappe.ValidationError, api.accept_account_request, key, customer_group=HOTELS)

		self.assertEqual(self.status(customer), "Approved")
		self.assertEqual(frappe.db.get_value("Customer", customer, "default_price_list"), self.hotel_list)
		self.mail.assert_not_called()

	def test_the_tab_says_how_many_were_refused_and_when_the_last_one_was(self):
		before = self.in_the_tab()["refused"]["count"]
		key = f"customer:{self.a_customer_asks()}"
		api.refuse_account_request(key, notify=0)

		refused = self.in_the_tab()["refused"]
		self.assertEqual(refused["count"], before + 1)
		self.assertEqual(refused["count"], len(api.get_refused_account_requests()))
		self.assertEqual(refused["latest"], api.get_refused_account_requests()[0]["answered"])

	def test_a_request_that_is_gone_says_so(self):
		never_asked = self.a_customer_asks(commera_b2b_status="", commera_b2b_requested_on=None)
		for key in (
			f"customer:{never_asked}",
			"customer:ZZ nobody",
			"visitor:ZZ nothing",
			"User:Administrator",
			"",
		):
			with self.subTest(key=key):
				self.assertRaises(frappe.DoesNotExistError, api.get_account_request, key)


@unittest.skipUnless(account_requests.keeps_requests(), "the Neoffice theme keeps what a visitor asks")
class TestAVisitorWhoAsks(RequestCase):
	def setUp(self):
		super().setUp()
		self.mark = frappe.generate_hash(length=8)
		self.shop = self.make_shop(audience="business", groups=[HOTELS])["name"]
		frappe.set_user(MERCHANT)

	def a_visitor_asks(self, **values) -> str:
		asked = {
			"doctype": account_requests.REQUEST,
			"company_name": f"ZZ Counter {self.mark} SA",
			"first_name": "Camille",
			"last_name": "Model",
			"email": f"camille-{self.mark}@example.com",
			"address_line1": "Rue du Test",
			"house_number": "12",
			"pincode": "1003",
			"city": "Lausanne",
			"country": "Switzerland",
			"message": "We open a second shop in February.",
			"website_profile": self.shop,
		}
		doc = frappe.get_doc(asked | values).insert(ignore_permissions=True)
		return f"visitor:{doc.name}"

	def field(self, key: str, name: str):
		return frappe.db.get_value(account_requests.REQUEST, key.partition(":")[2], name)

	def a_customer(self, name: str, **values) -> str:
		with self.set_user("Administrator"):
			return self.make_buyer(customer_name=name, email_id=f"known-{self.mark}@example.com", **values)

	def test_all_of_them_are_in_one_list_the_latest_first(self):
		today = now_datetime()
		visitor = self.a_visitor_asks(requested_on=add_to_date(today, minutes=1))
		customer = f"customer:{self.a_customer_asks()}"
		older = self.a_visitor_asks(
			email=f"older-{self.mark}@example.com",
			company_name=f"ZZ Older {self.mark}",
			requested_on=add_to_date(today, days=-3),
		)

		answer = self.in_the_tab()
		keys = [row["key"] for row in answer["requests"]]

		self.assertEqual(
			[key for key in keys if key in (visitor, customer, older)], [visitor, customer, older]
		)
		self.assertEqual((answer["total"], answer["tab_counts"]["b2b_pending"]), (len(keys), len(keys)))
		self.assertEqual(shops.count_account_requests(), len(keys))
		row = answer["requests"][keys.index(visitor)]
		self.assertEqual(
			(row["contact"], row["city"], row["shop"], row["origin"]),
			("Camille Model", "Lausanne", self.shop, "visitor"),
		)
		by_name = self.keys_of_the_tab(sort_by="name", sort_order="asc", search="ZZ")
		self.assertLess(by_name.index(customer), by_name.index(visitor))
		self.assertEqual(self.in_the_tab(start=1)["requests"][0]["key"], keys[1])

	def test_a_shop_that_sells_to_no_business_still_shows_its_visitors_requests(self):
		self.set_commera(b2b_enabled=0)
		visitor = self.a_visitor_asks()

		self.assertIn("b2b_pending", customers.get_customers()["tabs"])
		self.assertNotIn("b2b", customers.get_customers()["tabs"])
		self.assertIn(visitor, self.keys_of_the_tab())
		self.assertIn(visitor, [row["key"] for row in wholesale.get_wholesale()["requests"]])

	def test_a_seller_of_the_desk_reads_no_visitor_s_request_in_the_customers(self):
		self.a_visitor_asks()
		frappe.set_user("Administrator")
		create_user(SELLER, "Sales User")
		frappe.set_user(SELLER)

		self.assertNotIn("requests", self.in_the_tab())

	def test_accepting_makes_the_customer_and_the_account(self):
		key = self.a_visitor_asks()
		asked = api.get_account_request(key)
		self.assertEqual(asked["billing"][:2], ["Rue du Test 12", "1003 Lausanne"])
		self.assertEqual((asked["admitted"], [row["group"] for row in asked["groups"]]), (True, [HOTELS]))
		self.assertEqual(asked["groups"][0]["price_list"], self.hotel_list)
		self.assertRaises(frappe.ValidationError, api.accept_account_request, key, customer_group=OTHERS)
		self.assertRaises(frappe.ValidationError, api.accept_account_request, key)

		answer = api.accept_account_request(key, customer_group=HOTELS)

		self.assertEqual((answer["told"], answer["created"], answer["prices"]), (True, True, "open"))
		self.assertIn("/update-password?key=", answer["activation_link"])
		customer = answer["request"]["customer"]
		self.assertEqual(frappe.db.get_value("Customer", customer, "customer_group"), HOTELS)
		self.assertEqual(self.status(customer), "Approved")
		user = frappe.db.get_value("User", f"camille-{self.mark}@example.com", "user_type")
		self.assertEqual(user, "Website User")
		self.assertNotIn(key, self.keys_of_the_tab())
		self.assertNotEqual(answer["next"], key)

	def test_a_mail_that_did_not_leave_is_said(self):
		self.mail.side_effect = Exception("no mail server")

		answer = api.accept_account_request(self.a_visitor_asks(), customer_group=HOTELS)

		self.assertFalse(answer["told"])
		self.assertEqual(answer["request"]["state"], "accepted")
		self.assertIn("/update-password?key=", answer["activation_link"])

	def test_a_group_without_a_price_opens_the_account_and_says_so(self):
		self.group_priced(HOTELS, None)

		answer = api.accept_account_request(self.a_visitor_asks(), customer_group=HOTELS)

		self.assertEqual(answer["prices"], "unpriced")
		self.assertFalse(self.status(answer["request"]["customer"]))

	def test_prices_that_could_not_be_opened_are_said_and_nothing_stays_half_done(self):
		def fails_on_the_prices(customer):
			if customer.commera_b2b_status == "Approved":
				raise frappe.ValidationError("an address nobody can save")

		with patch.object(get_controller("Customer"), "on_update", fails_on_the_prices):
			answer = api.accept_account_request(self.a_visitor_asks(), customer_group=HOTELS)

		self.assertEqual((answer["prices"], answer["request"]["state"]), ("failed", "accepted"))
		self.assertFalse(self.status(answer["request"]["customer"]))

	def test_a_shop_that_admits_only_groups_of_groups_offers_none(self):
		row = {"parent": self.shop, "parenttype": "Website Profile"}
		frappe.db.set_value(
			"Website Profile Customer Group", row, "customer_group", get_root_of("Customer Group")
		)
		key = self.a_visitor_asks()

		asked = api.get_account_request(key)
		self.assertEqual((asked["admitted"], asked["groups"], asked["group"]), (True, [], None))
		self.assertRaises(frappe.ValidationError, api.accept_account_request, key, customer_group=HOTELS)

	def test_a_customer_it_looks_like_is_never_passed_over(self):
		known = self.a_customer(f"ZZ Counter {self.mark}", customer_group=OTHERS)
		key = self.a_visitor_asks()
		row = next(row for row in self.in_the_tab()["requests"] if row["key"] == key)
		self.assertTrue(row["look_alike"])
		alike = api.get_account_request(key)["look_alikes"]
		self.assertEqual([(row["customer"], row["reasons"]) for row in alike], [(known, ["name"])])
		# Their group is not one the shop admits: the account would open and the shop refuse it.
		self.assertTrue(alike[0]["kept_out"])

		self.assertRaises(frappe.ValidationError, api.accept_account_request, key, customer_group=HOTELS)
		self.assertRaises(frappe.ValidationError, api.accept_account_request, key, customer=known)
		self.assertFalse(frappe.db.exists("User", f"camille-{self.mark}@example.com"))
		self.assertEqual(self.field(key, "status"), "New")

	def test_an_account_opened_on_a_record_changes_nothing_of_that_customer(self):
		unlike = self.a_customer(f"ZZ Elsewhere {self.mark}", customer_group=HOTELS)
		for status, prices in (("", "kept"), ("Rejected", "kept"), ("Approved", None)):
			with self.subTest(status=status):
				name = f"ZZ Counter {self.mark} {status or 'None'}"
				known = self.a_customer(name, customer_group=HOTELS, commera_b2b_status=status)
				key = self.a_visitor_asks(
					company_name=f"{name} SA", email=f"{status or 'none'}-{self.mark}@example.com"
				)
				self.set_commera(b2b_default_price_list=self.wholesale_list)
				before = b2b.get_customer_b2b(known)
				count = frappe.db.count("Customer")

				self.assertRaises(frappe.ValidationError, api.accept_account_request, key, customer=unlike)
				answer = api.accept_account_request(key, customer=known)

				self.assertEqual((answer["request"]["customer"], answer["created"]), (known, False))
				self.assertEqual(answer["prices"], prices)
				self.assertEqual(b2b.get_customer_b2b(known), before)
				self.assertEqual(frappe.db.count("Customer"), count)

	def test_an_address_the_customer_knows_is_told_from_a_name_anybody_can_type(self):
		known = self.a_customer(f"ZZ Counter {self.mark}", customer_group=HOTELS)
		theirs = f"known-{self.mark}@example.com"
		stranger = self.a_visitor_asks(
			extra_contacts=[{"first_name": "Lou", "last_name": "Model", "email": theirs}]
		)
		alike = api.get_account_request(stranger)["look_alikes"][0]
		self.assertEqual((alike["customer"], alike["knows_them"]), (known, False))
		self.assertIn("email", alike["reasons"])

		self.assertTrue(
			api.get_account_request(self.a_visitor_asks(email=theirs))["look_alikes"][0]["knows_them"]
		)

	def test_another_company_is_told_apart_by_its_name(self):
		self.a_customer(f"ZZ Counter {self.mark}")
		key = self.a_visitor_asks()

		corrected = api.correct_account_request(key, f" ZZ Counter {self.mark}  North <b>", "CHE-000.000.001")

		self.assertEqual(
			(corrected["company"], corrected["look_alikes"]), (f"ZZ Counter {self.mark} North b", [])
		)
		answer = api.accept_account_request(key, customer_group=HOTELS)
		self.assertTrue(answer["created"])
		self.assertRaises(frappe.ValidationError, api.correct_account_request, key, "Too late")

	def test_a_refusal_keeps_its_reason_and_lets_them_ask_again(self):
		key = self.a_visitor_asks(language="de")
		shown = api.get_account_request(key)["refusal"]["lines"]

		answer = api.refuse_account_request(key, reason="No reseller in this town", notify=1)

		self.assertEqual((answer["request"]["state"], answer["told"]), ("refused", True))
		self.assertEqual(self.field(key, "rejection_reason"), "No reseller in this town")
		sent = self.words_sent()
		self.assertNotIn("this town", sent)
		self.assertIn(frappe.utils.escape_html(shown[1]), sent)
		tab = self.in_the_tab()
		self.assertGreaterEqual(tab["refused"]["count"], 1)
		self.assertNotIn(key, [row["key"] for row in tab["requests"]])
		self.assertTrue(api.accept_account_request(key, customer_group=HOTELS, shown="refused")["created"])

	def test_the_bell_opens_the_request_for_who_runs_the_shop(self):
		page = account_requests.get_request_page("DEM-PRO-1", user=MERCHANT)
		self.assertEqual(page, "/commera/customers?tab=b2b_pending&request=visitor%3ADEM-PRO-1")
		self.assertEqual(account_requests.get_request_page("DEM-PRO-1"), page)
		self.assertIsNone(account_requests.get_request_page("DEM-PRO-1", user=CLERK))

	def test_every_shop_is_named_where_it_was_asked(self):
		self.assertEqual(self.shop, TITLE)
		self.assertEqual(api.get_account_request(self.a_visitor_asks())["shop"], TITLE)


class TestTheLinkOfTheNotice(unittest.TestCase):
	def test_signing_in_opens_the_page_the_notice_named(self):
		self.addCleanup(setattr, frappe.local, "request", getattr(frappe.local, "request", None))
		page = account_requests.get_request_page("DEM-PRO-1")
		for asked, opened in (
			(page, page),
			("/commera", "/commera"),
			("/commera?tab=x", "/commera?tab=x"),
			("/commeraphone", "/commera"),
		):
			with self.subTest(asked=asked):
				frappe.local.request = Request(EnvironBuilder(path=asked).get_environ())
				login = Request(EnvironBuilder(path=get_login_url("/commera")).get_environ())
				self.assertEqual((login.path, login.args["redirect-to"]), ("/login", opened))
