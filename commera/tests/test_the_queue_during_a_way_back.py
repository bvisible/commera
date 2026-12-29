# //// Neoffice — added file (no upstream equivalent)
"""A shop of thousands of pages is cleaned while others buy: Frappe refuses the background jobs of everybody once too many wait,
and a test never sees it, since Frappe runs its own there at once. The queue is played here."""

import re
from datetime import UTC, datetime
from itertools import pairwise
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.model import delete_doc
from frappe.website import utils as website_utils

from commera.commera_ecommerce.doctype.commera_menu import site_menus
from commera.commera_ecommerce.doctype.commera_menu.commera_menu import create_entry, create_menu
from commera.search import sync
from commera.search.test_search_price_events import PriceJobTestCase
from commera.search.test_search_prices import PRODUCT
from commera.tests.test_the_way_back import PaymentCase, WayBackCase
from commera.webshop_catalog import lots, migration, takeover, way_back

COLLECTION, PAGE, MENU = "Commera Collection", "Style Attribute Variant", "Commera Menu"
ADDRESS = "Commera Old Address"
# 500 jobs and 50 a site (frappe.utils.background_jobs), and what one lot may add to those a lot waits for.
REFUSED_FROM, WELL_BELOW = 550, 160


class SiteQueue:
	"""The jobs of a site outside a test: they leave with the commit, a worker takes some at each nap of whoever waits,
	and past the limit nobody queues another."""

	def __init__(self, done_at_a_nap: int = 20, always_there: int = 0):
		self.done_at_a_nap, self.always_there, self.clock, self.highest = done_at_a_nap, always_there, 0, 0
		self.waiting, self.uncommitted, self.all = [], [], []
		self.let_the_others_in()

	def enqueue(self, method, queue="default", enqueue_after_commit=False, **kwargs):
		if queue == "default" and len(self.waiting) >= REFUSED_FROM:
			frappe.throw("Too many queued background jobs", exc=frappe.QueueOverloaded)
		job = SimpleNamespace(method=method, queue=queue, **{"names": [kwargs.get("name")], **kwargs})
		if enqueue_after_commit:
			self.uncommitted.append(job)
		else:
			self.take([job])

	def take(self, jobs: list) -> None:
		self.all += jobs
		self.waiting += [job for job in jobs if job.queue == "default"]
		self.highest = max(self.highest, len(self.waiting))

	def commit(self) -> None:
		jobs, self.uncommitted = self.uncommitted, []
		self.take(jobs)

	def nap(self, seconds: float) -> None:
		self.clock += seconds
		assert self.clock < 7200, "it waits for ever"
		del self.waiting[: self.done_at_a_nap]
		self.let_the_others_in()

	def let_the_others_in(self) -> None:
		missing = self.always_there - len(self.waiting)
		self.waiting += [SimpleNamespace(queue="default") for _job in range(missing)]

	def stay_high(self, others: int) -> None:
		"""Others bring jobs as fast as they leave: the count moves, and never comes down."""
		self.done_at_a_nap, bring = 20, self.let_the_others_in

		def bring_more_or_less():
			self.always_there = others + (30 if self.clock % 2 else 0)
			bring()

		self.let_the_others_in = bring_more_or_less
		self.let_the_others_in()

	def get_told(self, doctype: str) -> list:
		"""The jobs by which the search heard of this doctype."""
		return [
			job
			for job in self.all
			if str(job.method).startswith("commera.search.sync.") and job.doctype == doctype
		]


