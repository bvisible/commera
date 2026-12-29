# //// Neoffice — added file (no upstream equivalent). The old shop's live promotional codes, taken into Commera.
"""A code a customer holds at the switch keeps working: its ERP Pricing Rule becomes a shop rule, with the same value,
dates, uses left and holder. What the shop cannot do is reported."""

from unittest.mock import patch

import frappe
from frappe.utils.data import add_days, flt, getdate, today

from commera.discounts import records
from commera.discounts.codes import get_code_discount
from commera.discounts.neo_codes import get_coupon
from commera.discounts.shop_discount import DiscountCodeError
from commera.tests import test_payment_hooks as hooks
from commera.tests.test_gift_cards import GiftCardCartCase
from commera.webshop_catalog import coupons, left_behind, migration


def make_coupon(code: str, rule: dict | None = None, **values):
	name = f"ZZ {code}"
	pricing_rule = frappe.get_doc(
		{
			"doctype": "Pricing Rule",
			"title": name,
			"apply_on": "Transaction",
			"selling": 1,
			"coupon_code_based": 1,
			"company": hooks.COMPANY,
			"currency": frappe.get_cached_value("Company", hooks.COMPANY, "default_currency"),
			"price_or_product_discount": "Price",
			"rate_or_discount": "Discount Percentage",
			"discount_percentage": 10,
			**(rule or {}),
		}
	).insert(ignore_permissions=True)
	return frappe.get_doc(
		{
			"doctype": "Coupon Code",
			"coupon_name": name,
			"coupon_type": "Promotional",
			"coupon_code": code,
			"pricing_rule": pricing_rule.name,
			**values,
		}
	).insert(ignore_permissions=True)


def discount_of(code: str):
	name = get_code_discount(code)
	return name and records.get(name)


class CouponMigrationCase(GiftCardCartCase):
	def migrate(self) -> dict:
		self.journal = {}
		return coupons.run_codes(self.journal)


class TestCouponMigration(CouponMigrationCase):
	def test_a_live_code_keeps_its_value_dates_and_uses_left(self):
		ends = add_days(today(), 30)
		make_coupon("ZZTEN", maximum_use=5, used=2, valid_from=today(), valid_upto=ends)

		report = self.migrate()

		self.assertIn("ZZTEN", report["created"])
		discount = discount_of("ZZTEN")
		self.assertEqual(
			(discount.method, discount.discount_type, discount.value_type, flt(discount.value)),
			("Code", "Amount Off Order", "Percentage", 10),
		)
		coupon = get_coupon("ZZTEN")
		self.assertEqual((coupon.maximum_use, coupon.used, getdate(coupon.valid_upto)), (5, 2, getdate(ends)))

	def test_the_code_takes_its_part_off_a_cart(self):
		make_coupon("ZZCART", {"rate_or_discount": "Discount Amount", "discount_amount": 7})
		self.migrate()
		cart = frappe.get_doc(
			{
				"doctype": "Commera Cart",
				"cart_key": frappe.generate_hash(length=20),
				"lines": [{"item_code": self.item_code, "qty": 1, "selected": 1}],
			}
		)
		total = cart.get_priced_cart()["total"]

		cart.add_discount_code("zzcart")

		self.assertEqual(flt(cart.get_priced_cart()["total"], 2), flt(total - 7, 2))

	def test_a_code_of_one_customer_stays_theirs(self):
		make_coupon("ZZMINE", customer=self.customer, maximum_use=1)
		self.migrate()
		cart = frappe.get_doc(
			{
				"doctype": "Commera Cart",
				"cart_key": frappe.generate_hash(length=20),
				"lines": [{"item_code": self.item_code, "qty": 1, "selected": 1}],
			}
		)

		with self.assertRaisesRegex(DiscountCodeError, "another customer"):
			cart.add_discount_code("ZZMINE")

	def test_a_code_on_some_items_keeps_them(self):
		make_coupon("ZZITEM", {"apply_on": "Item Code", "items": [{"item_code": self.item_code}]})
		self.migrate()
		discount = discount_of("ZZITEM")
		self.assertEqual(discount.discount_type, "Amount Off Products")
		self.assertEqual(
			[(row.role, row.target_type, row.target) for row in discount.targets],
			[("Applies To", "Item", self.item_code)],
		)

	def test_a_dead_code_is_left_where_it_is(self):
		make_coupon("ZZSPENT", maximum_use=1, used=1)
		make_coupon("ZZOLD", valid_from=add_days(today(), -40), valid_upto=add_days(today(), -1))

		report = self.migrate()

		self.assertFalse({"ZZSPENT", "ZZOLD"} & set(report["created"]))
		self.assertIsNone(discount_of("ZZSPENT"))

	def test_what_commera_cannot_do_is_reported(self):
		make_coupon(
			"ZZRATE",
			{
				"rate_or_discount": "Rate",
				"rate": 5,
				"apply_on": "Item Code",
				"items": [{"item_code": self.item_code}],
			},
		)

		report = self.migrate()

		self.assertIn("ZZRATE", report["not_taken"])
		self.assertIsNone(discount_of("ZZRATE"))

	def test_running_again_makes_no_second_one_and_undo_removes_them(self):
		make_coupon("ZZONCE")
		self.migrate()
		first = discount_of("ZZONCE").name

		self.assertNotIn("ZZONCE", coupons.run_codes(self.journal)["created"])
		self.assertEqual(discount_of("ZZONCE").name, first)

		coupons.undo_codes(self.journal)

		self.assertIsNone(discount_of("ZZONCE"))
		self.assertFalse(frappe.db.get_value("Pricing Rule", first, "custom_applied_by_shop"))
		self.assertTrue(frappe.db.exists("Coupon Code", {"coupon_code": "ZZONCE", "pricing_rule": first}))


