# //// Neoffice — added file (no upstream equivalent). The cards of another system (commera_loyalty/card_import.py).
"""The file is checked before anything is made; what it says two ways is not read; how the cards were sold is asked."""

import importlib
import unittest
from datetime import date, datetime

import frappe
from frappe.utils.data import add_days, cstr, flt, getdate, now_datetime, today

from commera.api.admin import gift_cards as api
from commera.commera_loyalty import card_import, ledger
from commera.commera_loyalty.cards import find_customers
from commera.commera_loyalty.orders import ORIGIN, SALE_ACCOUNT
from commera.tests import test_payment_hooks as hooks
from commera.tests.test_gift_card_register import RegisterCase
from commera.tests.test_offline_payments import make_staff


class TestTheCells(unittest.TestCase):
	def test_an_amount_is_read_as_it_is_written_here(self):
		for cell, amount in (
			(50, 50),
			(49.999, 50),
			("50", 50),
			("CHF 1'234.50", 1234.5),
			("1\u2019234.50 CHF", 1234.5),
			("1 234,50", 1234.5),
			("1.234,50", 1234.5),
			("50.-", 50),
			("50.\u2014", 50),
			("Fr. 50.-", 50),
			("50,-- CHF", 50),
			("-5", -5),
			("EUR 50.00", None),
			("$50", None),
			("(50.00)", None),
			("50.000", None),
			("1,234", None),
			("fifty", None),
			("", None),
			(None, None),
		):
			with self.subTest(cell=cell):
				self.assertEqual(card_import.read_amount(cell, {"chf", "fr"}), amount)

	def test_the_shop_reads_its_own_currency_alone(self):
		units = card_import.get_units("CHF")
		self.assertTrue({"chf", "fr"} <= units)
		self.assertFalse({"eur", "usd", "$"} & units)

	def test_a_date_starts_with_its_day(self):
		for cell in (
			"30.06.2027",
			"30/06/27",
			"2027-06-30",
			datetime(2027, 6, 30, 8),
			date(2027, 6, 30),
			46568,
		):
			with self.subTest(cell=cell):
				self.assertEqual(card_import.read_date(cell), date(2027, 6, 30))
		self.assertIsNone(card_import.read_date(""))
		for cell in ("06/30/2027", "June", 12, "30.06"):
			with self.subTest(cell=cell), self.assertRaises(ValueError):
				card_import.read_date(cell)

	def test_a_code_made_of_digits_keeps_them(self):
		self.assertEqual(card_import.read_code(417.0), "417")
		self.assertEqual(card_import.read_code(" 00417 "), "00417")

	def test_the_columns_are_known_by_their_titles_in_four_languages(self):
		for titles, places in (
			(
				["Code", "Montant", "Valable jusqu'au", "E-mail"],
				{"code": 0, "amount": 1, "valid_upto": 2, "email": 3},
			),
			(["Betrag", "Gutscheincode", "Gültig bis"], {"amount": 0, "code": 1, "valid_upto": 2}),
			(["Codice", "Saldo", "Scadenza"], {"code": 0, "amount": 1, "valid_upto": 2}),
			(["Code", "Remaining", "Expires on"], {"code": 0, "amount": 1, "valid_upto": 2}),
			(["Code", "Solde", "Fin de validité"], {"code": 0, "amount": 1, "valid_upto": 2}),
			(["Name", "Phone"], {}),
		):
			with self.subTest(titles=titles):
				self.assertEqual(card_import.find_columns(titles), (places, []))

	def test_a_first_and_a_remaining_balance_are_never_told_apart_by_guess(self):
		for titles in (
			["Code", "Initial balance", "Current balance"],
			["Code", "Montant initial", "Montant restant"],
			["Gutscheincode", "Betrag", "Restbetrag"],
			["Code", "Montant", "Reste"],
			["Gift card code", "Value", "Balance"],
		):
			with self.subTest(titles=titles):
				places, unsure = card_import.find_columns(titles)
				self.assertEqual((places.get("code"), "amount" in places, unsure), (0, False, ["amount"]))

	def test_a_code_the_spreadsheet_cut_is_no_code(self):
		for cell, cut in (
			(6012345678901230, True),
			(6012345678901230.0, True),
			("6.01235E+15", True),
			("6,01235E+15", True),
			("6012345678901234", False),
			(417.0, False),
			("E15-0417", False),
		):
			with self.subTest(cell=cell):
				self.assertEqual(card_import.is_cut(cell), cut)


