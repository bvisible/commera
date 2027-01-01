# //// Neoffice — added file (no upstream equivalent)
"""The new shop never opens with a product less than the former one sold: what the server refused for a while is played again, and
a product that cannot come over keeps the former shop serving, with its name and the reason on the merchant's home."""

from types import SimpleNamespace
from unittest.mock import MagicMock, patch

import frappe
import redis
from rq.timeouts import JobTimeoutException

from commera import old_addresses
from commera.discounts import records
from commera.importers import erpnext_items as erpnext_import
from commera.search import sync
from commera.tests.test_coupon_migration import make_coupon
from commera.tests.test_the_queue_during_a_way_back import PAGE, REFUSED_FROM, QueueCase
from commera.webshop_catalog import follow, left_behind, lots, migration, missing_products, takeover, way_back

CONFIGURATOR = "Style Attribute Configurator"
TOO_LONG = "Its name is too long."
MISSING = {"product": "ZZ", "title": "ZZ", "reason": "ZZ"}


class TakeoverCase(QueueCase):
	"""What a rollback undoes goes back to the last commit, as on a site: a test holds both in one transaction."""

	def setUp(self):
		super().setUp()
		self.addCleanup(frappe.cache.delete_value, takeover.FAILED)
		self.queue = self.play_the_queue()
		self.sell_at_the_former_shop()
		self.play_the_transaction()

	def sell_at_the_former_shop(self):
		self.publish(self.template, *self.variants)
		self.publish(self.plain, web_item_name="Oak Table", route="products/old-shop/oak-table")
		before = frappe.utils.add_to_date(takeover.get_first_day(), days=-1)
		frappe.db.set_value("Website Item", {"name": ("in", self.own_website_items)}, "creation", before)
		self.products = {self.template: set(self.variants), self.plain: {self.plain}}

	def play_the_transaction(self):
		undo = frappe.db.rollback

		def commit():
			frappe.db.after_commit.run()
			self.queue.commit()
			frappe.db.savepoint("zz_saved")

		def rollback(*, save_point=None):
			undo(save_point=save_point or "zz_saved")
			if not save_point:
				frappe.db.after_commit.reset()
				self.queue.uncommitted.clear()

		self.enterContext(patch.object(frappe.db, "rollback", side_effect=rollback))
		frappe.db.commit.side_effect = commit
		commit()

	def let_an_app_listen(self, hear):
		"""An app of the site is told of each product made, inside its transaction, as any app that hooks a document."""
		add = erpnext_import.add_product

		def add_and_tell(plan):
			made = add(plan)
			hear(plan["item_code"])
			return made

		self.enterContext(patch.object(erpnext_import, "add_product", add_and_tell))

	def queue_a_job(self, item_code):
		self.queue.enqueue("an app of the site", name=item_code)

	def fill_the_queue(self):
		self.queue.done_at_a_nap = 0
		self.queue.waiting = [SimpleNamespace(queue="default")] * REFUSED_FROM

	def free_the_queue(self):
		self.queue.done_at_a_nap, self.queue.waiting = 20, []

	def start(self):
		"""The job of Home's button."""
		takeover.start()
		try:
			takeover.take_over()
		except lots.StoppedShort:
			pass
		return self.read_home()

	def read_home(self) -> dict | None:
		with patch.object(takeover, "is_job_enqueued", return_value=False):
			return takeover.get_state()

	def assert_it_is_open_with_everything(self):
		self.assertEqual(takeover.get_progress(), takeover.DONE)
		self.assertIsNone(self.read_home())
		noted = migration.get_journal()["products"]["created"]
		for product, sizes in self.products.items():
			with self.subTest(product=product):
				made = frappe.get_all(CONFIGURATOR, {"item_template": product}, pluck="name")
				self.assertEqual(len(made), 1, "made once")
				self.assertIn(made[0], noted[CONFIGURATOR], "the way back knows it")
				pages = frappe.get_all(PAGE, {"item_style": product}, ["name", "route", "is_published"])
				self.assertLessEqual({page.name for page in pages}, set(noted[PAGE]))
				self.assertEqual({page.is_published for page in pages}, {1})
				self.assertEqual(len({page.route for page in pages}), len(pages))
				of_them = {"parent": ("in", [page.name for page in pages])}
				sold = frappe.get_all("Color Size Item", of_them, pluck="item_code")
				self.assertEqual(sorted(sold), sorted(sizes), "each size once")

	def assert_the_former_shop_serves(self):
		self.assertNotEqual(takeover.get_progress(), takeover.DONE)
		self.assertTrue(takeover.is_serving())


