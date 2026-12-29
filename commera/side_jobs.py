# //// Neoffice — added file (no upstream equivalent)
"""A background job never undoes money. Once too many jobs wait, Frappe refuses the next one to whoever asks for it: the order of
a buyer who had just paid was undone with it. Money has places of its own above that limit, and a word to the shop needs none."""

from collections.abc import Callable

import frappe
import redis
from frappe.utils import background_jobs, cint

# Above the limit everybody has. An order queues some twenty jobs; a mass of invoices still meets a limit.
RESERVE = 5000


def keep_a_place(doc=None, method=None) -> None:
	"""Before an order, a payment, an invoice or a refund is written: what this request or this job queues from here on takes
	the places kept for them, whoever queues it (this app, the ERP, another app), and leaves with the others."""
	limit = get_limit()
	if limit and not frappe.flags.commera_queue_limit:
		frappe.flags.commera_queue_limit = limit
		# A copy: Frappe shares its own between the requests of a worker.
		frappe.local.conf = frappe._dict(frappe.local.conf, max_queued_jobs=limit + RESERVE)


def get_limit() -> int:
	"""The one everybody has. Frappe 15 names a number too, and applies none unless the site asks for it."""
	asked = frappe.flags.commera_queue_limit or cint(frappe.conf.max_queued_jobs)
	return asked or (background_jobs.MAX_QUEUED_JOBS if int(frappe.__version__.split(".")[0]) >= 16 else 0)


def is_full(queue: str) -> bool:
	"""For everybody, or so long on a site without a limit that its jobs wait for hours. One that does not answer takes no
	job either."""
	try:
		waiting = background_jobs.get_queue(queue).count
	except redis.exceptions.RedisError:
		return True
	return waiting >= (get_limit() or background_jobs.MAX_QUEUED_JOBS)


def leave_or_do(queue: str, leave: Callable, do: Callable, at_once: bool = False) -> None:
	"""`leave` queues a job. Where the queue is full, `do` does its work after the commit, and `at_once` right now."""
	if at_once:
		do_and_save(do)
	elif is_full(queue):
		frappe.db.after_commit.add(lambda: do_and_save(do))
	else:
		leave()


def do_and_save(do: Callable) -> None:
	# Not at the top: that file loads shop_notices, which loads this one.
	from commera.unplaced_payments import forget_queued_since, queued_for_commit

	# What waits for the same commit, the e-mail beside the bell and the jobs of the ERP, is set aside: `do` may save, which
	# would play it, or fail, which would forget it.
	others, state = queued_for_commit()
	forget_queued_since(([[], []], state))
	try:
		do()
		# nosemgrep: frappe-manual-commit  # the request's own commit is behind
		frappe.db.commit()
	except Exception:
		frappe.db.rollback()
		forget_queued_since(([[], []], state))
		frappe.log_error(title="What was left for after the commit was not done")
		# nosemgrep: frappe-manual-commit  # the same
		frappe.db.commit()
	finally:
		frappe.db.before_commit._functions.extend(others[0])
		frappe.db.after_commit._functions.extend(others[1])
