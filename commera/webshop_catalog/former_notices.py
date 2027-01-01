# //// Neoffice — added file (no upstream equivalent)
"""The e-mail a site wrote itself to confirm the orders of its former shop, which sent none: this shop confirms each order,
and the buyer would be told twice. It stops when this shop opens, and starts again when the takeover is undone. Whatever the
moment its money comes, an order is confirmed by the shop its cart was filled in (leave_it_to_ours, confirm_what_it_began)."""

import ast
from functools import partial

import frappe
from frappe.email.doctype.notification.notification import evaluate_alert
from frappe.utils.data import cstr, evaluate_filters, flt

from commera.checkout.item_price_guard import SKIP_FLAG
from commera.sdk import STORE_ORDER_TYPE
from commera.side_jobs import do_and_save
from commera.webshop_catalog import takeover

try:
	from frappe.email.doctype.notification.notification import clear_notification_cache
except ImportError:  # Frappe 15 keeps them in one hash, by doctype

	def clear_notification_cache():
		frappe.cache.delete_value("notifications")


# Not the one of an invoice: this shop joins it to its confirmation when it is there by then, and sends none made later
# (notifications.get_order_attachments).
NOTICE, ORDER = "Notification", "Sales Order"
CONFIRMATION = "order_confirmation"
# An order is confirmed when it is made: a reminder, a change of status or a cancellation says something else.
MOMENTS = ("New", "Submit")
MOMENT_OF = {"after_insert": "New", "on_submit": "Submit"}
BUYER, TYPE = "contact_email", "order_type"
# In the journal of the takeover: each notice it stopped, with the date this gave it. Another date is the merchant's.
STOPPED = "stopped_notices"


def read_notices() -> dict[str, list[str]]:
	"""The notices that confirm an order of the shop to its buyer: `stops`, those that do nothing else, and `goes_on`."""
	# Not at the top: notifications.py loads a good part of the shop.
	from commera.emails.notifications import is_customer_email_enabled

	found = {"stops": [], "goes_on": []}
	if not is_customer_email_enabled(CONFIRMATION):
		return found  # the merchant switched ours off: theirs is the only one
	written = {"enabled": 1, "channel": "Email", "document_type": ORDER, "event": ["in", MOMENTS]}
	for name in frappe.get_all(NOTICE, filters=written, pluck="name", order_by="name asc"):
		try:
			if what := weigh(frappe.get_doc(NOTICE, name)):
				found[what].append(name)
		except Exception:
			# One that cannot be read is left as it is: it is no reason to stop a takeover, nor an update.
			frappe.log_error(f"The notification {name} could not be read"[:140])
	return found


def weigh(notice) -> str | None:
	"""None when no buyer of the shop receives it."""
	in_the_shop = holds(notice, STORE_ORDER_TYPE)
	to_the_buyer = [
		row
		for row in notice.recipients
		if row.receiver_by_document_field == BUYER
		and judge_words(row.condition, STORE_ORDER_TYPE) is not False
	]
	if in_the_shop is False or not to_the_buyer:
		return None
	others = frappe.get_meta(ORDER).get_options(TYPE) or ""
	elsewhere = any(
		holds(notice, other) is not False for other in {"", *others.split("\n")} - {STORE_ORDER_TYPE}
	)
	to_the_team = notice.send_to_all_assignees or any(
		row not in to_the_buyer or row.receiver_by_role or row.cc or row.bcc for row in notice.recipients
	)
	return "goes_on" if elsewhere or to_the_team else "stops"


# What a condition says of an order of one type: True, False, or None when the type alone does not tell.


def holds(notice, order_type: str) -> bool | None:
	if notice.get("condition_type") == "Filters":  # Frappe 16
		return judge_filters(frappe.parse_json(notice.filters) or [], order_type)
	return judge_words(notice.condition, order_type)


def judge_filters(filters: list, order_type: str) -> bool | None:
	about_the_type = [each for each in filters if TYPE in each[:2]]
	if about_the_type and not evaluate_filters({"doctype": ORDER, TYPE: order_type}, about_the_type):
		return False
	return True if len(about_the_type) == len(filters) else None


def judge_words(condition: str | None, order_type: str) -> bool | None:
	if not cstr(condition).strip():
		return True
	return judge(PutType(order_type).visit(ast.parse(condition.strip(), mode="eval").body))


def judge(node) -> bool | None:
	if isinstance(node, ast.BoolOp):
		verdicts, settles = {judge(value) for value in node.values}, isinstance(node.op, ast.Or)
		if settles in verdicts:
			return settles
		return None if None in verdicts else not settles
	if isinstance(node, ast.UnaryOp) and isinstance(node.op, ast.Not):
		verdict = judge(node.operand)
		return None if verdict is None else not verdict
	try:
		return bool(frappe.safe_eval(ast.unparse(node), None, {}))
	except Exception:
		return None  # it reads something else of the order


