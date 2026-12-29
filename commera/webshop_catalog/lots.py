# //// Neoffice — added file (no upstream equivalent)
"""What a takeover writes and its way back removes, by lots: each is told to the search in one job, and leaves room in the queue
of the site. Frappe refuses the jobs of everybody, a buyer's order with them, once some five hundred wait. The job Frappe
asks for each document it removes is done once a lot (gather)."""

import functools
import math
import time
from contextlib import contextmanager
from datetime import UTC

import frappe
import redis
from frappe.utils import create_batch, cstr
from frappe.utils.background_jobs import get_queue
from rq import get_current_job
from rq.timeouts import JobTimeoutException

from commera import indexnow, old_addresses
from commera.catalog.bulk_products import keep
from commera.search import sync
from commera.unplaced_payments import RETRIED_ERRORS

# A review still queues a job of its own, which counts its page again. An old address has nothing to tell: a query removes it.
AT_ONCE, OF_REVIEWS, OF_ADDRESSES = 100, 50, 1000
# What Frappe looks for by the name of a document it removed (delete_dynamic_links): the rows that go, and those that stay
# without it.
LINKS_OF_ONE = "frappe.model.delete_doc.delete_dynamic_links"
LEAVE = (
	("Submission Queue", "ref_doctype", "ref_docname"),
	("ToDo", "reference_type", "reference_name"),
	("Email Unsubscribe", "reference_doctype", "reference_name"),
	("DocShare", "share_doctype", "share_name"),
	("Version", "ref_doctype", "docname"),
	("Comment", "reference_doctype", "reference_name"),
	("View Log", "reference_doctype", "reference_name"),
	("Document Follow", "ref_doctype", "ref_docname"),
	("Notification Log", "document_type", "document_name"),
	("Communication Link", "link_doctype", "link_name"),
)
ARE_EMPTIED = (
	("Communication", "reference_doctype", "reference_name"),
	("Activity Log", "reference_doctype", "reference_name"),
	("Activity Log", "timeline_doctype", "timeline_name"),
)
# The next lot goes once no more than ROOM wait in that queue, or than waited there before the first one, up to CROWDED.
QUEUE, ROOM, CROWDED = "default", 50, 200
# Seconds a pass waits for a lot. A job may last 300.
PATIENCE, NAP = 600, 1
# A site whose jobs stay above that, from half of the patience on: lots so many times smaller, as long as fewer than BUSY wait,
# which leaves a buyer's order far from what Frappe refuses.
SMALLER, BUSY = 5, 350
# Seconds before what the server refused for a while is played again: as long in all as a lot is waited for.
PAUSES = (1, 5, 15, 60, 120, 180, 180)
# The search is told later. Not of the errors of the base: they undo the lot, which has to be played again.
NOT_TOLD = (frappe.QueueOverloaded, redis.exceptions.ConnectionError, redis.exceptions.TimeoutError)
# The share of its time after which a job stops by itself: at the end of it Frappe cuts it, in the middle of a document too.
SHARE = 0.8
PASS = "commera_lots"


class StoppedShort(Exception):
	"""The pass ends between two lots, all it did is saved, and the journal holds what is left."""


@contextmanager
def by_lots():
	"""What is made or removed in here is saved lot by lot, and may stop between two (StoppedShort): the hourly job takes a
	cleaning up again, and the merchant a takeover, whose former shop goes on selling."""
	gather()
	room = min(max(ROOM, count_waiting()), CROWDED)
	frappe.flags[PASS] = frappe._dict(room=room, removed={}, is_crowded=False, saved=0)
	try:
		with sync.batched_upserts():
			yield
	finally:
		frappe.flags[PASS] = None
	keep()  # what a full queue refused to hear until now


def is_on() -> bool:
	return bool(frappe.flags.get(PASS))


def has_saved() -> bool:
	"""Whether this pass did something: one that did not gains nothing by coming again at once."""
	return bool(frappe.flags[PASS].saved)


def split(names: list, at_once: int):
	"""By lots of the size this site bears when each one starts."""
	while names:
		size = at_once // SMALLER if is_on() and frappe.flags[PASS].is_crowded else at_once
		yield names[:size]
		names = names[size:]


def gather() -> None:
	"""Once per process: during a pass, the job Frappe asks for each document it removes is noted for the end of the lot. It has
	no hook to say so. Everybody else is served as before."""
	if not getattr(frappe.enqueue, "waits_for_the_lot", False):
		frappe.enqueue = note_the_removed(frappe.enqueue)  # nosemgrep: frappe-monkey-patching-not-allowed


def note_the_removed(enqueue):
	@functools.wraps(enqueue)
	def enqueue_unless_noted(method, *args, **kwargs):
		if not is_on() or method != LINKS_OF_ONE:
			return enqueue(method, *args, **kwargs)
		frappe.flags[PASS].removed.setdefault(kwargs["doctype"], []).append(kwargs["name"])

	enqueue_unless_noted.waits_for_the_lot = True
	return enqueue_unless_noted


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
	if doctype == old_addresses.DOCTYPE and is_on():
		return remove_addresses(names)
	for lot in split(names, OF_REVIEWS if doctype == "Product Review" else AT_ONCE):
		for name in lot:
			frappe.delete_doc(doctype, name, force=force, ignore_permissions=True)
		end_a_lot()