class QueueCase(WayBackCase):
	def play_the_queue(self, room: int = lots.ROOM, **kwargs) -> SiteQueue:
		"""`room` at 0: each lot waits for its own jobs to be done."""
		queue = SiteQueue(**kwargs)
		clock = SimpleNamespace(sleep=queue.nap, time=lambda: self.began + queue.clock)
		self.began = datetime.now(UTC).timestamp()
		for patcher in (
			patch.object(frappe, "enqueue", queue.enqueue),
			patch.object(lots, "count_waiting", side_effect=lambda: len(queue.waiting)),
			patch.object(lots, "time", clock),
			patch.object(lots, "ROOM", room),
			patch.object(lots, "BUSY", lots.BUSY if room else 0),
		):
			patcher.start()
			self.addCleanup(patcher.stop)
		frappe.db.commit.side_effect = queue.commit
		self.addCleanup(setattr, frappe.db.commit, "side_effect", None)
		return queue

	def add_what_a_big_shop_made(self, count: int) -> list[str]:
		"""Categories, which the search and Frappe follow as they do pages, and which a test makes a hundred times faster."""
		names = [f"zz-lot-{number:04}" for number in range(count)]
		for name in names:
			frappe.get_doc(
				{"doctype": COLLECTION, "name": name, "title": name, "route_slug": name}
			).db_insert()
		journal = migration.get_journal()
		journal["products"]["created"][COLLECTION] = [
			*journal["products"]["created"].get(COLLECTION, []),
			*names,
		]
		migration.save_journal(journal)
		return names

	def count_left(self, names: list) -> int:
		return frappe.db.count(COLLECTION, {"name": ("in", names)})


