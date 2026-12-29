# //// Neoffice — added file (no upstream equivalent)
"""What a takeover writes and its way back removes, by lots: each is told to the search in one job, and leaves room in the queue
of the site. Frappe refuses the jobs of everybody, a buyer's order with them, once some five hundred wait."""

import math
import time
from contextlib import contextmanager
from datetime import UTC

import frappe
from frappe.utils import create_batch, cstr
from frappe.utils.background_jobs import get_queue
from rq import get_current_job

from commera import indexnow
from commera.catalog.bulk_products import keep
from commera.search import sync

# Each removal queues a job of Frappe's own (delete_dynamic_links), and each review one more, which counts its page again.
AT_ONCE, JOBS_OF_A_REMOVAL = 100, {"Product Review": 2}
# The next lot goes once no more than ROOM wait in that queue, or than waited there before the first one, up to CROWDED.
QUEUE, ROOM, CROWDED = "default", 50, 200
# Seconds a cleaning waits for a lot, and a takeover, which nobody takes up again, for all of its own. A job may last 300.
PATIENCE, NAP = 600, 1
# The share of its time after which a job stops by itself: at the end of it Frappe cuts it, in the middle of a document too.
SHARE = 0.8
PASS = "commera_lots"


class StoppedShort(Exception):
	"""The pass ends between two lots, all it did is saved, and the journal holds what is left."""


@contextmanager
def by_lots(may_stop: bool):
	"""What is made or removed in here is saved lot by lot. A cleaning `may_stop` between two, since the hourly job takes it up
	again; a takeover goes to its end."""
	room = min(max(ROOM, count_waiting()), CROWDED)
	frappe.flags[PASS] = frappe._dict(may_stop=may_stop, room=room, patience=PATIENCE)
	try:
		with sync.batched_upserts():
			yield
	finally:
		frappe.flags[PASS] = None
	keep()  # what a full queue refused to hear until now


def is_on() -> bool:
	return bool(frappe.flags.get(PASS))


def split_by_product(pages: list) -> list[list]:
	"""The pages of a product stay in one lot: what is told of the product is told once."""
	split, last = [], None
	for page in sorted(pages, key=lambda page: cstr(page.item_style)):
		if not split or (len(split[-1]) >= AT_ONCE and page.item_style != last):
			split.append([])
		split[-1].append(page)
		last = page.item_style
	return split


def remove(doctype: str, names: list, force: bool = True) -> None:
	for lot in create_batch(names, max(AT_ONCE // JOBS_OF_A_REMOVAL.get(doctype, 1), 1)):
		for name in lot:
			frappe.delete_doc(doctype, name, force=force, ignore_permissions=True)
		end_a_lot()


def end_a_lot() -> None:
	if is_on():
		save()
		make_room()


def save() -> None:
	"""The search hears of a lot with the commit that saves it: a stop right after leaves nothing there that is gone."""
	tell_the_search()
	keep()


def tell_the_search() -> None:
	"""Not by `enqueue_upsert_many`: its queue is the one a takeover holds until it ends."""
	pending = frappe.flags.commera_pending_upserts if is_on() else {}
	for doctype, names in list(pending.items()):
		# Before the job, as for one document: the job must not run on the prices of before.
		sync.bump_if_priced(doctype)
		try:
			for chunk in create_batch(list(names), AT_ONCE):
				frappe.enqueue(
					"commera.search.sync.upsert_docs",
					queue=QUEUE,
					enqueue_after_commit=True,
					doctype=doctype,
					names=chunk,
				)
		except frappe.QueueOverloaded:
			# Filled by others: the lot is saved all the same, and its names wait for the next one.
			frappe.clear_last_message()
			return
		indexnow.note_records(doctype, names)
		del pending[doctype]


def make_room() -> None:
	"""Between two lots: wait until few jobs are left, with nothing open in the database."""
	under_way = frappe.flags[PASS]
	if under_way.may_stop:
		under_way.patience = PATIENCE
	if under_way.patience <= 0:
		return
	is_open = True
	while under_way.patience > 0:
		if get_seconds_left() <= 0:
			return give_up("The time of this job is nearly over.")
		if (waiting := count_waiting()) <= under_way.room:
			return
		if is_open:
			# What ran after the last commit may have read something, which would stay open.
			frappe.db.commit()  # nosemgrep: frappe-manual-commit  # what is done so far stands
			is_open = False
		time.sleep(NAP)
		under_way.patience -= NAP
	said = f"{waiting} jobs still wait in the queue `{QUEUE}` after {PATIENCE // 60} minutes."
	frappe.log_error("The move of the shop waits for the background jobs of this site", said)
	give_up(said)


def give_up(why: str) -> None:
	if frappe.flags[PASS].may_stop:
		raise StoppedShort(why)


def count_waiting() -> int:
	return get_queue(QUEUE).count


def get_seconds_left() -> float:
	"""What is left to the job at work before it should stop by itself. No limit outside a job, as from a console."""
	job = get_current_job()
	if not job or not job.started_at or not job.timeout or job.timeout < 0:
		return math.inf
	# Without its zone in the rq of Frappe 15.
	started = job.started_at if job.started_at.tzinfo else job.started_at.replace(tzinfo=UTC)
	return started.timestamp() + SHARE * job.timeout - time.time()
