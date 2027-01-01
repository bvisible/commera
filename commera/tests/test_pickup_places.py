# //// Neoffice — added file (no upstream equivalent). What a pickup place tells who comes, and what the merchant sets.
"""The hours are Neoffice's: `FakeHours` answers as its engine does, and the CI, which has no theme, plays the same week."""

import datetime
from unittest import skipUnless
from unittest.mock import patch

import frappe
from frappe.core.doctype.user_permission.test_user_permission import create_user
from frappe.tests import IntegrationTestCase
from frappe.utils.data import get_time

from commera import pickup_places
from commera.api.admin.settings import get_locations, save_pay_at_pickup, save_pickup_address
from commera.commera_b2b.offline import PICKUP
from commera.commera_payment_gateways.connectors import get_available_payment_modes
from commera.platform.roles import COMMERA_ADMIN
from commera.tests.test_admin_orders import COMPANY

MERCHANT = "pickup-places-merchant@example.com"
MONDAY = datetime.date(2027, 1, 4)
WEEK = (
	*((day, "08:00", "12:00") for day in ("Monday", "Tuesday", "Thursday", "Friday")),
	*((day, "13:30", "18:30") for day in ("Monday", "Tuesday", "Thursday", "Friday")),
	("Saturday", "09:00", "16:00"),
)


class FakeHours:
	"""neoffice_theme.opening_hours.engine, over one week and its closures."""

	def __init__(self, hours=WEEK, closures=()):
		self.settings = frappe._dict(
			hours=[{"weekday": day, "opens": opens, "closes": closes} for day, opens, closes in hours],
			closures=list(closures),
		)

	def get_settings(self):
		return frappe._dict(self.settings, as_dict=lambda: dict(self.settings))

	def schedule(self, settings=None):
		settings, periods = settings or self.get_settings(), {}
		for row in settings.hours:
			periods.setdefault(pickup_places.WEEKDAYS.index(row["weekday"]), []).append(
				(get_time(row["opens"]), get_time(row["closes"]))
			)
		return frappe._dict(
			periods={day: sorted(rows) for day, rows in periods.items()},
			closures=[frappe._dict(from_date=first, to_date=last) for first, last in settings.closures],
			configured=bool(periods),
		)

	def periods_on(self, day, sched):
		if any(closure.from_date <= day <= closure.to_date for closure in sched.closures):
			return []
		return sched.periods.get(day.weekday(), [])

	def end_of(self, day, opens, closes):
		return datetime.datetime.combine(day, closes)

	def status_at(self, now, sched):
		for offset in range(15):
			day = now.date() + datetime.timedelta(days=offset)
			for opens, closes in self.periods_on(day, sched):
				start, end = datetime.datetime.combine(day, opens), datetime.datetime.combine(day, closes)
				if start <= now < end:
					return frappe._dict(is_open=1, closes_at=end, next_opening=None)
				if start > now:
					return frappe._dict(is_open=0, closes_at=None, next_opening=start)
		return frappe._dict(is_open=0, closes_at=None, next_opening=None)


def at(hour: int, minute: int = 0, day: int = 0) -> datetime.datetime:
	return datetime.datetime.combine(MONDAY + datetime.timedelta(days=day), datetime.time(hour, minute))


class PlaceCase(IntegrationTestCase):
	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.set_user, "Administrator")
		# Who may write a stock sets the place that hands its goods over.
		create_user(MERCHANT, COMMERA_ADMIN, "Item Manager")
		self.place = (
			frappe.get_doc(
				{
					"doctype": "Warehouse",
					"warehouse_name": f"ZZ Pickup Place {frappe.generate_hash(length=6)}",
					"company": COMPANY,
					"custom_store_pickup": 1,
				}
			)
			.insert(ignore_permissions=True)
			.name
		)

	def with_hours(self, engine):
		patcher = patch.object(pickup_places, "get_engine", lambda: engine)
		patcher.start()
		self.addCleanup(patcher.stop)
		return engine

	def save(self, **pickup) -> dict:
		values = {"address_line1": "1 Pickup Street", "city": "Lausanne", "country": self.country()}
		with self.set_user(MERCHANT):
			screen = save_pickup_address(self.place, values, pickup)
		return next(row for row in screen["warehouses"] if row["name"] == self.place)["pickup"]

	def country(self) -> str:
		return frappe.get_cached_value("Company", COMPANY, "country")

	def describe(self, now) -> dict:
		return pickup_places.describe_place(self.place, now)


