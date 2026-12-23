# //// Neoffice — added file (no upstream equivalent). The merchant's gift cards (commera_loyalty/register.py).
"""A row never carries a whole code, a balance is never written by hand, and what is done to a card is written on it."""

import hashlib
import json
from unittest.mock import patch

import frappe
from frappe.utils import get_fullname
from frappe.utils.data import add_days, add_months, cstr, flt, getdate, today

from commera.api.admin import gift_cards as api
from commera.api.admin.catalog import get_product
from commera.commera_loyalty import card_settings, cards, ledger
from commera.commera_loyalty.card_look import read_file
from commera.patches import sell_gift_cards_for_five_years
from commera.tests.test_gift_card_sales import GiftCardSaleCase
from commera.tests.test_gift_cards import make_card
from commera.tests.test_offline_payments import make_staff


class RegisterCase(GiftCardSaleCase):
	def setUp(self):
		super().setUp()
		frappe.db.delete("Coupon Code")  # the counts are those of the cards made here
		frappe.set_user(make_staff())

	def give(self, amount=50, **values):
		return api.give_gift_card(amount, "A gesture for a late parcel", **values)

	def name_of(self, shown):
		return ledger.find_card(shown["ref"]).name

	def code_of(self, shown):
		return frappe.db.get_value("Coupon Code", self.name_of(shown), "coupon_code")

	def kinds(self, shown):
		return [move["kind"] for move in api.get_gift_card(shown["ref"])["moves"]]