class TestTheQueueOfTheSite(QueueCase):  # role-check: ok we run the way back, or a job
	def test_a_long_cleaning_leaves_room_for_the_jobs_of_everybody(self):
		self.take_over()
		made = self.add_what_a_big_shop_made(620)
		queue = self.play_the_queue()

		migration.rollback()

		self.assertEqual(takeover.get_progress(), takeover.GIVEN_BACK)
		self.assertEqual(self.count_left(made), 0)
		self.assertLessEqual(queue.highest, WELL_BELOW)

	def test_it_goes_to_its_end_though_nobody_does_the_jobs(self):
		"""It adds next to nothing: Frappe's own job for each document removed is one for a lot."""
		self.take_over()
		made = self.add_what_a_big_shop_made(620)
		queue = self.play_the_queue(done_at_a_nap=0)

		report = migration.rollback()

		self.assertNotIn("stopped", report)
		self.assertEqual(self.count_left(made), 0)
		self.assertEqual(queue.clock, 0, "it waited for nothing")
		self.assertNotIn(lots.LINKS_OF_ONE, {job.method for job in queue.all})

	def test_the_search_hears_of_a_lot_once(self):
		self.take_over()
		made = self.add_what_a_big_shop_made(250)
		queue = self.play_the_queue()

		migration.rollback()

		told = queue.get_told(COLLECTION)
		self.assertLessEqual(set(made), {name for job in told for name in job.names})
		self.assertLessEqual(len(told), 6, "one a lot, and those of the other steps")
		self.assertEqual({job.queue for job in told}, {"default"}, "the other one is held by this very job")

	def test_a_stop_in_the_middle_of_a_lot_leaves_nothing_in_the_search_that_is_gone(self):
		self.take_over()
		made = self.add_what_a_big_shop_made(250)
		queue = self.play_the_queue()
		saved = []

		def commit():
			queue.commit()
			saved.append(set(made) - set(frappe.get_all(COLLECTION, pluck="name")))

		frappe.db.commit.side_effect = commit
		delete, asked = frappe.delete_doc, []

		def delete_until_the_server_stops(doctype, name, **kwargs):
			asked.append(name)
			if len(set(asked) & set(made)) > 170:
				raise SystemExit
			return delete(doctype, name, **kwargs)

		with patch.object(frappe, "delete_doc", delete_until_the_server_stops):
			self.assertRaises(SystemExit, migration.rollback)

		self.assertGreaterEqual(len(saved[-1]), 100)
		told = {name for job in queue.get_told(COLLECTION) for name in job.names}
		self.assertLessEqual(saved[-1], told)

	def test_a_queue_that_no_longer_moves_ends_the_pass_and_the_next_one_goes_on(self):
		self.take_over()
		made = self.add_what_a_big_shop_made(250)
		queue = self.play_the_queue(room=0)
		errors = frappe.db.count("Error Log")

		def commit():
			queue.commit()
			if self.count_left(made) < len(made):
				queue.done_at_a_nap = 0

		frappe.db.commit.side_effect = commit

		report = migration.rollback()

		self.assertIn("stopped", report)
		self.assertLessEqual(queue.highest, WELL_BELOW)
		self.assertTrue(takeover.is_returning())
		self.assertIn("products", migration.get_journal())
		left = self.count_left(made)
		self.assertTrue(0 < left < len(made), left)
		self.assertEqual(frappe.db.count("Error Log"), errors + 1, "whoever looks after the server reads it")

		frappe.db.commit.side_effect, queue.done_at_a_nap = queue.commit, 20
		way_back.go_on()
		self.assertEqual(self.count_left(made), 0)
		self.assertEqual(takeover.get_progress(), takeover.GIVEN_BACK)
		self.assertEqual(migration.get_journal(), {})

	def test_a_queue_that_others_keep_high_ends_the_pass_too(self):
		self.take_over()
		made = self.add_what_a_big_shop_made(250)
		queue = self.play_the_queue()
		errors = frappe.db.count("Error Log")
		at_the_end = []

		def commit():
			queue.commit()
			if self.count_left(made) < len(made) and not at_the_end:
				at_the_end.append(queue.stay_high(400))

		frappe.db.commit.side_effect = commit

		report = migration.rollback()

		self.assertIn("stopped", report)
		self.assertLessEqual(queue.clock, lots.PATIENCE + 60)
		self.assertEqual(frappe.db.count("Error Log"), errors + 1)
		self.assertIn("products", migration.get_journal())

	def test_a_queue_that_others_keep_high_but_not_full_makes_the_lots_smaller(self):
		self.take_over()
		made, left = self.add_what_a_big_shop_made(150), []
		queue = self.play_the_queue()
		queue.stay_high(250)

		def commit():
			queue.commit()
			left.append(self.count_left(made))

		frappe.db.commit.side_effect = commit

		self.assertNotIn("stopped", migration.rollback())

		self.assertEqual(takeover.get_progress(), takeover.GIVEN_BACK)
		self.assertLessEqual(queue.clock, lots.PATIENCE, "it waits once, not for each lot")
		self.assertLessEqual(max(before - after for before, after in pairwise(left)), 20)
		self.assertLess(queue.highest, 400, "a buyer's order is not refused")

	def test_what_a_full_queue_refused_to_hear_is_told_when_the_pass_ends(self):
		self.take_over()
		made = self.add_what_a_big_shop_made(150)
		queue = self.play_the_queue(done_at_a_nap=0)
		delete, asked = frappe.delete_doc, []

		def delete_until_others_fill_it(doctype, name, **kwargs):
			delete(doctype, name, **kwargs)
			asked.append(name)
			if len(set(asked) & set(made)) == lots.AT_ONCE:
				queue.waiting = [SimpleNamespace(queue="default")] * REFUSED_FROM

		with patch.object(frappe, "delete_doc", delete_until_others_fill_it):
			report = migration.rollback()

		self.assertIn("stopped", report)
		gone = set(made) - set(frappe.get_all(COLLECTION, pluck="name"))
		self.assertEqual(len(gone), lots.AT_ONCE)
		self.assertEqual(
			queue.uncommitted, [], "nobody saves after it: a takeover that comes back is refused"
		)
		self.assertLessEqual(gone, {name for job in queue.get_told(COLLECTION) for name in job.names})

	def test_a_site_where_jobs_always_wait_is_cleaned_all_the_same(self):
		self.take_over()
		made = self.add_what_a_big_shop_made(250)
		queue = self.play_the_queue(always_there=120)

		report = migration.rollback()

		self.assertNotIn("stopped", report)
		self.assertEqual(self.count_left(made), 0)
		self.assertLessEqual(queue.highest, 120 + 110)

	def test_no_wait_between_the_last_look_at_the_payments_and_the_end_of_what_takes_them(self):
		self.take_over()
		self.add_what_a_big_shop_made(80)
		queue, seen = self.play_the_queue(room=0, done_at_a_nap=5), []
		count, undo = way_back.count_open_payments, migration.UNDO["payments"]

		def look():
			queue.waiting += [SimpleNamespace(queue="default")] * 120  # others, at that very moment
			seen.append(queue.clock)
			return count()

		def undo_payments(journal):
			seen.append(queue.clock)
			return undo(journal)

		with (
			patch.object(way_back, "count_open_payments", look),
			patch.dict(migration.UNDO, payments=undo_payments),
		):
			migration.rollback()
		self.assertGreater(queue.clock, 0, "it waited before")
		self.assertEqual(len(seen), 2)
		self.assertEqual(seen[0], seen[1])

	def test_a_queue_that_others_fill_during_a_lot_costs_that_lot_only(self):
		self.take_over()
		made = self.add_what_a_big_shop_made(250)
		queue = self.play_the_queue()
		delete, asked = frappe.delete_doc, []

		def delete_while_others_work(doctype, name, **kwargs):
			asked.append(name)
			if len(set(asked) & set(made)) == 150:
				queue.waiting = [SimpleNamespace(queue="default")] * REFUSED_FROM
				queue.enqueue("another.app.hears_of_it")  # nothing of ours or of Frappe's is asked here
			return delete(doctype, name, **kwargs)

		with (
			patch.object(frappe, "delete_doc", delete_while_others_work),
			patch.object(frappe.db, "rollback", side_effect=lambda: queue.uncommitted.clear()) as undone,
		):
			report = migration.rollback()

		self.assertIn("stopped", report)
		undone.assert_called_once_with()
		self.assertIn("products", migration.get_journal())
		queue.waiting = []
		way_back.go_on()
		self.assertEqual(self.count_left(made), 0)
		self.assertEqual(takeover.get_progress(), takeover.GIVEN_BACK)

	def test_a_pass_ends_by_itself_before_its_job_is_cut(self):
		"""Frappe cuts a job at its limit wherever it is: in the middle of a document too."""
		self.take_over()
		made = self.add_what_a_big_shop_made(250)
		queue, delete = self.play_the_queue(room=0), frappe.delete_doc
		errors = frappe.db.count("Error Log")

		def delete_slowly(doctype, name, **kwargs):
			queue.clock += 0.15 if name in made else 0
			return delete(doctype, name, **kwargs)

		self.enterContext(patch.object(frappe, "delete_doc", delete_slowly))
		for started in (
			datetime.fromtimestamp(self.began - 1190, UTC),
			datetime.fromtimestamp(self.began - 1190, UTC).replace(tzinfo=None),
		):
			with self.subTest(started=started):
				left, queue.clock = self.count_left(made), 0
				job = SimpleNamespace(started_at=started, timeout=1500)
				with patch.object(lots, "get_current_job", return_value=job):
					report = way_back.go_back()
				self.assertIn("stopped", report)
				self.assertTrue(takeover.is_returning())
				self.assertEqual(self.count_left(made), left - lots.AT_ONCE, "one lot, then no time is left")
		self.assertGreater(self.count_left(made), 0)
		self.assertEqual(frappe.db.count("Error Log"), errors, "nothing is wrong: the next hour goes on")

		way_back.go_on()
		self.assertEqual(takeover.get_progress(), takeover.GIVEN_BACK)

	def test_a_takeover_does_not_start_on_what_is_not_cleaned(self):
		self.take_over()
		self.add_what_a_big_shop_made(250)
		self.play_the_queue(room=0, done_at_a_nap=0)
		migration.rollback()

		with patch.object(migration, "run_steps") as steps:
			self.assertRaises(lots.StoppedShort, migration.run)

		steps.assert_not_called()
		self.assertTrue(takeover.is_returning())

	def test_a_long_menu_goes_by_lots_its_entries_first(self):
		self.take_over()
		root = create_menu("ZZ Long Menu", "Header").name
		for number in range(5):
			create_entry(root, f"ZZ {number}", "URL", f"/zz-{number}", number)
		journal = migration.get_journal()
		journal["categories"].setdefault("created", {}).setdefault(MENU, []).append(root)
		migration.save_journal(journal)
		bounds = frappe.db.get_value(MENU, root, ["lft", "rgt"])
		names = frappe.get_all(MENU, {"lft": (">=", bounds[0]), "rgt": ("<=", bounds[1])}, pluck="name")
		self.assertEqual(len(names), 6)
		seen = self.look_at_each_commit(
			lambda: (frappe.db.count(MENU, {"name": ("in", names)}), bool(frappe.db.exists(MENU, root)))
		)

		with patch.object(lots, "AT_ONCE", 1):
			migration.rollback()

		self.assertEqual(sorted({left for left, _root in seen}, reverse=True), [6, 5, 4, 3, 2, 1, 0])
		self.assertTrue(all(there for left, there in seen if left), "the menu itself goes last")


