# //// Neoffice — added file (no upstream equivalent)
"""The site goes back to its former shop, which serves from one short transaction on. What the takeover made is cleaned behind
it, by lots each saved: a stop is taken up again by the hourly job, and what takes the money leaves last."""

from contextlib import contextmanager

import frappe
from frappe import _
from frappe.utils import add_to_date, now_datetime
from frappe.utils.file_lock import LockTimeoutError
from frappe.utils.synchronization import filelock

from commera import listed_addresses, unplaced_payments
from commera.webshop_catalog import former_notices, left_behind, lots, payment_methods, takeover

LOCK, GO_ON = "commera_takeover", "commera.webshop_catalog.way_back.go_on"
# Seconds a way back waits for the takeover or the way back at work, and a takeover for the one at work.
PATIENCE, TAKEOVER_PATIENCE = 10, 3600
# Undone at the switch, whole, and what of these steps the former shop needs to serve.
CODES = "codes"
# Cleaned while the former shop serves; then, once no money can come here any more, what takes the money.
CLEANED = ("reviews", "orders", "redirects", "publication", "pages", "categories", "products")
LAST = ("payments", "shipping", "settings")
REQUEST = "Gateway Payment Request"
# Minutes a buyer has at the provider's before an unpaid payment is closed there.
WAIT = 60
# A payment said open, or that its provider still weighs, is asked about for a week (jobs.sync_late_gateway_payments).
DAYS_ASKED = 7
# Refused or closed, one may still be paid by a second card for a day.
HOURS_AFTER_CLOSING = 24
# The former shop's own payment, confirmed by the browser that paid. Its return pages order the cart too.
PAID_THERE = "webshop.controllers.payment_handler.handle_payment_success"


class AlreadyMoving(frappe.ValidationError):
	pass


@contextmanager
def one_at_a_time(patience: int | None = None):
	"""A takeover and a way back undo each other's work: whichever comes second waits, then is refused."""
	try:
		with filelock(LOCK, timeout=PATIENCE if patience is None else patience):
			yield
	except LockTimeoutError:
		frappe.throw(_("The shop is already being moved. Start again once that has ended."), AlreadyMoving)


def go_back() -> dict:
	with one_at_a_time():
		report = {} if takeover.is_returning() else switch()
		report.update(clean())
	if report.get("goes_on"):
		ask_for_the_next(0)
	return report


def go_on(turn: int = 0) -> None:
	"""Hourly: the end a payment held back, or a cleaning the server stopped. The one at work is left alone. A pass that had to
	stop asks for the next one, which comes behind what waits for the same worker: not one that could do nothing, on a site
	whose jobs no longer move. A takeover that nobody plays was killed: no code of ours could give back what it changed. Nothing
	of all that: the products a takeover left to its end are followed, if one could not be then."""
	from commera.webshop_catalog import follow

	state = takeover.get_progress()
	if state not in (takeover.RETURNING, takeover.RUNNING):
		follow.follow_what_was_left()
		return
	try:
		with one_at_a_time(0):
			if state == takeover.RUNNING:
				leave_it_selling()
				frappe.db.commit()  # nosemgrep: frappe-manual-commit  # what the former shop reads is its own again
				return
			report = clean()
	except AlreadyMoving:
		frappe.clear_last_message()
		return
	if report.get("goes_on"):
		ask_for_the_next(1 - turn)


def ask_for_the_next(turn: int) -> None:
	"""Two names, one after the other: the job at work holds its own until it ends."""
	name = f"commera_way_back_{turn}"
	try:
		frappe.enqueue(GO_ON, queue="long", job_id=name, deduplicate=True, turn=turn)
	except frappe.QueueOverloaded:
		frappe.clear_last_message()  # the hourly job comes all the same