class TestTheRegister(RegisterCase):
	def test_a_card_is_listed_with_its_end_only(self):
		given = self.give()
		code = self.code_of(given)
		answers = json.dumps([api.get_gift_cards(), api.get_gift_card(given["ref"])], default=str)
		self.assertNotIn(code, answers)
		self.assertIn(code[-4:], answers)

	def test_each_card_is_in_its_tab_and_what_is_owed_counts_the_ones_that_pay(self):
		new, started, used, over, off = (self.give(amount) for amount in (10, 20, 30, 40, 50))
		ledger.spend(self.name_of(started), 5, "ZZ-ORDER-1")
		ledger.spend(self.name_of(used), 30, "ZZ-ORDER-2")
		dates = {"valid_from": add_days(today(), -9), "valid_upto": add_days(today(), -1)}
		frappe.db.set_value("Coupon Code", self.name_of(over), dates)
		api.set_gift_card_enabled(off["ref"], 0)
		listed = {tab: api.get_gift_cards(tab) for tab in ("all", "with_balance", "used", "expired")}
		self.assertEqual(listed["all"]["tab_counts"], {"all": 5, "with_balance": 2, "used": 1, "expired": 1})
		refs = {tab: {card["ref"] for card in page["cards"]} for tab, page in listed.items()}
		self.assertEqual(refs["with_balance"], {new["ref"], started["ref"]})
		self.assertEqual((refs["used"], refs["expired"]), ({used["ref"]}, {over["ref"]}))
		states = {card["ref"]: card["state"] for card in listed["all"]["cards"]}
		wanted = zip(
			(new, started, used, over, off), ("new", "started", "used", "expired", "off"), strict=True
		)
		self.assertEqual(states, {card["ref"]: state for card, state in wanted})
		self.assertEqual((listed["all"]["owed"]["amount"], listed["all"]["owed"]["cards"]), (25, 2))

	def test_the_cards_that_end_soon_are_counted(self):
		for end in (add_days(today(), 5), add_months(today(), 6), None):
			name = self.name_of(self.give(10))
			frappe.db.set_value("Coupon Code", name, "valid_upto", end)
		self.assertEqual(api.get_gift_cards()["owed"]["ending"], 1)

	def test_a_code_cannot_be_guessed_sign_after_sign(self):
		given = self.give(customer=self.customer)
		code = self.code_of(given)
		title = frappe.db.get_value("Customer", self.customer, "customer_name")
		for search, found in (
			(code[-4:], 1),
			(code, 1),
			(code.lower(), 1),
			(title, 1),
			(f"%{title}", 0),
			(code[-5:], 0),
			(code[:-1], 0),
			(code[:4], 0),
			("%", 0),
			("_" * 4, 0),
		):
			with self.subTest(search=search):
				self.assertEqual(api.get_gift_cards(search=search)["total"], found)

	def test_a_short_code_is_not_confirmed_by_a_search(self):
		name = self.name_of(self.give())
		frappe.db.set_value("Coupon Code", name, "coupon_code", "0417")
		self.assertEqual(api.get_gift_cards(search="0417")["total"], 0)

	def test_the_address_of_a_till_card_does_not_give_its_code_away(self):
		given = self.give()
		name, plain = self.name_of(given), hashlib.sha1(self.name_of(given).encode()).hexdigest()
		self.assertNotEqual(given["ref"], plain)
		self.assertIsNone(ledger.find_card(plain))
		self.assertEqual(ledger.find_card(given["ref"]).name, name)

	def test_the_register_is_narrowed_by_date_and_by_balance(self):
		small, large = self.give(10), self.give(90, valid_upto=cstr(add_days(today(), 20)))
		for conditions, refs in (
			([["balance", ">", 50]], {large["ref"]}),
			([["valid_upto", "<", add_days(today(), 30)]], {large["ref"]}),
			([["creation", "=", today()]], {small["ref"], large["ref"]}),
			([["creation", "<", today()]], set()),
		):
			with self.subTest(conditions=conditions):
				page = api.get_gift_cards(conditions=json.dumps(conditions))
				self.assertEqual({card["ref"] for card in page["cards"]}, refs)
				self.assertEqual(page["tab_counts"]["all"], len(refs))
		with self.assertRaises(frappe.ValidationError):
			api.get_gift_cards(conditions=[["coupon_code", "like", "%A%"]])

	def test_a_sale_and_an_order_are_the_life_of_the_card(self):
		invoice = self.sell(rate=100)
		with patch("frappe.enqueue"):
			self.pay(invoice)
		card = self.cards(invoice)[0]
		ledger.spend(card.name, 30, "ZZ-ORDER-3")
		shown = api.get_gift_card(ledger.get_ref(card.name))
		self.assertEqual([move["kind"] for move in shown["moves"]], ["spent", "sold"])
		self.assertEqual((shown["moves"][0]["change"], shown["moves"][0]["left"]), (-30, 70))
		self.assertEqual((shown["source"], shown["document"], shown["uses"]), ("shop", invoice.name, 1))
		self.assertEqual((shown["value"], shown["balance"], shown["state"]), (100, 70, "started"))

	def test_a_card_of_before_says_what_it_can(self):
		made = make_card(35)
		shown = api.get_gift_card(ledger.get_ref(made.name))
		self.assertEqual((shown["source"], shown["value"], shown["moves"]), (None, 35, []))