class TestTheMerchantIsTold(CouponMigrationCase):
	def setUp(self):
		super().setUp()
		frappe.local.lang = "en"
		for coupon in coupons.get_live_coupons():  # those the site has of its own
			frappe.db.set_value(
				"Coupon Code", {"coupon_code": coupon.coupon_code}, "coupon_type", "Gift Card"
			)

	def make_cumulative(self, code: str, **values):
		"""It counts what the customer bought over a time: nothing here does."""
		ends = add_days(today(), 30)
		return make_coupon(code, {"is_cumulative": 1, "valid_from": today(), "valid_upto": ends, **values})

	def read_home(self) -> list[str]:
		return [line["text"] for line in left_behind.get_lines()]

	def test_a_code_that_stops_working_is_named_before_and_after_until_nobody_waits_for_it(self):
		self.make_cumulative("ZZSUM")
		off = self.make_cumulative("ZZOFF").pricing_rule  # it gave nothing there either
		frappe.db.set_value("Pricing Rule", off, "disable", 1)
		make_coupon("ZZGOOD")
		self.assertEqual(coupons.find_not_taken(), ["ZZSUM"])

		left_behind.write_kept({})
		left_behind.keep({"codes": self.migrate()})
		[said] = self.read_home()
		self.assertIn("stop working: ZZSUM.", said)

		frappe.db.set_value("Coupon Code", {"coupon_code": "ZZSUM"}, {"maximum_use": 1, "used": 1})
		self.assertEqual(self.read_home(), [])

	def test_many_codes_are_counted_not_listed(self):
		for number in range(7):
			self.make_cumulative(f"ZZSUM{number}")
		left_behind.write_kept({})
		left_behind.keep({"codes": self.migrate()})
		[said] = self.read_home()
		self.assertIn("ZZSUM4, and 2 more.", said)
		self.assertNotIn("ZZSUM5", said)


class TestTheStep(CouponMigrationCase):
	def test_the_codes_are_a_step_of_the_migration_and_of_its_undo(self):
		make_coupon("ZZSTEP")

		# This site has no webshop: the step is run with no product.
		no_product = patch.object(migration, "get_included_products", return_value=([], {}))
		with patch.object(frappe.db, "commit"), no_product:
			report = migration.run_steps(["codes"])
			self.assertIn("ZZSTEP", report["codes"]["created"])
			migration.rollback(["codes"])

		self.assertIsNone(discount_of("ZZSTEP"))
