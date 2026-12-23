# //// Neoffice — added file (no upstream equivalent)
"""What the store decides about returns: whether the account asks online, for how long, for which reasons, and what it
answers to each request."""

import frappe
from frappe import _
from frappe.utils.data import cint, cstr

from commera.orders import store_returns
from commera.orders.return_requests import DOCTYPE, SWITCH, add_first_reasons, get_reasons, takes_requests
from commera.orders.return_window import get_return_period

SETTINGS = "Commera Settings"
MAX_DAYS = 3650
MAX_REASONS = 20


@frappe.whitelist()
def get_return_settings() -> dict:
	frappe.has_permission(SETTINGS, ptype="read", throw=True)
	return {"accepts": takes_requests(), "days": get_return_period(), "reasons": get_reasons()}


@frappe.whitelist(methods=["POST"])
def save_return_settings(
	accepts: bool | int | None = None, days: int | None = None, reasons: list | str | None = None
) -> dict:
	"""Writes what it is given. `days` comes with the first `accepts`: nothing is asked online before the store chose it."""
	frappe.has_permission(SETTINGS, ptype="write", throw=True)
	settings = frappe.get_doc(SETTINGS)
	if days is not None:
		if not 1 <= cint(days) <= MAX_DAYS:
			frappe.throw(_("Choose between 1 and {0} days.").format(MAX_DAYS))
		settings.return_period = cint(days)
	if accepts is not None:
		if cint(accepts) and not cint(settings.return_period):
			frappe.throw(_("Choose how many days your customers have to send an item back."))
		settings.set(SWITCH, 0 if cint(accepts) else 1)
	if reasons is not None:
		write_reasons(settings, frappe.parse_json(reasons))
	elif cint(accepts):
		add_first_reasons(settings)
	settings.save()
	return get_return_settings()


def write_reasons(settings, labels: list):
	"""The reasons, in the order given. One already there keeps its row, so a translated reason keeps its own words."""
	if not isinstance(labels, list):
		frappe.throw(_("The reasons must be a list."))
	kept = {_(row.display_name): row for row in settings.reason_for_return}
	# « Too small » and « too small » are one reason: the ERP refuses the second, and the whole list with it.
	found = {}
	for label in (" ".join(label.split())[:140] for label in labels if isinstance(label, str)):
		if label:
			found.setdefault(label.casefold(), label)
	wanted = list(found.values())
	if len(wanted) > MAX_REASONS:
		frappe.throw(_("{0} reasons at most.").format(MAX_REASONS))
	settings.set("reason_for_return", [])
	for label in wanted:
		row = kept.get(label)
		settings.append(
			"reason_for_return",
			{
				"display_name": row.display_name if row else label,
				"description": row.description if row else None,
			},
		)


@frappe.whitelist(methods=["POST"])
def answer_return_request(name: str, accepted: bool | int, word: str | None = None) -> dict:
	"""Accepts or refuses, and writes to the buyer. `in_desk`: the goods and the money go on in the ERP's own window."""
	name = cstr(name)
	order = frappe.db.get_value(DOCTYPE, name, "sales_order")
	if not order:
		frappe.throw(_("Return {0} not found").format(name), frappe.DoesNotExistError)
	frappe.has_permission(DOCTYPE, ptype="write", doc=name, throw=True)
	frappe.has_permission("Sales Order", ptype="read", doc=order, throw=True)
	request = store_returns.answer(name, bool(cint(accepted)), word)
	in_desk = store_returns.may_receive([row.item_code for row in request.items])
	return {"status": request.status.lower(), "in_desk": in_desk}