class TestAServerThatRefusesForAWhile(TakeoverCase):  # role-check: ok we run the takeover, a job
	def test_a_queue_that_fills_up_in_the_middle_costs_no_product(self):
		self.take_over_through_a_full_queue()

	def test_nor_does_it_between_two_batches(self):
		with patch.object(erpnext_import, "BATCH_SIZE", 1):
			self.take_over_through_a_full_queue()

	def take_over_through_a_full_queue(self):
		heard = []

		def hear(item_code):
			heard.append(item_code)
			if len(heard) == 2:
				self.fill_the_queue()
				self.queue.done_at_a_nap = 20
			self.queue_a_job(item_code)

		self.let_an_app_listen(hear)
		self.start()
		self.assertGreater(self.queue.clock, 0, "it waited for room")
		self.assert_it_is_open_with_everything()

	def test_a_queue_that_stays_full_leaves_the_former_shop_serving(self):
		heard = []

		def hear(item_code):
			heard.append(item_code)
			if len(heard) == 2:
				self.fill_the_queue()
			self.queue_a_job(item_code)

		self.let_an_app_listen(hear)
		with patch.object(erpnext_import, "BATCH_SIZE", 1):
			said = self.start()

			self.assert_the_former_shop_serves()
			self.assertEqual((said["status"], said["stopped"]), ("failed", {"busy": True}))
			self.assertLessEqual(self.queue.clock, 2 * lots.PATIENCE, "it does not wait for ever")
			made = frappe.get_all(CONFIGURATOR, {"item_template": ("in", list(self.products))}, pluck="name")
			self.assertEqual(len(made), 1, "what was saved before stays")
			self.assertLessEqual(set(made), set(migration.get_journal()["products"]["created"][CONFIGURATOR]))

			self.free_the_queue()
			self.start()
		self.assert_it_is_open_with_everything()

	def test_a_queue_full_from_the_first_minute_waits_then_says_so(self):
		self.let_an_app_listen(self.queue_a_job)
		self.fill_the_queue()

		said = self.start()

		self.assert_the_former_shop_serves()
		self.assertEqual(said["stopped"], {"busy": True})
		self.free_the_queue()
		self.start()
		self.assert_it_is_open_with_everything()

	def test_what_the_base_refused_is_played_again(self):
		"""A deadlock undoes the whole transaction, the savepoint of the importer with it."""
		back, refused = frappe.db.rollback, []

		def hear(item_code):
			if len(refused) < 2:
				refused.append(item_code)
				raise frappe.QueryDeadlockError

		def rollback(*, save_point=None):
			if save_point == "erpnext_import":
				back()
				raise frappe.db.OperationalError(1305, "SAVEPOINT erpnext_import does not exist")
			back(save_point=save_point)

		self.let_an_app_listen(hear)
		with patch.object(frappe.db, "rollback", side_effect=rollback):
			self.start()
		self.assertEqual(len(refused), 2)
		self.assert_it_is_open_with_everything()

	def test_a_refusal_in_another_step_is_played_again_too(self):
		run, refused = migration.RUNNERS["redirects"], []

		def redirect(*args):
			run(*args)
			if not refused:
				refused.append(1)
				raise redis.exceptions.ConnectionError

		with patch.dict(migration.RUNNERS, redirects=redirect):
			self.start()
		self.assertEqual(refused, [1])
		self.assert_it_is_open_with_everything()

	def test_a_refusal_in_the_first_step_does_not_open_an_empty_shop(self):
		run, refused, served = dict(migration.RUNNERS), [], []

		def settings(*args):
			report = run["settings"](*args)
			if not refused:
				refused.append(1)
				raise frappe.QueryDeadlockError
			return report

		def products(*args):
			served.append(takeover.read_awaited())
			return run["products"](*args)

		with patch.dict(migration.RUNNERS, settings=settings, products=products):
			self.start()
		self.assertEqual((refused, served), ([1], [True]))
		self.assert_it_is_open_with_everything()

	def test_a_job_cut_by_its_server_stops_there(self):
		"""Taken for a refusal of one product, the end of its time would leave the job without any."""

		def hear(_item_code):
			raise JobTimeoutException

		self.let_an_app_listen(hear)
		self.assertRaises(JobTimeoutException, takeover.take_over)
		self.assert_the_former_shop_serves()
		self.assertEqual(self.read_home()["status"], "failed")

	def test_a_product_followed_outside_a_takeover_is_not_played_again(self):
		def hear(_item_code):
			raise frappe.QueryDeadlockError

		self.let_an_app_listen(hear)
		frappe.db.set_global(takeover.PROGRESS, takeover.DONE)
		migration.save_journal({"settings": {}})
		migration.run_steps(("products",), [self.plain])
		self.assertEqual(self.queue.clock, 0)

	def test_the_journal_is_saved_though_the_search_cannot_be_told(self):
		with patch.object(lots, "count_waiting", return_value=0), lots.by_lots():
			sync.enqueue_upsert(PAGE, "zz-a-page")
			with patch.object(frappe, "enqueue", side_effect=redis.exceptions.ConnectionError):
				lots.save()
			self.assertIn("zz-a-page", frappe.flags.commera_pending_upserts[PAGE], "told with the next lot")