class PutType(ast.NodeTransformer):
	"""`doc.order_type` and `doc.get("order_type")` become the type itself."""

	def __init__(self, order_type: str):
		self.type = ast.Constant(order_type)

	def visit_Attribute(self, node):
		return self.type if node.attr == TYPE and is_the_order(node.value) else self.generic_visit(node)

	def visit_Call(self, node):
		asks = (
			isinstance(node.func, ast.Attribute) and node.func.attr == "get" and is_the_order(node.func.value)
		)
		if asks and node.args and getattr(node.args[0], "value", None) == TYPE:
			return self.type
		return self.generic_visit(node)


def is_the_order(node) -> bool:
	return isinstance(node, ast.Name) and node.id == "doc"


# The two moments of a takeover.


def stop(journal: dict) -> dict[str, list[str]]:
	"""When this shop opens: the former one confirms its orders with them until then. Once each: one that the merchant
	switched on again stays on."""
	found = read_notices()
	found["stops"] = [name for name in found["stops"] if name not in journal.get(STOPPED, {})]
	for name in found["stops"]:
		journal.setdefault(STOPPED, {})[name] = switch(name, 0)
	return found


def start_again(journal: dict) -> None:
	"""When the former shop sells again; not those somebody wrote in since."""
	for name, stopped_on in journal.pop(STOPPED, {}).items():
		if is_as_left(name, stopped_on):
			switch(name, 1)


def is_as_left(name: str, stopped_on: str) -> bool:
	now = frappe.db.get_value(NOTICE, name, ["enabled", "modified"], as_dict=True)
	return bool(now and not now.enabled and cstr(now.modified) == stopped_on)


def leave_it_to_ours(order, method=None) -> None:
	"""Sales Order, before it is saved. One paid here while the former shop serves again (a payment begun before, a draft of
	cash on delivery) is confirmed by this shop, whose link opens its page: the notice is silent for it, and for it alone. When
	the merchant has switched ours off, `read_notices` names none: theirs goes."""
	if not is_ours(order):
		return
	# An order that began before the switch reads them stopped still, and Frappe already lists them for everybody.
	silent = frappe.get_all(NOTICE, filters={"document_type": ORDER, "enabled": 0}, pluck="name")
	if takeover.read_awaited():
		silent += read_notices()["stops"]
	order.flags.notifications_executed = [*(order.flags.notifications_executed or []), *silent]


def is_ours(order) -> bool:
	"""From a checkout of this shop, which gives the order the key of its link and says how it is paid, unless nothing is due. An
	email gives a key to one of the former shop too, and no mode (neo_order_access.set_default_payment_mode)."""
	says_how = order.get("custom_ecommerce_payment_mode") or not flt(order.get("grand_total"))
	return bool(frappe.flags.get(SKIP_FLAG) or (order.get("custom_order_access_key") and says_how))


def confirm_what_it_began(order, method) -> None:
	"""Sales Order, made or submitted. A cart of the former shop whose money comes once this shop has opened is ordered by the
	former one, which counts on the notice: stopped by then, it speaks for that order still."""
	if order.order_type != STORE_ORDER_TYPE or is_ours(order):
		return
	carts = {row.prevdoc_docname for row in order.items if row.prevdoc_docname}
	filters = {"name": ("in", list(carts))}
	began = carts and frappe.db.get_value("Quotation", filters, "creation", order_by="creation asc")
	if not began:
		return
	from commera.webshop_catalog.migration import get_journal

	for name, stopped_on in get_journal().get(STOPPED, {}).items():
		moment = frappe.db.get_value(NOTICE, name, "event")
		if moment == MOMENT_OF[method] and cstr(began) < stopped_on and is_as_left(name, stopped_on):
			# The list of the notices, kept for everybody, may still name it: Frappe would send it too.
			order.flags.notifications_executed = [*(order.flags.notifications_executed or []), name]
			frappe.db.after_commit.add(partial(do_and_save, partial(tell, order.name, name, moment)))


def tell(order: str, name: str, moment: str) -> None:
	evaluate_alert(frappe.get_doc(ORDER, order), name, moment)


def switch(name: str, enabled: int) -> str:
	"""Written straight: a notice saved is checked whole, and one that no longer passes could not be stopped."""
	frappe.db.set_value(NOTICE, name, "enabled", enabled)
	clear_notification_cache()
	# Until then, another order still reads the list as it was, and keeps it.
	frappe.db.after_commit.add(clear_notification_cache)
	return cstr(frappe.db.get_value(NOTICE, name, "modified"))


def is_on(name: str) -> bool:
	return bool(frappe.db.get_value(NOTICE, name, "enabled"))