def make_way_for_a_takeover() -> None:
	"""The shop is taken over again before the end: its pages are cleaned first, for the run to make them anew. What takes
	the money stays if a payment is open: the run finds it as it is."""
	from commera.webshop_catalog import migration

	report = clean() if takeover.is_returning() else {}
	if "stopped" in report:
		raise lots.StoppedShort(report["stopped"])
	if "waits_for_payments" in report:
		# The journal still holds the settings: mark_start would take the shop for one already open.
		frappe.db.set_global(takeover.PROGRESS, takeover.RUNNING)
		frappe.db.commit()  # nosemgrep: frappe-manual-commit  # the steps of the run commit one by one


def switch() -> dict:
	"""The former shop serves from this commit on. All or nothing: a stop before it leaves this shop as it was."""
	from commera.webshop_catalog import migration

	frappe.db.commit()  # nosemgrep: frappe-manual-commit  # to read what is saved now
	# First, and under its lock: a product being followed saves the journal before this, or drops its own copy (run_steps).
	takeover.get_progress(for_update=True)
	journal = migration.get_journal(for_update=True)
	check_the_former_shop(journal)
	frappe.db.set_global(takeover.PROGRESS, takeover.RETURNING)
	report = {CODES: give_back_what_it_reads(journal)}
	former_notices.start_again(journal)
	payment_methods.send_to_wallees_page(journal)
	migration.save_journal(journal)
	left_behind.forget()
	takeover.change_shop()
	frappe.db.commit()  # nosemgrep: frappe-manual-commit  # the former shop serves
	migration.clear_sitemaps()
	return report


def give_back_what_it_reads(journal: dict) -> dict:
	"""What the steps changed of the former shop's own: its codes, the products put online, its addresses and its menus."""
	from commera.webshop_catalog import migration

	codes = migration.UNDO[CODES](journal)
	journal.pop(CODES, None)
	migration.untick_sheets(journal)
	migration.give_back_values(journal, migration.SHARED_WITH_THE_FORMER_SHOP)
	return codes


def leave_it_selling() -> None:
	"""A takeover that stopped may wait for days: until the next try, whose steps change it again, the former shop sells by what
	it had. A code of this shop would refuse there an order already paid. The caller saves it."""
	from commera.webshop_catalog import migration

	if takeover.get_progress(for_update=True) != takeover.RUNNING:
		return
	journal = migration.get_journal(for_update=True)
	sheets = {
		name
		for key in (migration.SHEETS_PUT_ONLINE, migration.SHEETS_GIVEN_BACK)
		for name in journal.get(key, [])
	}
	give_back_what_it_reads(journal)
	journal[migration.SHEETS_GIVEN_BACK] = sorted(sheets)
	migration.save_journal(journal)
	frappe.db.set_global(takeover.PROGRESS, takeover.STOPPED)
	takeover.change_shop()
	frappe.db.after_commit.add(migration.clear_sitemaps)


def check_the_former_shop(journal: dict) -> None:
	from commera.webshop_catalog import migration

	if not listed_addresses.is_webshop_installed():
		frappe.throw(_("The former shop is no longer installed here: it cannot serve this site again."))
	ours = journal.get(migration.SHEETS_PUT_ONLINE, [])
	filters = {"published": 1, **({"name": ("not in", ours)} if ours else {})}
	if not frappe.db.exists("Website Item", filters):
		frappe.throw(_("The former shop has no product online: its visitors would find it empty."))