class TestOneCard(RegisterCase):
	def test_a_card_given_says_why_and_by_whom_and_books_nothing(self):
		invoices = frappe.db.count("Sales Invoice"), frappe.db.count("GL Entry")
		given = self.give(customer=self.customer)
		self.assertEqual((frappe.db.count("Sales Invoice"), frappe.db.count("GL Entry")), invoices)
		self.assertEqual((given["source"], given["reason"]), ("given", "A gesture for a late parcel"))
		self.assertEqual(
			(given["moves"][0]["kind"], given["moves"][0]["by"]), ("given", get_fullname(make_staff()))
		)
		self.assertEqual(getdate(given["valid_upto"]), getdate(add_months(today(), 24)))
		self.assertIsNone(self.give(valid_upto="")["valid_upto"])
		self.assertIn("<svg", given["drawing"])

	def test_a_card_asked_twice_with_one_key_is_given_once(self):
		first, again = (self.give(request_key="zz-give") for _ in range(2))
		self.assertEqual((first["ref"], frappe.db.count("Coupon Code")), (again["ref"], 1))
		with self.assertRaises(frappe.ValidationError):
			self.give(80, request_key="zz-give")

	def test_the_till_counts_the_uses_of_a_card_that_has_a_customer_only(self):
		given = self.give()
		uses = lambda: frappe.db.get_value("Coupon Code", self.name_of(given), "maximum_use")  # noqa: E731
		self.assertEqual(uses(), 0)
		api.save_gift_card(given["ref"], {"customer": self.customer})
		self.assertEqual(uses(), 1)
		api.save_gift_card(given["ref"], {"customer": ""})
		self.assertEqual(uses(), 0)

	def test_a_till_card_given_a_customer_is_still_spent_in_several_times(self):
		given = self.give(100)
		if not frappe.get_meta("Coupon Code").has_field(ledger.TILL_FLAG):
			self.skipTest("this site has no till")
		till = {"coupon_type": "Promotional", ledger.TILL_FLAG: 1, "maximum_use": 0, "used": 1}
		frappe.db.set_value("Coupon Code", self.name_of(given), till)
		api.save_gift_card(given["ref"], {"customer": self.customer})
		self.assertEqual(frappe.db.get_value("Coupon Code", self.name_of(given), "maximum_use"), 0)

	def test_a_card_that_pays_nothing_any_more_is_not_sent(self):
		given = self.give()
		api.set_gift_card_enabled(given["ref"], 0)
		with patch("frappe.sendmail") as sendmail, self.assertRaises(frappe.ValidationError):
			api.email_gift_card(given["ref"], "zz_first@example.com")
		self.assertFalse(sendmail.called)

	def test_a_card_is_not_given_without_a_reason_or_an_amount(self):
		for amount, reason in ((50, " "), (0, "Sorry"), (-5, "Sorry")):
			with self.subTest(amount=amount, reason=reason), self.assertRaises(frappe.ValidationError):
				api.give_gift_card(amount, reason)
		self.assertEqual(frappe.db.count("Coupon Code"), 0)

	def test_the_date_and_the_customer_change_and_nothing_else(self):
		given, end = self.give(), add_months(today(), 3)
		shown = api.save_gift_card(given["ref"], {"valid_upto": end, "customer": self.customer})
		self.assertEqual((getdate(shown["valid_upto"]), shown["customer"]), (getdate(end), self.customer))
		self.assertEqual(set(self.kinds(shown)), {"given", "date", "customer"})
		for values in ({"balance": 500}, {"valid_upto": end, "gift_card_amount": 500}, {}):
			with self.subTest(values=values), self.assertRaises(frappe.ValidationError):
				api.save_gift_card(given["ref"], values)
		with self.assertRaises(frappe.ValidationError):
			api.save_gift_card(given["ref"], {"valid_upto": add_days(today(), -1)})
		self.assertEqual(api.get_gift_card(given["ref"])["balance"], 50)
		self.assertIsNone(api.save_gift_card(given["ref"], {"valid_upto": ""})["valid_upto"])

	def test_a_card_switched_off_pays_nothing_and_comes_back_as_it_was(self):
		given = self.give()
		off = api.set_gift_card_enabled(given["ref"], 0)
		self.assertEqual((off["state"], off["valid_upto"]), ("off", given["valid_upto"]))
		with self.assertRaises(frappe.ValidationError):
			ledger.check_usable(ledger.get_card(self.code_of(given)))
		on = api.set_gift_card_enabled(given["ref"], 1)
		self.assertEqual((on["state"], on["valid_upto"]), ("new", given["valid_upto"]))
		ledger.check_usable(ledger.get_card(self.code_of(given)))

	def test_who_reads_a_code_is_written(self):
		given = self.give()
		self.assertEqual(api.read_gift_card_code(given["ref"])["code"], self.code_of(given))
		move = api.get_gift_card(given["ref"])["moves"][0]
		self.assertEqual((move["kind"], move["by"]), ("read", get_fullname(make_staff())))
		self.assertEqual(move["text"], "The whole code was shown.")  # no mark of ours after it
		self.assertIn("signature=", api.get_gift_card_sheet(given["ref"])["url"])
		self.assertEqual(self.kinds(given).count("read"), 2)

	def test_the_code_goes_again_to_whoever_had_it_or_to_another(self):
		given = self.give()
		with patch("frappe.sendmail") as sendmail, self.assertRaises(frappe.ValidationError):
			api.email_gift_card(given["ref"])
		self.assertFalse(sendmail.called)
		with patch("frappe.sendmail") as sendmail:
			api.email_gift_card(given["ref"], "zz_first@example.com")
			self.assertEqual(api.email_gift_card(given["ref"])["email"], "zz_first@example.com")
		self.assertEqual(
			[call.kwargs["recipients"] for call in sendmail.call_args_list], [["zz_first@example.com"]] * 2
		)
		self.assertEqual(sendmail.call_args.kwargs["args"]["code"], self.code_of(given))
		self.assertEqual(self.kinds(given).count("emailed"), 2)

	def test_only_who_runs_the_shop_sees_the_cards(self):
		given = self.give()
		calls = (
			lambda: api.get_gift_cards(),
			lambda: api.get_gift_card(given["ref"]),
			lambda: api.read_gift_card_code(given["ref"]),
			lambda: api.give_gift_card(50, "Mine"),
			lambda: api.set_gift_card_enabled(given["ref"], 0),
			lambda: api.email_gift_card(given["ref"], "zz_thief@example.com"),
			lambda: api.check_gift_card_file("/private/files/cards.csv"),
			lambda: api.get_gift_card_settings(),
			lambda: api.save_gift_card_settings({"valid_months": 1}),
			lambda: api.start_gift_card(),
			lambda: api.find_card_customers("a"),
		)
		frappe.set_user("Administrator")
		email = "zz_portal_buyer@example.com"
		if not frappe.db.exists("User", email):
			values = {
				"email": email,
				"first_name": "ZZ",
				"send_welcome_email": 0,
				"user_type": "Website User",
			}
			frappe.get_doc({"doctype": "User", **values}).insert(ignore_permissions=True)
		for user in ("Guest", email):
			frappe.set_user(user)
			for index, call in enumerate(calls):
				with self.subTest(user=user, call=index), self.assertRaises(frappe.PermissionError):
					call()