class TestTheFormerShopGoesOnAsItWas(TakeoverCase):  # role-check: ok we run the takeover, a job
	"""However a takeover stops, the former shop sells by its own addresses, products and codes until the next try."""

	def setUp(self):
		super().setUp()
		frappe.db.set_value("Website Item", {"item_code": self.template}, "published", 0)
		self.code = make_coupon("ZZSTAYS", {"company": None}, maximum_use=1).pricing_rule
		self.entry = "zz-entry-of-the-menu"
		if frappe.db.exists("DocType", "Site Menu"):
			table = frappe.db.get_value("Website Item", {"item_code": self.plain})
			entry = {"doctype": "Site Menu", "name": self.entry, "title": "ZZ Table", "enabled": 1}
			frappe.get_doc({**entry, "link_type": "product", "link_value": table}).db_insert()
		frappe.db.commit()
		self.before = self.read_what_it_sells_by()

	def read_what_it_sells_by(self):
		fields = [field for field in ("name", "published", *migration.WEBSHOP_FIELDS) if self.has(field)]
		sheets = frappe.get_all(
			"Website Item", {"name": ("in", self.own_website_items)}, fields, order_by="name"
		)
		return sheets, records.is_shop_rule(self.code), self.read_the_menu()

	def read_the_menu(self) -> str | None:
		if frappe.db.exists("DocType", "Site Menu"):
			return frappe.db.get_value("Site Menu", self.entry, "link_value")

	def has(self, field: str) -> bool:
		return field == "name" or frappe.get_meta("Website Item").has_field(field)

	def assert_it_goes_on_then_opens(self):
		self.assert_the_former_shop_serves()
		self.assertEqual(self.read_what_it_sells_by(), self.before)

		self.start()

		self.assert_it_is_open_with_everything()
		sheets, is_ours, entry = self.read_what_it_sells_by()
		self.assertTrue(is_ours)
		if entry:
			self.assertTrue(frappe.db.exists(CONFIGURATOR, {"name": entry, "item_template": self.plain}))
		self.assertEqual({sheet.published for sheet in sheets}, {1})
		self.assertNotEqual([sheet.route for sheet in sheets], [sheet.route for sheet in self.before[0]])

	def test_a_product_is_missing(self):
		made = []

		def hear(item_code):
			if item_code == self.plain and len(made) < 2:
				made.append(item_code)
				frappe.throw(TOO_LONG)

		self.let_an_app_listen(hear)
		self.start()
		self.assert_it_goes_on_then_opens()

	def test_the_server_refuses_too_long_or_a_step_fails(self):
		for error in (redis.exceptions.ConnectionError, ValueError):
			with self.subTest(error=error.__name__):
				run = migration.RUNNERS["codes"]

				def codes(*args, run=run, error=error):
					run(*args)
					raise error

				with patch.dict(migration.RUNNERS, codes=codes):
					try:
						self.start()
					except ValueError:
						pass
				self.assert_the_former_shop_serves()
				self.assertEqual(self.read_what_it_sells_by(), self.before)
		self.assert_it_goes_on_then_opens()

	def test_nothing_of_it_can_come_over(self):
		"""Each product is left out for a known reason: none is missing, and an empty shop does not open."""
		frappe.db.set_value(PAGE, {"is_published": 1}, "is_published", 0)  # those the site already had
		frappe.db.set_value("Item", {"is_sales_item": 1}, "is_sales_item", 0)
		self.start()
		self.assert_the_former_shop_serves()
		self.assertEqual(self.read_what_it_sells_by(), self.before)

	def test_its_merchant_saves_a_product_while_he_waits(self):
		"""Home asks him to correct one. A size he took off stays off, and one he puts back is sold again there, without a price
		here too."""
		size = {"item_code": self.variants[0]}
		for step in ("publication", "reviews"):
			with patch.dict(migration.RUNNERS, {step: MagicMock(side_effect=ValueError)}):
				self.assertRaises(ValueError, self.start)
			frappe.db.set_value("Website Item", size, "published", 0)
			before = self.read_what_it_sells_by()
			for product in self.products:
				follow.follow_website_item(product)
			with self.subTest(stopped_at=step):
				self.assertEqual(self.read_what_it_sells_by(), before)
			frappe.db.delete("Item Price", {"item_code": ("in", self.variants)})
			sheet = frappe.get_doc("Website Item", size)
			sheet.published = 1
			sheet.save()
			with self.subTest(stopped_at=step, saved="put back"):
				self.assertEqual(self.read_what_it_sells_by(), self.before)
			for item_code in self.variants:
				self.make_price(item_code, 10)
		self.assert_it_goes_on_then_opens()

	def test_a_product_saved_during_the_takeover_comes_at_its_end(self):
		run = migration.RUNNERS["reviews"]
		added = self.make_priced_plain_item()
		seen = []

		def reviews(*args):
			self.publish(added, web_item_name="Added Meanwhile", route="products/added-meanwhile")
			journal = migration.get_journal()
			seen.append(follow.follow_website_item(added))
			self.assertEqual(migration.get_journal(), journal, "the journal is the takeover's")
			return run(*args)

		with patch.dict(migration.RUNNERS, reviews=reviews):
			self.start()

		self.assertEqual(seen, [{}])
		self.assertEqual(takeover.get_progress(), takeover.DONE)
		self.assertTrue(frappe.db.exists(PAGE, {"item_style": added, "is_published": 1}))
		self.assertIn("products/added-meanwhile", self.read_addresses())
		self.assertFalse(frappe.cache.hkeys(follow.LEFT_TO_THE_TAKEOVER))

	def read_addresses(self) -> set[str]:
		routes = {f"products/{route}" for route in frappe.get_all(PAGE, {"is_published": 1}, pluck="route")}
		return routes.union(frappe.get_all(old_addresses.DOCTYPE, pluck="source"))

	def test_one_that_fails_at_its_end_is_taken_up_by_the_hourly_job(self):
		self.start()
		frappe.cache.hset(follow.LEFT_TO_THE_TAKEOVER, self.plain, 1)
		frappe.clear_cache()  # a role changed, a customer renamed
		with patch.object(follow, "sync_product", side_effect=frappe.QueueOverloaded):
			way_back.go_on()
		with patch.object(follow, "sync_product", return_value={}) as followed:
			way_back.go_on()
			way_back.go_on()
		followed.assert_called_once_with(self.plain)

	def test_a_product_followed_as_a_takeover_starts_does_not_write_the_old_journal_back(self):
		"""It read the journal before; the takeover had saved its codes when it saved its own."""
		run = migration.RUNNERS["products"]
		journal = {"settings": {}, "codes": {"adopted": {}}}

		def products(*args):
			report = run(*args)
			frappe.db.set_global(takeover.PROGRESS, takeover.RUNNING)
			migration.save_journal(journal)
			frappe.db.commit()
			return report

		with patch.dict(migration.RUNNERS, products=products):
			self.assertEqual(follow.sync_product(self.plain), {})
		self.assertEqual(migration.get_journal(), journal)

	def test_a_product_taken_off_meanwhile_does_not_either(self):
		self.start()
		frappe.db.set_global(takeover.PROGRESS, takeover.STOPPED)
		journal = migration.get_journal()
		self.assertEqual(follow.withdraw(self.plain), 0)
		self.assertEqual(migration.apply_page_data([self.plain]), {})
		self.assertEqual(migration.get_journal(), journal)

	def test_some_steps_alone_do_not_open_what_stopped(self):
		self.stop_at_a_missing_product()
		for state, step in ((takeover.STOPPED, "publication"), (takeover.RUNNING, "codes")):
			frappe.db.set_global(takeover.PROGRESS, state)
			with self.subTest(state=state, step=step):
				self.assertRaisesRegex(ValueError, "whole", migration.run, [step])
				self.assertEqual(self.read_what_it_sells_by(), self.before)
				self.assertEqual(takeover.get_progress(), state)

	def stop_at_a_missing_product(self):
		with patch.object(migration, "find_what_is_missing", return_value=[MISSING]):
			self.start()

	def test_what_was_left_behind_is_kept_whatever_fails_once_open(self):
		"""What the merchant has to settle by hand is written once, at the opening."""
		for name in ("shop_listing.backfill", "clear_sitemaps"):
			with (
				self.subTest(fails=name),
				patch.object(left_behind, "get_notes", return_value={"zz": [name]}),
				patch(f"commera.webshop_catalog.migration.{name}", side_effect=ValueError),
			):
				self.assertRaises(ValueError, self.start)
				self.assertEqual(takeover.get_progress(), takeover.DONE)
				self.assertEqual(left_behind.read_kept().get("zz"), [name])
				frappe.db.set_global(takeover.PROGRESS, takeover.STOPPED)

	def test_the_job_was_killed(self):
		"""No code of ours runs then: the hourly job finds a takeover that nobody plays."""
		self.stop_without_giving_back()

		way_back.go_on()
		self.assert_the_former_shop_serves()
		self.assertEqual(self.read_what_it_sells_by(), self.before)
		with patch.object(takeover, "change_shop") as changed:
			way_back.go_on()
		changed.assert_not_called()
		self.assert_it_goes_on_then_opens()

	def stop_without_giving_back(self):
		def codes(*args, run=migration.RUNNERS["codes"]):
			run(*args)
			raise ValueError

		with (
			patch.dict(migration.RUNNERS, codes=codes),
			patch.object(way_back, "leave_it_selling"),
			self.assertRaises(ValueError),
		):
			self.start()
		self.assertNotEqual(self.read_what_it_sells_by(), self.before)

	def test_what_its_merchant_took_off_between_two_tries_stays_off(self):
		with patch.dict(migration.RUNNERS, reviews=MagicMock(side_effect=ValueError)):
			self.assertRaises(ValueError, self.start)
		sizes = {"item_code": ("in", self.variants)}
		frappe.db.set_value("Website Item", sizes, "published", 0)
		frappe.db.set_value(PAGE, {"item_style": self.template}, "is_published", 0)

		self.start()

		self.assertEqual(takeover.get_progress(), takeover.DONE)
		online = frappe.get_all(
			"Website Item", {"name": ("in", self.own_website_items), "published": 1}, pluck="item_code"
		)
		self.assertEqual(online, [self.plain])

	def test_a_shop_open_already_gives_nothing_back(self):
		self.start()
		self.assertEqual(takeover.get_progress(), takeover.DONE)
		with patch.dict(migration.RUNNERS, reviews=lambda *_args: frappe.throw("no")):
			self.assertRaises(frappe.ValidationError, takeover.take_over)
		sheets, is_ours, _entry = self.read_what_it_sells_by()
		self.assertTrue(is_ours)
		self.assertEqual({sheet.published for sheet in sheets}, {1})


