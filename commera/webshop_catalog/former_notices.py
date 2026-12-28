# //// Neoffice — added file (no upstream equivalent)
"""The e-mail a site wrote itself to confirm the orders of its former shop, which sent none: this shop confirms each order,
and the buyer would be told twice. It stops when this shop opens, and starts again when the takeover is undone."""

import ast

import frappe
from frappe.utils.data import cstr, evaluate_filters

from commera.sdk import STORE_ORDER_TYPE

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
BUYER, TYPE = "contact_email", "order_type"
# In the journal of the takeover: each notice it stopped, with the date this gave it. Another date is the merchant's.
STOPPED = "stopped_notices"


def read_notices() -> dict[str, list[str]]:
	"""The notices that confirm an order of the shop to its buyer: `stops`, those that do nothing else, and `goes_on`."""
	# Not at the top: notifications.py loads a good part of the shop.
	from commera.notifications import is_customer_email_enabled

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
		now = frappe.db.get_value(NOTICE, name, ["enabled", "modified"], as_dict=True)
		if now and not now.enabled and cstr(now.modified) == stopped_on:
			switch(name, 1)


def switch(name: str, enabled: int) -> str:
	"""Written straight: a notice saved is checked whole, and one that no longer passes could not be stopped."""
	frappe.db.set_value(NOTICE, name, "enabled", enabled)
	clear_notification_cache()
	# Until then, another order still reads the list as it was, and keeps it.
	frappe.db.after_commit.add(clear_notification_cache)
	return cstr(frappe.db.get_value(NOTICE, name, "modified"))


def is_on(name: str) -> bool:
	return bool(frappe.db.get_value(NOTICE, name, "enabled"))