class TestAPassThatHadToStop(QueueCase):  # role-check: ok we run the way back, or a job
	"""It leaves the worker to the others, and is taken up as soon as they are done, not an hour later."""

	def get_the_next_passes(self, queue) -> list:
		return [job for job in queue.all if job.method == way_back.GO_ON]

	def test_the_next_one_is_already_asked_for(self):
		self.take_over()
		made = self.add_what_a_big_shop_made(250)
		queue = self.play_the_queue(room=0, done_at_a_nap=0)

		self.assertIn("stopped", migration.rollback())
		names = []
		for _pass in range(2):
			*_before, following = self.get_the_next_passes(queue)
			self.assertEqual((following.queue, following.deduplicate), ("long", True))
			names.append(following.job_id)
			left, queue.waiting = self.count_left(made), []
			way_back.go_on(following.turn)
			self.assertLess(self.count_left(made), left)
		self.assertNotEqual(*names, "the one at work still holds its own name")

		queue.done_at_a_nap, asked = 20, len(self.get_the_next_passes(queue))
		way_back.go_on()
		self.assertEqual(takeover.get_progress(), takeover.GIVEN_BACK)
		self.assertEqual(len(self.get_the_next_passes(queue)), asked, "nothing is left to do")

	def test_one_that_could_do_nothing_leaves_it_to_the_hour(self):
		"""Asked for again at once, it would hold the worker of the long jobs ten minutes out of ten."""
		self.take_over()
		queue = self.play_the_queue(done_at_a_nap=0)
		queue.waiting = [SimpleNamespace(queue="default")] * 400
		with patch.object(lots, "has_saved", wraps=lots.has_saved) as asked:
			self.assertIn("stopped", migration.rollback())
			way_back.go_on()
		self.assertEqual(asked.call_count, 2)
		self.assertEqual(self.get_the_next_passes(queue), [])
		self.assertTrue(takeover.is_returning())

	def test_one_that_waits_for_a_payment_leaves_it_to_the_hour(self):
		self.take_over()
		queue = self.play_the_queue()
		with patch.object(way_back, "count_open_payments", return_value=1):
			self.assertIn("waits_for_payments", migration.rollback())
		self.assertEqual(self.get_the_next_passes(queue), [])

	def test_a_queue_that_takes_no_more_leaves_it_to_the_hour(self):
		self.take_over()
		self.add_what_a_big_shop_made(250)
		queue = self.play_the_queue(room=0, done_at_a_nap=0)
		enqueue = queue.enqueue

		def refuse(method, *args, **kwargs):
			if method == way_back.GO_ON:
				raise frappe.QueueOverloaded
			return enqueue(method, *args, **kwargs)

		with patch.object(frappe, "enqueue", refuse):
			self.assertIn("stopped", migration.rollback())
		self.assertTrue(takeover.is_returning())


