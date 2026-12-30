# //// Neoffice — added file (no upstream equivalent)
"""What the store decides about returns: whether the account asks online, for how long, for which reasons, and what it
answers to each request."""

import frappe
from frappe import _
from frappe.utils.data import cint, cstr

from commera.orders import return_papers, store_returns
from commera.orders.exchanges import AT_ONCE, EXCHANGE, WHEN_BACK
from commera.orders.return_requests import (
	BOTH,
	CUSTOMER,
	DOCTYPE,
	LABEL_FIELD,
	LABEL_KEYS,
	LEAVES_FIELD,
	NOT_IN_STORE,
	OFFERS_FIELD,
	OWN_LABEL,
	PAID_BY_FIELD,
	REFUND,
	SHOP,
	SWITCH,
	add_first_reasons,
	get_reasons,
	get_rules,
	takes_requests,
)
from commera.orders.return_window import get_return_period
from commera.orders.store_returns import WISHES

SETTINGS = "Commera Settings"
FILE_FIELD = "custom_return_label_file"
MAX_DAYS = 3650
MAX_REASONS = 20
# As the screen names them, the values the ERP keeps.
OFFERS = {"both": BOTH, "exchange": EXCHANGE, "refund": REFUND}
PAYERS = {"shop": SHOP, "customer": CUSTOMER}
KINDS = {key: value for value, key in LABEL_KEYS.items()}
LEAVES = {"after": WHEN_BACK, "at_once": AT_ONCE}


@frappe.whitelist()
def get_return_settings() -> dict:
	frappe.has_permission(SETTINGS, ptype="read", throw=True)
	settings = frappe.get_cached_doc(SETTINGS)
	return {
		"accepts": takes_requests(),
		"days": get_return_period(),
		"reasons": [
			{**row, "offers": "both" if len(row["offers"]) > 1 else row["offers"][0]} for row in get_reasons()
		],
		"label": {
			"kind": LABEL_KEYS.get(settings.get(LABEL_FIELD), "none"),
			"file": read_label_file(settings.get(FILE_FIELD)),
			"swiss_post_linked": return_papers.is_swiss_post_linked(),
			"swiss_post_offered": return_papers.is_swiss_post_offered(),
		},
		"exchange_leaves": "at_once" if settings.get(LEAVES_FIELD) == AT_ONCE else "after",
		"in_store": {
			"on": not cint(settings.get(NOT_IN_STORE)),
			"address": return_papers.read_store_address(),
		},
	}


def read_label_file(url: str | None) -> dict | None:
	if not url:
		return None
	name = frappe.db.get_value("File", {"file_url": url}, "file_name")
	return {"name": name or url.rpartition("/")[2], "url": url}


@frappe.whitelist(methods=["POST"])
def save_return_settings(
	accepts: bool | int | None = None,
	days: int | None = None,
	reasons: list | str | None = None,
	label_kind: str | None = None,
	label_file: dict | str | None = None,
	exchange_leaves: str | None = None,
	in_store: bool | int | None = None,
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
	if label_file is not None:
		settings.set(FILE_FIELD, take_label_file(frappe.parse_json(label_file)))
	if label_kind is not None:
		settings.set(LABEL_FIELD, pick(KINDS, label_kind))
	if exchange_leaves is not None:
		settings.set(LEAVES_FIELD, pick(LEAVES, exchange_leaves))
	if in_store is not None:
		settings.set(NOT_IN_STORE, 0 if cint(in_store) else 1)
	if settings.get(LABEL_FIELD) == OWN_LABEL and not settings.get(FILE_FIELD):
		frappe.throw(_("Add the PDF of your return label."))
	settings.save()
	return get_return_settings()


def pick(choices: dict, key):
	if key not in choices:
		frappe.throw(_("{0} is not a choice.").format(cstr(key)))
	return choices[key]


def take_label_file(chosen: dict | None) -> str | None:
	"""The file just uploaded from this screen: a private PDF its sender may read."""
	name = cstr(chosen.get("name")) if isinstance(chosen, dict) else ""
	if not name:
		return None
	file = frappe.get_doc("File", name)
	file.check_permission("read")
	content = file.get_content()
	if (
		not file.is_private
		or not (content if isinstance(content, bytes) else content.encode())[:5] == b"%PDF-"
	):
		frappe.throw(_("The return label is a PDF."))
	return file.file_url


def write_reasons(settings, reasons: list):
	"""The reasons, in the order given: [{name, label, offers, paid_by}]. One already there keeps its row, so a translated
	reason keeps its own words."""
	if not isinstance(reasons, list) or not all(isinstance(reason, dict) for reason in reasons):
		frappe.throw(_("The reasons must be a list."))
	named = {row.name: row for row in settings.reason_for_return}
	kept = {_(row.display_name): row for row in settings.reason_for_return}
	# « Too small » and « too small » are one reason: the ERP refuses the second, and the whole list with it.
	found = {}
	for reason in reasons:
		if label := " ".join(cstr(reason.get("label")).split())[:140]:
			found.setdefault(label.casefold(), {**reason, "label": label})
	if len(found) > MAX_REASONS:
		frappe.throw(_("{0} reasons at most.").format(MAX_REASONS))
	settings.set("reason_for_return", [])
	for reason in found.values():
		label = reason["label"]
		before = named.get(reason.get("name")) or kept.get(label)
		same = before and _(before.display_name) == label
		settings.append(
			"reason_for_return",
			{
				"display_name": before.display_name if same else label,
				"description": before.description if before else None,
				**get_written_rules(reason, before),
			},
		)


def get_written_rules(reason: dict, before) -> dict:
	"""What the screen says of a reason, else what it was, else what a new one starts with."""
	rules = get_rules(before.display_name if before else reason["label"])
	if before:
		rules.update({field: before.get(field) or rules[field] for field in rules})
	if reason.get("offers"):
		rules[OFFERS_FIELD] = pick(OFFERS, reason["offers"])
	if reason.get("paid_by"):
		rules[PAID_BY_FIELD] = pick(PAYERS, reason["paid_by"])
	return rules


@frappe.whitelist(methods=["POST"])
def answer_return_request(
	name: str,
	accepted: bool | int,
	word: str | None = None,
	wish: str | None = None,
	paid_by: str | None = None,
	label_kind: str | None = None,
) -> dict:
	"""Accepts or refuses, and writes to the buyer. `in_desk`: the goods and the money go on in the ERP's own window.
	`wish`, `paid_by`, `label_kind`: what the store offers instead of what was asked."""
	name = cstr(name)
	order = frappe.db.get_value(DOCTYPE, name, "sales_order")
	if not order:
		frappe.throw(_("Return {0} not found").format(name), frappe.DoesNotExistError)
	frappe.has_permission(DOCTYPE, ptype="write", doc=name, throw=True)
	frappe.has_permission("Sales Order", ptype="read", doc=order, throw=True)
	offered = {
		"wish": pick({key: value for value, key in WISHES.items()}, wish) if wish else None,
		"paid_by": pick(PAYERS, paid_by) if paid_by else None,
		"label_kind": pick(KINDS, label_kind) if label_kind else None,
	}
	request = store_returns.answer(name, bool(cint(accepted)), word, **offered)
	in_desk = store_returns.may_receive([row.item_code for row in request.items])
	return {
		"status": request.status.lower(),
		"in_desk": in_desk,
		"exchange_order": request.exchange_order or None,
		"label_error": request.label_error or None,
	}
