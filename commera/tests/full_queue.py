# //// Neoffice — added file (no upstream equivalent)
"""A site where too many background jobs wait. Frappe counts them itself and refuses the next one, as on a live site: only the
queue it counts is played here."""

from contextlib import contextmanager
from types import SimpleNamespace
from unittest.mock import patch

import frappe
from frappe.utils import background_jobs

# Refused from 500 and 50 a site on (Frappe 16), with the few sites of a test bench.
FULL, FULL_FOR_EVERYBODY = 2000, 100_000


class FullQueue:
	def __init__(self, waiting: int = FULL):
		self.waiting, self.jobs = waiting, []

	@property
	def count(self) -> int:
		return self.waiting + len(self.jobs)

	def enqueue_call(self, _execute, kwargs, **_options):
		self.jobs.append(SimpleNamespace(**kwargs))

	def commit(self) -> None:
		"""What waits for the commit leaves with it."""
		frappe.db.after_commit.run()

	def work(self) -> list[str]:
		"""The workers come to the jobs of this test, and to those they queue."""
		done = []
		self.commit()
		while self.jobs:
			job = self.jobs.pop(0)
			frappe.call(job.method, **job.kwargs)
			done.append(job.job_name)
			self.commit()
		return done


def fill_the_queue(case, waiting: int = FULL) -> FullQueue:
	"""Until the end of the test."""
	queue = FullQueue(waiting)
	case.addCleanup(setattr, frappe.local, "conf", frappe.local.conf)
	case.addCleanup(frappe.flags.pop, "commera_queue_limit", None)
	case.enterContext(patch.object(background_jobs, "get_queue", lambda *_args, **_kwargs: queue))
	# A new request: what the documents of the test were given is forgotten. Frappe 15 refuses on a site that asks for it only.
	frappe.flags.pop("commera_queue_limit", None)
	frappe.local.conf = frappe._dict(frappe.local.conf, max_queued_jobs=500)
	frappe.db.after_commit.reset()
	return queue


def play_whole_rollbacks(case) -> None:
	"""Until the end of the test. One takes its decor with it: only what waits for the commit is forgotten here."""
	undo = frappe.db.rollback

	def rollback(*, save_point=None, **_options):
		if save_point:
			return undo(save_point=save_point)
		frappe.db.before_commit.reset()
		frappe.db.after_commit.reset()

	case.enterContext(patch.object(frappe.db, "rollback", rollback))


@contextmanager
def as_on_a_site():
	"""Frappe writes the bells of a test at once: a site queues them."""
	before = frappe.in_test, frappe.flags.in_test
	frappe.in_test = frappe.flags.in_test = False
	try:
		yield
	finally:
		frappe.in_test, frappe.flags.in_test = before