class TestWhatIsDoneOnceALot(QueueCase):  # role-check: ok we run the way back, or a job
	def hang_things_on(self, doctype: str, name: str) -> list[tuple]:
		"""One row in each place Frappe looks at when it removes a document (delete_dynamic_links)."""
		rows = []
		for table, type_field, name_field in (*lots.LEAVE, *lots.ARE_EMPTIED):
			row = frappe.new_doc(table)
			row.update({"name": frappe.generate_hash(length=12), type_field: doctype, name_field: name})
			row.db_insert()
			rows.append((table, type_field, name_field, row.name))
		return rows

	def read(self, rows: list[tuple]) -> list:
		return [frappe.db.get_value(table, name, name_field) for table, _type, name_field, name in rows]

	def test_what_hung_on_a_document_leaves_with_it(self):
		self.take_over()
		made = self.add_what_a_big_shop_made(3)
		here = f"zz-stays-{frappe.generate_hash(length=6)}"
		of_one, of_another, of_a_page_that_stays = (
			self.hang_things_on(COLLECTION, name) for name in (made[0], made[2], here)
		)
		self.play_the_queue()

		migration.rollback()

		for rows in (of_one, of_another):
			self.assertEqual(self.read(rows), [None] * len(rows))
		self.assertEqual(self.read(of_a_page_that_stays), [here] * len(of_a_page_that_stays))
		for table, _type, _name, name in of_one[len(lots.LEAVE) :]:
			self.assertTrue(frappe.db.exists(table, name), "what was written or said stays")

	def test_a_table_held_by_others_costs_what_hung_there_only(self):
		self.take_over()
		made = self.add_what_a_big_shop_made(150)
		self.play_the_queue()
		errors = frappe.db.count("Error Log")
		with (
			patch.object(lots, "forget_links", side_effect=frappe.QueryTimeoutError),
			patch.object(frappe.db, "rollback"),
		):
			report = migration.rollback()

		self.assertNotIn("stopped", report)
		self.assertEqual(self.count_left(made), 0)
		self.assertGreater(frappe.db.count("Error Log"), errors)

	def test_whoever_removes_a_document_meanwhile_is_served_by_frappe(self):
		"""The process of a pass may serve somebody else: only the pass gathers."""
		queue = self.play_the_queue()
		lots.gather()
		name = f"zz-other-{frappe.generate_hash(length=6)}"
		frappe.get_doc({"doctype": COLLECTION, "name": name, "title": name, "route_slug": name}).db_insert()
		frappe.delete_doc(COLLECTION, name, ignore_permissions=True)
		queue.commit()
		self.assertIn(name, [job.name for job in queue.all if job.method == lots.LINKS_OF_ONE])

	def test_nothing_frappe_forgets_is_left(self):
		"""The lists are Frappe's: a version that looks elsewhere too is seen here."""
		leave, emptied = [], []

		def empty(query, *_args, **_kwargs):
			emptied.append(re.search(r"`tab(.+?)`\s+set\s+(\w+)=NULL, (\w+)=NULL", query).groups())

		with (
			patch.object(frappe.db, "delete", lambda table, filters: leave.append((table, *filters))),
			patch.object(frappe.db, "sql", empty),
		):
			delete_doc.delete_dynamic_links(COLLECTION, "zz")
		self.assertEqual(sorted(leave), sorted(lots.LEAVE))
		self.assertEqual(sorted(emptied), sorted(lots.ARE_EMPTIED))

	def test_the_old_addresses_leave_by_a_query(self):
		self.take_over()
		names = [f"zz-old-{number:04}" for number in range(1200)]
		for name in names:
			frappe.get_doc({"doctype": ADDRESS, "name": name, "source": name, "target": "/"}).db_insert()
		journal = migration.get_journal()
		journal["redirects"]["created"].setdefault(ADDRESS, []).extend(names)
		migration.save_journal(journal)
		queue, removed, delete = self.play_the_queue(done_at_a_nap=0), [], frappe.delete_doc

		def look(doctype, name, **kwargs):
			removed.append(doctype)
			return delete(doctype, name, **kwargs)

		with patch.object(frappe, "delete_doc", look):
			migration.rollback()

		self.assertNotIn(ADDRESS, removed)
		self.assertFalse(frappe.db.count(ADDRESS, {"name": ("in", names)}))
		self.assertFalse(
			frappe.db.count("Deleted Document", {"deleted_doctype": ADDRESS, "deleted_name": names[0]})
		)
		self.assertEqual([job for job in queue.all if getattr(job, "doctype", None) == ADDRESS], [])

	def test_a_site_whose_menu_shows_the_catalogue_is_drawn_again_once_a_lot(self):
		"""Frappe looks through its whole cache for that, some fifteen times: twice for each category, it was most of the
		time of a cleaning."""
		if not site_menus.has_site_menus():
			self.skipTest("the Builder of this bench has no menus of its own")
		frappe.get_doc(
			{"doctype": "Site Menu", "name": "zz-shows-the-shop", "title": "ZZ", "link_type": "category"}
		).db_insert()
		self.take_over()
		made = self.add_what_a_big_shop_made(250)
		queue, left = self.play_the_queue(), []
		commit = queue.commit

		def draw_again():
			left.append(self.count_left(made))

		def commit_and_tell():
			commit()
			waiting = frappe.db.after_commit._functions
			while draw_again in waiting:
				waiting.remove(draw_again)
				draw_again()

		frappe.db.commit.side_effect = commit_and_tell
		with patch.object(website_utils, "clear_website_cache", draw_again):
			migration.rollback()

		in_the_lots = [count for count in left if count < len(made)]
		self.assertEqual(in_the_lots[:3], [150, 50, 0], "once for each lot, and once it is saved")
		self.assertLess(len(left), 20, "with those of the other steps")