class TestAProductThatCannotComeOver(TakeoverCase):  # role-check: ok we run the takeover, a job
	def refuse(self, *item_codes):
		def hear(item_code):
			if item_code in item_codes:
				frappe.throw(TOO_LONG)

		self.let_an_app_listen(hear)

	def read_missing(self) -> list[tuple]:
		said = self.read_home()
		self.assertEqual(said["status"], "failed")
		return [(row["title"], row["reason"]) for row in said["stopped"]["products"]]

	def title(self, item_code) -> str:
		return frappe.db.get_value("Item", item_code, "item_name")

	def test_the_shop_stays_closed_and_its_merchant_reads_which_and_why(self):
		errors = frappe.db.count("Error Log")
		self.refuse(self.plain)

		self.start()

		self.assert_the_former_shop_serves()
		self.assertEqual(self.read_missing(), [(self.title(self.plain), TOO_LONG)])
		self.assertEqual(self.read_home()["stopped"]["count"], 1)
		self.assertGreater(frappe.db.count("Error Log"), errors)

	def test_it_is_still_said_once_the_cache_was_emptied(self):
		self.refuse(self.plain)
		self.start()
		frappe.cache.delete_value(takeover.FAILED)
		self.assertEqual(self.read_missing(), [(self.title(self.plain), TOO_LONG)])

	def test_once_corrected_it_opens_and_makes_nothing_twice(self):
		refused = [self.plain]

		def hear(item_code):
			if item_code in refused:
				frappe.throw(TOO_LONG)

		self.let_an_app_listen(hear)
		self.start()
		self.assertEqual(len(self.read_missing()), 1)

		refused.clear()
		self.start()

		self.assert_it_is_open_with_everything()
		self.assertEqual(missing_products.read(), {})

	def test_taken_offline_in_the_former_shop_it_holds_nothing_back(self):
		self.refuse(self.plain)
		self.start()
		frappe.db.set_value("Website Item", {"item_code": self.plain}, "published", 0)

		self.start()

		del self.products[self.plain]
		self.assert_it_is_open_with_everything()

	def test_what_was_refused_once_is_asked_again_at_the_end(self):
		refused = []

		def hear(item_code):
			if not refused:
				refused.append(item_code)
				frappe.throw(TOO_LONG)

		self.let_an_app_listen(hear)
		self.start()
		self.assertEqual(len(refused), 1)
		self.assert_it_is_open_with_everything()

	def test_a_variant_that_is_on_no_page_counts(self):
		"""The importer drops a variant without a value for its option, and says nothing."""
		left = self.variants[1]
		frappe.db.delete("Item Variant Attribute", {"parent": left})
		self.start()
		self.assert_the_former_shop_serves()
		((title, reason),) = self.read_missing()
		self.assertEqual(title, self.title(self.template))
		self.assertIn(left, reason)

	def test_one_left_without_any_page_comes_over_once_corrected(self):
		"""The one variant on sale has no value for its option: the importer made the page of the others, which goes."""
		left, *others = self.variants
		frappe.db.set_value("Website Item", {"item_code": ("in", others)}, "published", 0)
		values = dict(
			frappe.get_all(
				"Item Variant Attribute", {"parent": left}, ["name", "attribute_value"], as_list=True
			)
		)
		frappe.db.set_value("Item Variant Attribute", {"name": ("in", list(values))}, "attribute_value", None)
		self.start()
		self.assertEqual([title for title, _reason in self.read_missing()], [self.title(self.template)])

		for name, value in values.items():
			frappe.db.set_value("Item Variant Attribute", name, "attribute_value", value)
		self.start()
		self.products[self.template] = {left}
		self.assert_it_is_open_with_everything()

	def test_the_base_is_asked_not_the_steps(self):
		"""Each step says it went well."""
		run = migration.RUNNERS

		def take_a_page_off(journal, included, left_out):
			report = run_publication(journal, included, left_out)
			frappe.db.set_value(PAGE, {"item_style": self.plain}, "is_published", 0)
			return report

		def lose_an_address(journal, included, left_out):
			report = run_redirects(journal, included, left_out)
			frappe.db.delete(old_addresses.DOCTYPE, {"source": "products/old-shop/oak-table"})
			return report

		run_publication, run_redirects = run["publication"], run["redirects"]
		for step, runner in (("publication", take_a_page_off), ("redirects", lose_an_address)):
			with self.subTest(step=step):
				with patch.dict(migration.RUNNERS, {step: runner}):
					self.start()
				self.assert_the_former_shop_serves()
				self.assertEqual([title for title, _reason in self.read_missing()], [self.title(self.plain)])

	def test_one_left_out_for_a_known_reason_holds_nothing_back(self):
		frappe.db.set_value("Item", self.plain, "is_sales_item", 0)
		self.start()
		del self.products[self.plain]
		self.assert_it_is_open_with_everything()

	def test_five_names_and_the_count_of_all(self):
		missing = [{"product": str(n), "title": f"Table {n}", "reason": TOO_LONG} for n in range(7)]
		missing_products.note(missing)
		said = missing_products.read()
		self.assertEqual(said["count"], 7)
		self.assertEqual([row["title"] for row in said["products"]], [f"Table {n}" for n in range(5)])

	def test_a_shop_given_back_forgets_it(self):
		self.refuse(self.plain)
		self.start()
		migration.rollback()
		self.assertEqual(missing_products.read(), {})
		self.assertEqual(self.read_home()["status"], "waiting")

	def test_the_merchant_reads_it_in_his_language(self):
		heard = []
		with patch.object(migration, "run", side_effect=lambda: heard.append(frappe.local.lang) or {}):
			frappe.local.lang = "de"
			with patch.object(frappe, "enqueue") as enqueue:
				takeover.start()
			frappe.local.lang = "en"
			takeover.take_over(enqueue.call_args.kwargs["language"])
		self.assertEqual(heard, ["de"])