def clean() -> dict:
	"""Each step leaves the journal once it is done, and the last ones once no money can come here any more. A pass that had to
	stop (lots.py) says why: the next hour takes up what the journal still holds."""
	from commera.webshop_catalog import migration

	report = {}
	with lots.by_lots():
		try:
			for step in CLEANED:
				lots.make_room()
				undo(step, report)
			# Not after the payments are counted: none may be left open during a wait.
			lots.make_room()
			close_unpaid_payments()
			unplaced_payments.look_after_all()
			if held := count_open_payments():
				return {**report, "waits_for_payments": held}
			for step in LAST:
				undo(step, report)
		except lots.StoppedShort as stop:
			return {**report, "stopped": str(stop), "goes_on": lots.has_saved()}
		except frappe.QueueOverloaded as refusal:
			# Others filled the queue during a lot, which is undone: all before it is saved.
			frappe.db.rollback()
			frappe.clear_last_message()
			return {**report, "stopped": str(refusal), "goes_on": lots.has_saved()}
	if left := unplaced_payments.name_all_left():
		report["payments_without_an_order"] = left
	migration.save_journal({})
	takeover.mark_given_back()
	takeover.change_shop()
	frappe.db.commit()  # nosemgrep: frappe-manual-commit  # the way back has ended
	return report


def undo(step: str, report: dict) -> None:
	from commera.webshop_catalog import migration

	journal = migration.get_journal()
	if step in journal:
		report[step] = migration.UNDO[step](journal)
		journal.pop(step, None)
		migration.save_journal(journal)
		lots.save()  # a step is a checkpoint


def free_the_cart(quotation, method=None) -> None:
	"""Quotation, before a save or a removal. The former shop finds there the cart its customer was paying for here: as in this
	shop, the payment is closed at its provider before the cart changes, and a cart already paid does not change."""
	from commera.checkout.session import validate_cart_is_not_in_checkout

	# A payment found paid meanwhile places its order, which saves this cart.
	if quotation.is_new() or frappe.flags.commera_frees_a_cart or not is_changed_there(quotation):
		return
	frappe.flags.commera_frees_a_cart = True
	try:
		validate_cart_is_not_in_checkout(quotation.name)
	finally:
		frappe.flags.commera_frees_a_cart = False


def is_changed_there(quotation) -> bool:
	"""Whether this request is one of its calls or of its pages. A payment that shop has received orders the cart there,
	whatever is open here: refused, its buyer would have paid for nothing."""
	from commera import neo_storefront_access

	request = getattr(frappe.local, "request", None)
	method = getattr(request, neo_storefront_access.ASKED_METHOD, None)
	if method is None or frappe.flags.webshop_payment_is_in:
		return False
	if method in ("", PAID_THERE) and quotation.docstatus == 1:
		return False
	if method or request.path.startswith("/api/"):
		return method.startswith("webshop.")
	return takeover.is_serving() and not neo_storefront_access.asks_for_an_order(request.path)


def close_unpaid_payments() -> None:
	"""Closed at the provider when nobody paid, ordered when somebody did."""
	from commera.checkout.jobs import sweep_payment_request

	filters = {"status": "Pending", "creation": ("<", add_to_date(now_datetime(), minutes=-WAIT))}
	for name in frappe.get_all(REQUEST, filters=filters, order_by="creation asc", pluck="name"):
		sweep_payment_request(name, "release_if_unpaid")


def count_open_payments() -> int:
	"""The payments whose money may still come or has no order yet, and the carts whose buyer has only to confirm."""
	from commera.commera_b2b.offline import CHOICE_FIELD

	now = now_datetime()
	asked, closed = add_to_date(now, days=-DAYS_ASKED), add_to_date(now, hours=-HOURS_AFTER_CLOSING)
	paid = unplaced_payments.read_without_an_order(creation=(">", asked))
	held = {request.name for request in paid if not request.get(unplaced_payments.FLAG)}
	for filters in (
		{"status": "Pending", "creation": (">", asked)},
		{"status": "Expired", "status_reason_code": "unconfirmed", "creation": (">", asked)},
		{"status": ("in", ("Not Paid", "Expired")), "creation": (">", closed)},
	):
		held.update(frappe.get_all(REQUEST, filters=filters, pluck="name"))
	chosen = {"docstatus": 0, CHOICE_FIELD: ("is", "set"), "modified": (">", add_to_date(now, minutes=-WAIT))}
	return len(held) + frappe.db.count("Quotation", chosen)