class TestTheTakeoverIsToldByLots(QueueCase):  # role-check: ok we run the takeover, or a job
	def test_its_pages_are_told_to_the_search_together(self):
		queue = self.play_the_queue()
		self.take_over()
		pages = {page.name for code in (self.template, self.plain) for page in self.get_pages(code)}
		self.assertGreater(len(pages), 1)
		told = queue.get_told(PAGE)
		self.assertNotIn("commera.search.sync.upsert_doc", {job.method for job in told}, "one job a page")
		by_default = {name for job in told if job.queue == "default" for name in job.names}
		self.assertLessEqual(pages, by_default, "before the takeover ends: it holds the other queue")

	def test_a_queue_that_others_keep_high_does_not_use_up_its_time(self):
		queue = self.play_the_queue()
		queue.stay_high(300)
		self.take_over()
		self.assertLessEqual(queue.clock, lots.PATIENCE)
		self.assertGreater(len(self.get_pages(self.template)), 0)

	def test_it_waits_for_each_lot_while_it_has_patience_left(self):
		"""One long job on the only worker does not cost the room of all the lots after it."""
		queue, highest = self.play_the_queue(done_at_a_nap=0), []
		queue.waiting = [SimpleNamespace(queue="default")] * 210

		def nap(seconds, played=queue.nap):
			played(seconds)
			if queue.clock == 100:
				queue.done_at_a_nap = 210

		def end_a_lot(played=lots.end_a_lot):
			queue.waiting += [SimpleNamespace(queue="default")] * 210
			played()
			highest.append(len(queue.waiting))

		with (
			patch.object(lots.time, "sleep", nap),
			patch.object(lots, "end_a_lot", end_a_lot),
			patch.object(lots, "AT_ONCE", 1),
		):
			self.take_over()
		self.assertGreater(len(highest), 1)
		self.assertLessEqual(max(highest), 200)