def remove_addresses(names: list) -> None:
	for lot in split(names, OF_ADDRESSES):
		frappe.db.delete(old_addresses.DOCTYPE, {"name": ("in", lot)})
		frappe.flags[PASS].removed[old_addresses.DOCTYPE] = lot
		end_a_lot()


def end_a_lot() -> None:
	if is_on():
		save()
		make_room()


def save() -> None:
	"""The search hears of a lot with the commit that saves it: a stop right after leaves nothing there that is gone."""
	tell_the_search()
	keep()
	if is_on():
		forget_the_removed()
		frappe.flags[PASS].saved += 1


def forget_the_removed() -> None:
	"""Behind the commit of the lot, as Frappe's own job: a table held by others costs what hung there, not the lot."""
	removed = frappe.flags[PASS].removed
	while removed:
		doctype, names = removed.popitem()
		try:
			forget_links(doctype, names)
		except (frappe.QueryDeadlockError, frappe.QueryTimeoutError):
			frappe.db.rollback()
			frappe.log_error(f"What hung on {len(names)} removed documents ({doctype}) is still there")
		keep()


def forget_links(doctype: str, names: list) -> None:
	for table, type_field, name_field in LEAVE:
		frappe.db.delete(table, {type_field: doctype, name_field: ("in", names)})
	for table, type_field, name_field in ARE_EMPTIED:
		of_them = {type_field: doctype, name_field: ("in", names)}
		if frappe.db.exists(table, of_them):  # writing on none empties the cache of all of them still
			frappe.db.set_value(table, of_them, {type_field: None, name_field: None}, update_modified=False)


def tell_the_search() -> None:
	"""Not by `enqueue_upsert_many`: its queue is the one a takeover holds until it ends."""
	pending = frappe.flags.commera_pending_upserts if is_on() else {}
	for doctype, names in list(pending.items()):
		try:
			# Before the job, as for one document: the job must not run on the prices of before.
			sync.bump_if_priced(doctype)
			for chunk in create_batch(list(names), AT_ONCE):
				frappe.enqueue(
					"commera.search.sync.upsert_docs",
					queue=QUEUE,
					enqueue_after_commit=True,
					doctype=doctype,
					names=chunk,
				)
		except NOT_TOLD as error:
			# Filled by others, or away: the lot is saved all the same, and its names wait for the next one.
			if isinstance(error, frappe.QueueOverloaded):
				frappe.clear_last_message()
			return
		indexnow.note_records(doctype, names)
		del pending[doctype]


def make_room() -> None:
	"""Between two lots: wait until few jobs are left, with nothing open in the database."""
	this, waited = frappe.flags[PASS], 0
	while True:
		check_the_time()
		if (waiting := count_waiting()) <= this.room:
			this.is_crowded = False
			return
		if (this.is_crowded or waited >= PATIENCE / 2) and waiting < BUSY:
			this.is_crowded = True
			return
		if waited >= PATIENCE:
			break
		if not waited:
			# What ran after the last commit may have read something, which would stay open.
			frappe.db.commit()  # nosemgrep: frappe-manual-commit  # what is done so far stands
		time.sleep(NAP)
		waited += NAP
	said = f"{waiting} jobs still wait in the queue `{QUEUE}` after {PATIENCE // 60} minutes."
	frappe.log_error("The move of the shop waits for the background jobs of this site", said)
	raise StoppedShort(said)


def check_the_time(needed: float = 0) -> None:
	if get_seconds_left() <= needed:
		raise StoppedShort("The time of this job is nearly over.")


def passes(error: BaseException | None) -> bool:
	"""Whether the server refused for a while, and not what was asked. Read behind the error too: a deadlock undoes the
	savepoints, and the one who then goes back to his own only hears that it is gone."""
	if isinstance(error, StoppedShort | JobTimeoutException):
		return False
	while error:
		if isinstance(error, RETRIED_ERRORS) and not isinstance(error, JobTimeoutException):
			return True
		error = error.__cause__ or error.__context__
	return False


def hold_the_product(error: Exception) -> None:
	"""The importer notes a product it could not make, and goes on to the next one. During a takeover, a refusal that passes says
	nothing of the product, nor does the end of the job's time: the run hears of it (migration.play)."""
	if is_on() and (passes(error) or isinstance(error, JobTimeoutException)):
		raise error


def wait_to_play_again(error: Exception, times: int) -> None:
	"""`times` in a row that the server refused the same."""
	if times > len(PAUSES):
		frappe.log_error("The move of the shop was refused too many times", frappe.get_traceback())
		raise StoppedShort(f"Refused {times} times in a row: {error!r}")
	check_the_time(PAUSES[times - 1])
	time.sleep(PAUSES[times - 1])
	make_room()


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