class TestTheSettings(RegisterCase):
	def test_what_the_card_is_sold_for_is_saved_and_a_sold_card_keeps_its_date(self):
		given = self.give()
		saved = api.save_gift_card_settings(
			{"amounts": [100, 25, 25], "allow_custom": 1, "min": 20, "max": 300, "valid_months": 60}
		)
		self.assertEqual((saved["amounts"], saved["min"], saved["max"]), ([25, 100], 20, 300))
		self.assertEqual(getdate(cards.get_new_end()), getdate(add_months(today(), 60)))
		self.assertEqual(api.get_gift_card(given["ref"])["valid_upto"], given["valid_upto"])
		self.assertEqual(api.save_gift_card_settings({"valid_months": ""})["valid_months"], 0)
		self.assertIsNone(cards.get_new_end())
		large = api.save_gift_card_settings({"amounts": [12345.67, 37.5, 100], "max": 20000})
		self.assertEqual(large["amounts"], [37.5, 100, 12345.67])

	def test_a_site_that_never_chose_sells_for_five_years_and_a_choice_stays(self):
		doctype, item = "Commera Gift Card Settings", api.get_gift_card_settings()["item"]
		for stored, sold, expected in ((None, None, 60), (0, None, 60), (0, item, 0), (12, None, 12)):
			with self.subTest(stored=stored, sold=sold):
				frappe.db.delete("Singles", {"doctype": doctype, "field": "valid_months"})
				frappe.db.set_single_value(doctype, "gift_card_item", sold)
				if stored is not None:
					frappe.db.set_single_value(doctype, "valid_months", stored)
				sell_gift_cards_for_five_years.execute()
				self.assertEqual(cards.get_valid_months(), expected)

	def test_a_shop_without_a_card_makes_the_product_it_sells_and_only_once(self):
		frappe.db.set_single_value("Commera Gift Card Settings", {"gift_card_item": None, "amounts": None})
		frappe.clear_document_cache("Commera Gift Card Settings", "Commera Gift Card Settings")
		settings = api.start_gift_card()
		made = frappe.get_doc("Item", settings["item"])
		self.assertEqual((made.is_stock_item, settings["amounts"]), (0, [25, 50, 100, 150]))
		page = get_product(made.name)
		self.assertTrue(page["is_gift_card"])
		self.assertEqual([row["is_published"] for row in page["variants"]], [False])
		with self.assertRaisesRegex(frappe.ValidationError, "already"):
			api.start_gift_card()

	def test_a_shop_with_no_category_yet_gets_one_for_its_card(self):
		group = "ZZ Gift cards"
		for _time in ("made", "found again"):
			frappe.db.set_single_value(
				"Commera Gift Card Settings", {"gift_card_item": None, "amounts": None}
			)
			frappe.clear_document_cache("Commera Gift Card Settings", "Commera Gift Card Settings")
			with (
				patch.object(card_settings, "read_default_category", return_value=None),
				patch.object(card_settings, "_", side_effect=lambda text: f"ZZ {text}"),
			):
				settings = api.start_gift_card()
			self.assertEqual(frappe.db.get_value("Item", settings["item"], "item_group"), group)
		self.assertEqual(frappe.db.count("Item Group", {"name": ["like", f"{group}%"]}), 1)

	def test_the_first_date_offered_is_the_one_a_card_sold_today_gets(self):
		api.save_gift_card_settings({"valid_months": 12})
		self.assertEqual(getdate(api.get_gift_card_settings()["new_end"]), add_months(getdate(today()), 12))
		self.assertIsNone(api.save_gift_card_settings({"valid_months": 0})["new_end"])

	def test_a_customer_is_found_by_name_and_a_customer_switched_off_is_not(self):
		title = frappe.db.get_value("Customer", self.customer, "customer_name")
		self.assertIn(self.customer, [row["value"] for row in api.find_card_customers(title)])
		frappe.db.set_value("Customer", self.customer, "disabled", 1)
		self.assertNotIn(self.customer, [row["value"] for row in api.find_card_customers(title)])

	def test_a_choice_is_drawn_before_it_is_saved(self):
		red = api.draw_gift_card_preview(amount=100, model="Waves", colour="#aa2222")
		self.assertEqual((red["model"], red["colour"]), ("Waves", "#aa2222"))
		self.assertIn("<svg", red["drawing"])
		self.assertTrue(red["why"])
		self.assertNotEqual(api.draw_gift_card_preview(amount=100, colour="")["colour"], "#aa2222")
		self.assertEqual(api.draw_gift_card_preview(model="Photo")["model"], "Ribbon")
		self.assertEqual(flt(api.get_gift_card_settings()["cards"]), 0)
		models = api.draw_gift_card_models()
		self.assertEqual([model for model, drawing in models.items() if not drawing], ["Photo"])

	def test_a_private_file_goes_on_a_card_only_by_who_may_open_it(self):
		frappe.set_user("Administrator")
		values = {"doctype": "File", "file_name": "zz-passport.png", "is_private": 1, "content": b"zz"}
		url = frappe.get_doc(values).insert().file_url
		frappe.set_user(make_staff())
		for call in (
			lambda: api.draw_gift_card_preview(model="Photo", photo=url),
			lambda: api.draw_gift_card_models(photo=url),
			lambda: api.save_gift_card_settings({"photo": url}),
		):
			with self.assertRaises(frappe.PermissionError):
				call()
		around = f"/assets/../{frappe.local.site}{url}"
		self.assertIsNone(read_file(around))
		self.assertEqual(api.draw_gift_card_preview(model="Photo", photo=around)["model"], "Ribbon")