class TestAnAppIsToldOfEachProduct(QueueCase):  # role-check: ok we run the takeover and the way back
	"""An app or a webhook that listens gets one job a product put online or withdrawn."""

	def test_the_publication_goes_by_lots_both_ways(self):
		queue, landed = self.play_the_queue(), []

		def tell(products, _change):
			for product in products:
				queue.enqueue("tell an app", enqueue_after_commit=True, name=product)

		def commit():
			told = [job.names[0] for job in queue.uncommitted if job.method == "tell an app"]
			noted = migration.get_journal().get("publication", [])
			online = frappe.get_all(PAGE, {"item_style": ("in", products), "is_published": 1}, pluck="name")
			landed.append((told, set(online) <= set(noted)))
			queue.commit()

		products = [self.template, self.plain]
		frappe.db.commit.side_effect = commit
		with (
			patch("commera.catalog.publish.get_handlers", return_value=["an app"]),
			patch("commera.catalog.publish.add_changed_products", tell),
			patch.object(lots, "AT_ONCE", 1),
		):
			for move in (self.take_over, migration.rollback):
				with self.subTest(move=move.__name__):
					landed.clear()
					move()
					told = [names for names, _noted in landed if names]
					self.assertEqual(sorted(name for names in told for name in names), sorted(products))
					self.assertEqual([len(names) for names in told], [1, 1], "a product at a time here")
					self.assertTrue(all(noted for _names, noted in landed), "the way back knows each of them")


