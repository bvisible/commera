# //// Neoffice — added file (no upstream equivalent). The merchant's loyalty settings (commera_loyalty/program.py).
"""One screen over ERPNext's Loyalty Program: what it saves is what the till, the desk and the shop credit with."""

import frappe
from frappe.utils.data import add_days, flt, getdate, today

from commera.api.admin import loyalty as api
from commera.commera_loyalty import program
from commera.tests import test_loyalty_points as loyalty
from commera.tests.test_loyalty_earning import LEVELS, EarningCase
from commera.tests.test_offline_payments import make_staff


class TestTheLoyaltySettings(EarningCase):
	def setUp(self):
		super().setUp()
		frappe.db.savepoint(
			"one_test"
		)  # the class is rolled back as a whole: each test takes back its program
		self.addCleanup(frappe.db.rollback, save_point="one_test")
		frappe.set_user(make_staff())

	def save(self, **values):
		frappe.set_user(make_staff())
		version = api.get_loyalty_settings()["version"]
		return api.save_loyalty_settings({"version": version, **values})

	def as_sent(self, levels):
		return [{key: level[key] for key in ("id", "name", "from", "points")} for level in levels]

	def test_the_program_is_read_in_the_merchants_words(self):
		seen = api.get_loyalty_settings()
		self.assertEqual((seen["enabled"], seen["program"]), (True, LEVELS))
		self.assertEqual([level["name"] for level in seen["levels"]], ["Bronze", "Silver", "Gold"])
		self.assertEqual([level["from"] for level in seen["levels"]], [0, 500, 2000])
		self.assertEqual(seen["worth"], flt(100 * loyalty.FACTOR, 2))

	def test_what_is_saved_is_what_a_purchase_earns(self):
		levels = self.as_sent(api.get_loyalty_settings()["levels"])
		levels[0]["points"] = 1.5
		saved = self.save(levels=levels, worth=8, valid_months=24)
		self.assertEqual((saved["levels"][0]["points"], saved["worth"], saved["valid_months"]), (1.5, 8, 24))
		self.assertEqual(frappe.db.get_value("Loyalty Program", LEVELS, "expiry_duration"), 730)
		frappe.set_user("Administrator")
		self.assertEqual(self.announced(), 150)

	def test_saving_what_was_read_changes_nothing(self):
		rules = lambda: frappe.get_all(  # noqa: E731
			"Loyalty Program Collection",
			{"parent": LEVELS},
			["tier_name", "min_spent", "collection_factor"],
			order_by="min_spent",
		)
		frappe.db.set_value(
			"Loyalty Program Collection", {"parent": LEVELS, "tier_name": "Bronze"}, "collection_factor", 3
		)
		kept = {"expiry_duration": 400, "conversion_factor": 0.00125}
		frappe.db.set_value("Loyalty Program", LEVELS, dict(kept))
		frappe.clear_document_cache("Loyalty Program", LEVELS)
		before, seen = rules(), api.get_loyalty_settings()
		self.save(
			enabled=1,
			worth=seen["worth"],
			valid_months=seen["valid_months"],
			levels=self.as_sent(seen["levels"]),
		)
		self.assertEqual(rules(), before)
		self.assertEqual(frappe.db.get_value("Loyalty Program", LEVELS, list(kept), as_dict=True), kept)

	def test_a_level_keeps_its_row_and_one_added_meanwhile_is_not_lost(self):
		seen = api.get_loyalty_settings()
		levels = self.as_sent(seen["levels"])
		levels[1]["points"] = 2.5
		saved = self.save(levels=levels, version=seen["version"])
		self.assertEqual([level["id"] for level in saved["levels"]], [level["id"] for level in levels])
		self.assertEqual(saved["levels"][1]["points"], 2.5)
		with self.assertRaisesRegex(frappe.ValidationError, "meantime"):
			self.save(levels=levels[:2], version=seen["version"])
		# A window opened before the first program knows none: its levels do not take the place of these.
		with self.assertRaisesRegex(frappe.ValidationError, "meantime"):
			self.save(levels=levels[:2], version=None)
		self.assertEqual(len(self.save(levels=levels[:2], version=saved["version"])["levels"]), 2)

	def test_points_without_an_end_are_there_for_ever(self):
		self.save(valid_months="")
		frappe.set_user("Administrator")
		bill = self.bill((self.item_code, 100))
		end = frappe.db.get_value("Loyalty Point Entry", {"invoice": bill.name}, "expiry_date")
		self.assertGreater(getdate(end), getdate(add_days(today(), 36500)))

	def test_a_program_the_till_alone_credits_with_goes_on(self):
		frappe.db.set_single_value(loyalty.SETTINGS, "enabled", 0)
		seen = api.get_loyalty_settings()
		self.assertEqual((seen["enabled"], seen["earned_elsewhere"]), (False, True))
		self.save(enabled=0, worth=seen["worth"], valid_months=seen["valid_months"])
		self.assertIsNone(frappe.db.get_value("Loyalty Program", LEVELS, "to_date"))
		self.assertTrue(self.save(enabled=1)["enabled"])

	def test_the_customers_are_counted_at_their_level(self):
		self.spend_before(600)
		counts = {level["name"]: level["customers"] for level in api.get_loyalty_settings()["levels"]}
		self.assertEqual(counts["Silver"], 1)
		self.assertEqual(sum(counts.values()), frappe.db.count("Customer", {"loyalty_program": LEVELS}))

	def test_switched_off_nobody_earns_and_what_was_earned_stays(self):
		self.spend_before(400)
		self.assertFalse(self.save(enabled=0)["enabled"])
		self.assertLess(getdate(frappe.db.get_value("Loyalty Program", LEVELS, "to_date")), getdate(today()))
		frappe.set_user("Administrator")
		bill = self.bill((self.item_code, 100))
		self.assertFalse(frappe.db.exists("Loyalty Point Entry", {"invoice": bill.name}))
		self.assertTrue(self.save(enabled=1)["enabled"])
		self.assertIsNone(frappe.db.get_value("Loyalty Program", LEVELS, "to_date"))
		self.assertEqual(loyalty.points.get_points(self.customer, LEVELS, loyalty.hooks.COMPANY), 400)

	def test_the_end_of_a_program_comes_back_with_it(self):
		end = getdate(add_days(today(), 90))
		frappe.db.set_value("Loyalty Program", LEVELS, "to_date", end)
		self.save(enabled=0)
		self.save(enabled=1)
		self.assertEqual(getdate(frappe.db.get_value("Loyalty Program", LEVELS, "to_date")), end)

	def test_a_shop_without_a_program_gets_one_that_everybody_is_in(self):
		frappe.set_user("Administrator")
		frappe.db.set_single_value(loyalty.SETTINGS, {"loyalty_program": None, "enabled": 0})
		frappe.db.set_value(
			"Loyalty Program", {"company": loyalty.hooks.COMPANY}, "to_date", add_days(today(), -1)
		)
		frappe.clear_cache(doctype="Loyalty Program")
		frappe.set_user(make_staff())
		seen = api.get_loyalty_settings()
		self.assertEqual((seen["program"], seen["enabled"], seen["levels"]), (None, False, []))
		wanted = {"enabled": 1, "worth": 5, "levels": [{"name": "Member", "from": 0, "points": 1}]}
		with self.assertRaisesRegex(frappe.ValidationError, "account"):
			self.save(**wanted)
		account = next(row["name"] for row in seen["accounts"] if loyalty.EXPENSE in row["name"])
		saved = self.save(**wanted, account=account)
		made = frappe.get_doc("Loyalty Program", saved["program"])
		self.assertEqual((made.auto_opt_in, made.expiry_duration, made.expense_account), (1, 0, account))
		self.assertEqual((saved["enabled"], saved["accounts"]), (True, []))

	def test_levels_that_say_nothing_or_two_things_are_refused(self):
		first = {"name": "Bronze", "from": 0, "points": 1}
		for levels in (
			[],
			[{**first, "name": " "}],
			[{**first, "points": 0}],
			[first, {"name": "bronze", "from": 500, "points": 2}],
			[first, {"name": "Silver", "from": 0, "points": 2}],
			[first, {"name": "Silver", "from": 500, "points": 2}, {"name": "Gold", "from": 500, "points": 3}],
		):
			with self.subTest(levels=levels), self.assertRaises(frappe.ValidationError):
				self.save(levels=levels)
		with self.assertRaises(frappe.ValidationError):
			self.save(worth=0)

	def test_the_gauge_is_shown_unless_the_merchant_keeps_it(self):
		self.assertTrue(self.save(show_gauge=1)["show_gauge"])
		frappe.set_user("Administrator")
		self.assertTrue(self.state()["standing"])
		self.assertFalse(self.save(show_gauge=0)["show_gauge"])
		frappe.set_user("Administrator")
		frappe.local.request_cache.clear()
		state = self.state()
		self.assertIsNone(state["standing"])
		self.assertTrue(state["earn"])

	def test_the_preview_follows_what_is_being_written(self):
		levels = [{"name": "Start", "from": 0, "points": 1}, {"name": "Top", "from": 1000, "points": 2}]
		seen = api.preview_loyalty_gauge(levels)
		self.assertIn("840", seen["spent"])
		self.assertEqual((seen["standing"]["name"], seen["standing"]["next"]), ("Start", "Top"))
		self.assertIsNone(api.preview_loyalty_gauge(levels[:1]))

	def test_only_who_runs_the_shop_reads_or_writes_them(self):
		for user in ("Guest", self.contact_email):
			frappe.set_user(user)
			for call in (
				lambda: api.get_loyalty_settings(),
				lambda: api.save_loyalty_settings({"worth": 500}),
				lambda: api.preview_loyalty_gauge([]),
			):
				with self.subTest(user=user), self.assertRaises(frappe.PermissionError):
					call()

	def test_a_month_is_read_back_as_it_was_written(self):
		for months in (1, 2, 3, 6, 12, 18, 24, 36, 60):
			with self.subTest(months=months):
				self.assertEqual(self.save(valid_months=months)["valid_months"], months)
		self.assertEqual(self.save(valid_months="")["valid_months"], 0)
		self.assertEqual(program.get_settings()["valid_months"], 0)