class TestTheFile(RegisterCase):
	def send(self, *lines, title="code;amount;valid until;email", private=1):
		content = "\n".join([title, *lines]).encode()
		name = f"zz-cards-{frappe.generate_hash(length=6)}.csv"
		values = {"doctype": "File", "file_name": name, "is_private": private, "content": content}
		return frappe.get_doc(values).insert().file_url

	def test_nothing_is_made_by_the_check_and_each_mistake_is_said_on_its_line(self):
		url = self.send(
			"ZZNOEL-0417;50.00;30.06.2099;",
			"ZZNOEL-0418;80;;nobody@example.com",
			"zznoel-0417;50.00;30.06.2099;",
			"ZZNOEL-0431;;30.06.2099;",
			";20;;",
			"ZZNOEL-0432;20;soon;",
		)
		seen = api.check_gift_card_file(url)
		self.assertEqual((seen["total"], seen["ready"], seen["amount"]), (6, 2, 130))
		# A card that comes in expired pays nothing: it is no money to honour.
		past = api.check_gift_card_file(
			self.send("ZZNOEL-0501;50.00;30.06.2099;", "ZZNOEL-0502;80;30.06.2020;")
		)
		self.assertEqual((past["ready"], past["amount"]), (2, 50))
		errors = {row["row"]: row["error"] for row in seen["rows"] if row["error"]}
		self.assertEqual(sorted(errors), [4, 5, 6, 7])
		self.assertIn("line 2", errors[4])
		self.assertEqual(frappe.db.count("Coupon Code"), 0)
		self.assertTrue(frappe.db.exists("File", {"file_url": url}))

	def test_the_ready_lines_become_cards_with_what_the_file_says(self):
		frappe.db.set_value("Customer", self.customer, "email_id", "zz_holder@example.com")
		end = add_days(today(), 400)
		url = self.send(
			"ZZNOEL-0417;50.00;30.06.2099;zz_holder@example.com", "ZZNOEL-0418;80;;", "ZZNOEL-0431;;;"
		)
		done = api.import_gift_cards(url, sold="with", default_end=cstr(end))
		self.assertEqual(done, {"made": 2, "left": [], "next": None})
		dated, other = (ledger.get_card(code) for code in ("ZZNOEL-0417", "ZZNOEL-0418"))
		held = frappe.db.get_value("Coupon Code", dated.name, ["customer", "valid_upto"], as_dict=True)
		self.assertEqual((held.customer, getdate(held.valid_upto)), (self.customer, date(2099, 6, 30)))
		self.assertEqual(getdate(other.valid_upto), getdate(end))
		self.assertEqual(flt(other.get(ledger.BALANCE)), 80)
		shown = api.get_gift_card(ledger.get_ref(other.name))
		self.assertEqual(
			(shown["source"], [move["kind"] for move in shown["moves"]]), ("imported", ["imported"])
		)
		self.assertFalse(frappe.db.exists("File", {"file_url": url}), "a list of codes stayed on the server")

	def test_the_same_file_twice_makes_no_second_card(self):
		lines = ["ZZNOEL-0417;50.00;;"]
		api.import_gift_cards(self.send(*lines), sold="with")
		again = self.send(*lines)
		self.assertEqual(api.check_gift_card_file(again)["ready"], 0)
		self.assertEqual(api.import_gift_cards(again, sold="with")["made"], 0)
		self.assertEqual(frappe.db.count("Coupon Code"), 1)

	def test_the_merchant_says_which_balance_counts(self):
		url = self.send("ZZNOEL-0417;100;12", title="code;initial balance;current balance")
		seen = api.check_gift_card_file(url)
		self.assertEqual((seen["unsure"], seen["missing"], seen["ready"]), (["amount"], ["amount"], 0))
		self.assertEqual(seen["samples"], [["ZZNOEL-0417", "100", "12"]])
		with self.assertRaises(frappe.ValidationError):
			api.import_gift_cards(url, sold="with")
		for columns in ({"code": 0, "amount": 0}, {"code": 0, "amount": 7}):
			with self.subTest(columns=columns), self.assertRaises(frappe.ValidationError):
				api.check_gift_card_file(url, columns)
		chosen = {"code": 0, "amount": 2, "valid_upto": None}
		self.assertEqual(api.check_gift_card_file(url, chosen)["amount"], 12)
		api.import_gift_cards(url, sold="with", columns=chosen)
		self.assertEqual(flt(ledger.get_card("ZZNOEL-0417").get(ledger.BALANCE)), 12)

	def test_a_code_the_database_holds_for_the_same_stops_its_line_alone(self):
		from unittest.mock import patch

		api.import_gift_cards(self.send("ZZNOEL-0417;50;;"), sold="with")
		lines = ("ZZNO\u00cbL-0417;50;;", "ZZNOEL-0418;80;;")
		seen = api.check_gift_card_file(self.send(*lines))
		self.assertEqual([bool(row["error"]) for row in seen["rows"]], [True, False])
		with patch.object(card_import, "get_known_codes", return_value=set()):  # made since the check
			done = api.import_gift_cards(self.send(*lines), sold="with")
		self.assertEqual((done["made"], [row["row"] for row in done["left"]]), (1, [2]))
		self.assertEqual(frappe.db.count("Coupon Code"), 2)

	def test_a_long_file_goes_in_several_calls(self):
		from unittest.mock import patch

		url = self.send(*(f"ZZLONG-{index:04};10;;" for index in range(5)))
		with patch.object(card_import, "AT_A_TIME", 2):
			made, start = 0, 0
			while start is not None:
				done = api.import_gift_cards(url, sold="with", start=start)
				made, start = made + done["made"], done["next"]
		self.assertEqual((made, frappe.db.count("Coupon Code")), (5, 5))

	def test_an_answer_the_network_lost_is_said_again(self):
		url = self.send("ZZNOEL-0417;50;;", "ZZNOEL-0418;80;;")
		first, again = (api.import_gift_cards(url, sold="with", request_key="zz-import") for _ in range(2))
		self.assertEqual((first, first["made"], first["next"]), (again, 2, None))
		self.assertEqual(frappe.db.count("Coupon Code"), 2)

	def test_a_list_left_before_its_end_does_not_stay(self):
		url = self.send("ZZNOEL-0417;50;;")
		api.check_gift_card_file(url)
		api.forget_gift_card_file(url)
		self.assertFalse(frappe.db.exists("File", {"file_url": url}))

	def test_a_list_left_by_a_reload_goes_in_the_night(self):
		step = "dashboard/src/components/giftcards/import/CardFileStep.vue"
		with open(f"{frappe.get_app_source_path('commera')}/{step}") as source:
			self.assertIn(f"fieldname: '{card_import.SENT_FOR}'", source.read())
		left, begun, other = (self.send(f"ZZNOEL-041{n};50;;") for n in (7, 8, 9))
		yesterday = add_days(now_datetime(), -2)
		for url, sent_for, day in (
			(left, card_import.SENT_FOR, yesterday),
			(begun, card_import.SENT_FOR, now_datetime()),
			(other, None, yesterday),
		):
			values = {"attached_to_field": sent_for, "creation": day}
			frappe.db.set_value("File", {"file_url": url}, values, update_modified=False)
		card_import.forget_old_files()
		kept = [bool(frappe.db.exists("File", {"file_url": url})) for url in (left, begun, other)]
		self.assertEqual(kept, [False, True, True])
		nightly = importlib.import_module("commera.hooks").scheduler_events["daily"]
		self.assertIn("commera.commera_loyalty.card_import.forget_old_files", nightly)

	def test_an_address_two_customers_have_is_nobodys(self):
		frappe.set_user("Administrator")
		other = frappe.copy_doc(frappe.get_doc("Customer", self.customer))
		other.customer_name = "ZZ Twin"
		other.portal_users = []
		other.insert(ignore_permissions=True)
		for name in (self.customer, other.name):
			frappe.db.set_value("Customer", name, "email_id", "ZZ_twin@example.com")
		self.assertEqual(find_customers({"zz_twin@example.com"}), {})
		frappe.db.set_value("Customer", other.name, "email_id", None)
		self.assertEqual(find_customers({"zz_twin@example.com"}), {"zz_twin@example.com": self.customer})

	def test_how_they_were_sold_is_answered_and_without_vat_names_its_account(self):
		url = self.send("ZZNOEL-0417;50.00;;")
		for sold, account in (("", None), ("maybe", None), ("without", None), ("without", "Cash - _TC")):
			with self.subTest(sold=sold, account=account), self.assertRaises(frappe.ValidationError):
				api.import_gift_cards(url, sold=sold, account=account)
		self.assertEqual(frappe.db.count("Coupon Code"), 0)
		if not frappe.get_meta("Coupon Code").has_field(SALE_ACCOUNT):
			return
		accounts = api.check_gift_card_file(url)["accounts"]
		self.assertTrue(accounts, f"{hooks.COMPANY} has no account for what it owes")
		api.import_gift_cards(url, sold="without", account=accounts[0]["name"])
		card = ledger.get_card("ZZNOEL-0417")
		kept = frappe.db.get_value("Coupon Code", card.name, [ORIGIN, SALE_ACCOUNT])
		self.assertEqual(kept, ("Sold without VAT", accounts[0]["name"]))
		self.assertEqual(api.get_gift_card(ledger.get_ref(card.name))["vat"], "at_use")

	def test_a_file_anybody_can_open_or_that_is_no_table_is_refused(self):
		for url in (self.send("ZZNOEL-0417;50;;", private=0), self.send()):
			with self.assertRaises(frappe.ValidationError):
				api.check_gift_card_file(url)
		missing = api.check_gift_card_file(self.send("Alex;1", title="name;visits"))
		self.assertEqual(missing["missing"], ["code", "amount"])
		self.assertEqual(frappe.session.user, make_staff())