class TestWhenAnOrderCanBeCollected(PlaceCase):
	def ready(self, now, delay: int, engine=None):
		engine = self.with_hours(engine or FakeHours())
		return pickup_places.get_ready_time(now, delay, engine.schedule())

	def test_two_hours_of_preparation_are_two_hours_of_opening(self):
		for now, expected in (
			(at(9), at(11)),
			(at(9, 10), at(11, 30)),  # said on the half hour
			(at(11), at(14, 30)),  # one hour before noon, one from half past one
			(at(18), at(9, 30, day=1)),
			(at(18, day=1), at(9, 30, day=3)),  # closed on Wednesday
			(at(20, day=5), at(10, day=7)),  # Saturday evening
		):
			with self.subTest(now=now):
				self.assertEqual(self.ready(now, 120), expected)

	def test_a_closure_is_never_promised(self):
		closed = FakeHours(closures=[(MONDAY, MONDAY + datetime.timedelta(days=4))])

		self.assertEqual(self.ready(at(9), 60, closed), at(10, day=5))

	def test_days_are_counted_on_the_calendar_then_wait_for_the_doors(self):
		self.assertEqual(self.ready(at(9), 2 * pickup_places.DAY), at(8, day=3))

	def test_a_place_that_never_opens_promises_nothing(self):
		closed = FakeHours(closures=[(MONDAY, MONDAY + datetime.timedelta(days=60))])

		self.assertIsNone(self.ready(at(9), 60, closed))

	def test_the_promise_says_until_when_it_is_open_that_day(self):
		engine = self.with_hours(FakeHours())

		promise = pickup_places.describe_promise(120, engine.schedule(), at(9))

		self.assertEqual(
			(promise["text"], promise["until"]),
			("Ready today from 11:00", "open 8:00 to 12:00, 13:30 to 18:30"),
		)
		self.assertIsNone(pickup_places.describe_promise(0, engine.schedule(), at(9)))

	def test_without_hours_the_time_alone_is_promised(self):
		self.with_hours(None)
		self.save(delay=120)

		place = self.describe(at(9))

		self.assertEqual(place["promise"]["text"], "Ready in 2 hours")
		self.assertIsNone(place["hours"])


class TestWhatAPlaceSays(PlaceCase):
	def test_its_week_its_day_and_its_closures(self):
		self.with_hours(FakeHours(closures=[(MONDAY + datetime.timedelta(days=3),) * 2]))
		self.save(delay=60, instructions="  Ring at the back.  ")

		place = self.describe(at(10))

		self.assertEqual(place["instructions"], "Ring at the back.")
		hours = place["hours"]
		self.assertEqual((hours["is_open"], hours["now"]), (True, "Open until 12:00"))
		self.assertEqual(
			[row["days"] for row in hours["week"]], ["Monday and Tuesday", "Thursday and Friday", "Saturday"]
		)
		self.assertEqual(hours["closures"], ["January 7"])
		self.assertEqual(self.describe(at(20))["hours"]["now"], "Opens tomorrow at 8:00")

	def test_its_own_hours_replace_the_week_and_keep_the_closures(self):
		self.with_hours(FakeHours(closures=[(MONDAY, MONDAY)]))
		own = [{"weekday": "Monday", "opens": "10:00", "closes": "11:00"}]
		self.save(own_hours=1, hours=[*own, {"weekday": "Tuesday", "opens": "10:00", "closes": "11:00"}])

		hours = self.describe(at(10))["hours"]

		self.assertFalse(hours["is_open"])
		self.assertEqual(hours["now"], "Opens tomorrow at 10:00")


class TestWhatTheMerchantSets(PlaceCase):
	def test_a_choice_not_sent_stays(self):
		self.with_hours(FakeHours())
		self.save(delay=120, instructions="Ring at the back.")

		kept = self.save(instructions="Come to the counter.")

		self.assertEqual((kept["delay"], kept["instructions"]), (120, "Come to the counter."))
		self.assertEqual(kept["summary"], "Ready in 2 hours · Neoffice hours")

	def test_hours_that_make_no_sense_are_refused(self):
		self.with_hours(FakeHours())
		monday = {"weekday": "Monday"}
		for hours in (
			[{**monday, "opens": "18:00", "closes": "08:00"}],
			[{**monday, "opens": "", "closes": "08:00"}],
			[
				{**monday, "opens": "08:00", "closes": "12:00"},
				{**monday, "opens": "11:00", "closes": "14:00"},
			],
			[{"weekday": "Someday", "opens": "08:00", "closes": "12:00"}],
			[],
		):
			with self.subTest(hours=hours), self.assertRaises(frappe.ValidationError):
				self.save(own_hours=1, hours=hours)

	def test_a_time_out_of_the_list_is_refused(self):
		with self.assertRaises(frappe.ValidationError):
			self.save(delay=7)

	def test_paying_in_store_is_off_until_the_merchant_turns_it_on(self):
		self.addCleanup(frappe.clear_cache)
		self.assertNotIn(PICKUP, get_available_payment_modes())
		with self.set_user(MERCHANT):
			self.assertFalse(get_locations()["pays_at_pickup"])
			self.assertTrue(save_pay_at_pickup(1)["pays_at_pickup"])
		self.assertIn(PICKUP, get_available_payment_modes())
		with self.set_user(MERCHANT):
			self.assertFalse(save_pay_at_pickup(0)["pays_at_pickup"])

	def test_a_visitor_sets_nothing(self):
		with self.set_user("Guest"), self.assertRaises(frappe.PermissionError):
			save_pay_at_pickup(1)


class TestTheHoursOfNeoffice(PlaceCase):
	@skipUnless("neoffice_theme" in frappe.get_installed_apps(), "the opening hours are Neoffice's theme")
	def test_the_real_engine_answers_what_the_fake_one_does(self):
		real, fake = pickup_places.get_engine(), FakeHours()
		settings = frappe._dict(fake.get_settings(), note="")
		theirs, ours = real.schedule(settings), fake.schedule()

		self.assertEqual(theirs.periods, ours.periods)
		for now in (at(9), at(12, 30), at(20, day=5)):
			with self.subTest(now=now):
				said, expected = real.status_at(now, sched=theirs), fake.status_at(now, ours)
				self.assertEqual(
					(bool(said.is_open), said.closes_at, said.next_opening),
					(bool(expected.is_open), expected.closes_at, expected.next_opening),
				)