class TestABuyerMeanwhile(PaymentCase, QueueCase):  # role-check: ok the buyer orders, a job cleans
	def test_a_buyer_orders_at_the_fullest_moment_of_a_long_cleaning(self):
		request = self.create_pending_payment_request(self.quotation)
		made = self.add_what_a_big_shop_made(300)
		queue = self.play_the_queue()
		said, refused, of_the_order = [], [], []

		def commit():
			queue.commit()
			if self.count_left(made) or said or refused:
				return
			# Three lots are gone: the jobs of the third one wait, and the buyer comes back from the bank.
			frappe.db.commit.side_effect = queue.commit
			before = len(queue.all) + len(queue.uncommitted)
			try:
				said.append(self.come_back_from_the_bank(self.ENDINGS[0], request.name)["status"])
			except frappe.QueueOverloaded as error:
				refused.append(str(error))
			of_the_order.append(len(queue.all) + len(queue.uncommitted) - before)

		frappe.db.commit.side_effect = commit
		migration.rollback()

		self.assertEqual(refused, [])
		self.assertEqual(said, ["Paid"])
		self.assertGreater(of_the_order[0], 0, "an order queues jobs of its own")
		self.assertEqual(len(self.submitted_sales_orders()), 1)
		self.assertEqual(takeover.get_progress(), takeover.GIVEN_BACK)


class TestARemovalInABatch(PriceJobTestCase):  # role-check: ok we watch the jobs of the search
	def test_it_is_told_with_the_rest_and_leaves_the_search(self):
		kept = self.unpriced

		def write():
			with sync.batched_upserts():
				frappe.delete_doc(PRODUCT, self.other, ignore_permissions=True, force=True)
				sync.enqueue_upsert(PRODUCT, kept)

		jobs = self.commit_and_queue(write)

		self.assert_it_leaves_the_search(jobs, [self.other, kept])

	def test_an_app_that_is_refused_its_job_does_not_cost_the_search_its_own(self):
		"""What an app hears is queued once the lot is saved, and before the job of the search."""

		def refuse():
			raise frappe.QueueOverloaded

		def write():
			after_the_commit = frappe.db.after_commit
			with (
				patch.object(frappe.db, "commit", side_effect=after_the_commit.run),
				patch.object(lots, "count_waiting", return_value=0),
				lots.by_lots(),
			):
				frappe.delete_doc(PRODUCT, self.other, ignore_permissions=True, force=True)
				after_the_commit._functions.appendleft(refuse)
				lots.save()

		self.assert_it_leaves_the_search(self.commit_and_queue(write), [self.other])

	def assert_it_leaves_the_search(self, jobs, told):
		self.assertEqual([method for method, _kwargs in jobs], ["commera.search.sync.upsert_docs"])
		self.assertEqual(self.queued_products(jobs), sorted(told))
		self.assertIn(self.other, self.grid())
		self.run_jobs(jobs)
		self.assertEqual(self.price_rows(self.other), [])
		self.assertNotIn(self.other, self.grid())
