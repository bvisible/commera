# //// Neoffice — added file (no upstream equivalent)
"""What the store decides about returns: whether the account asks online, for how long, for which reasons, and what it
answers to each request."""

import frappe
from frappe import _
from frappe.utils.data import cint, cstr

from commera.orders import return_papers, return_sheet, store_returns
from commera.orders.exchanges import AT_ONCE, EXCHANGE, WHEN_BACK
from commera.orders.return_requests import (
	BOTH,
	BUYER_LABEL_FIELD,
	CUSTOMER,
	DOCTYPE,
	LABEL_FIELD,
	LABEL_KEYS,
	LEAVES_FIELD,
	NO_LABEL,
	NOT_IN_STORE,
	OFFERS_FIELD,
	OWN_LABEL,
	PAID_BY_FIELD,
	REFUND,
	SHOP,
	SWISS_POST,
	SWITCH,
	add_first_reasons,
	clean_reason,
	get_reasons,
	get_rules,
	takes_requests,
)
from commera.orders.return_window import get_return_period
from commera.orders.store_returns import WISHES
from commera.shipping import swiss_post

SETTINGS = "Commera Settings"
FILE_FIELD = "custom_return_label_file"
MAX_DAYS = 3650
MAX_REASONS = 20
# As the screen names them, the values the ERP keeps.
OFFERS = {"both": BOTH, "exchange": EXCHANGE, "refund": REFUND}
PAYERS = {"shop": SHOP, "customer": CUSTOMER}
KINDS = {key: value for value, key in LABEL_KEYS.items()}
LEAVES = {"after": WHEN_BACK, "at_once": AT_ONCE}
BUYER_KINDS = {"swiss_post": SWISS_POST, "none": NO_LABEL}
SHEET_PAYERS = {**PAYERS, "none": NO_LABEL}
PAPERS = {"peel_off": return_sheet.PEEL_OFF, "plain": return_sheet.PLAIN}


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
		"buyer_label": read_buyer_label(settings),
		"sheet": read_sheet(settings),
		"exchange_leaves": "at_once" if settings.get(LEAVES_FIELD) == AT_ONCE else "after",
		"in_store": {
			"on": not cint(settings.get(NOT_IN_STORE)),
			"address": return_papers.read_store_address(),
		},
	}


def read_buyer_label(settings) -> dict:
	"""The label a buyer pays at the counter, and the licence Swiss Post gives the store for it."""
	account = return_papers.is_swiss_post_linked() and swiss_post.get_account(swiss_post.PARCEL)
	kind = settings.get(BUYER_LABEL_FIELD)
	return {
		"kind": get_key(BUYER_KINDS, kind) or "none",
		"licence": swiss_post.format_return_licence(account.return_licence) if account else None,
	}


def read_sheet(settings) -> dict:
	return {
		"on": bool(cint(settings.get(return_sheet.SHEET_FIELD))),
		"label": get_key(SHEET_PAYERS, settings.get(return_sheet.PAYER_FIELD)) or "none",
		"labels": [key for key, payer in PAYERS.items() if return_sheet.is_label_chosen(settings, payer)],
		"paper": get_key(PAPERS, settings.get(return_sheet.PAPER_FIELD)) or "plain",
		"tips": return_sheet.read_tips(),
	}


def get_key(choices: dict, value) -> str | None:
	return next((key for key, kept in choices.items() if kept == value), None)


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
	buyer_label_kind: str | None = None,
	sheet: dict | str | None = None,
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
	if buyer_label_kind is not None:
		settings.set(BUYER_LABEL_FIELD, pick(BUYER_KINDS, buyer_label_kind))
		if settings.get(BUYER_LABEL_FIELD) == SWISS_POST and not return_papers.is_swiss_post_payable():
			frappe.throw(_("Write your licence for paid returns first."))
	if sheet is not None:
		write_sheet(settings, frappe.parse_json(sheet))
	if settings.get(LABEL_FIELD) == OWN_LABEL and not settings.get(FILE_FIELD):
		frappe.throw(_("Add the PDF of your return label."))
	leave_out_a_missing_label(settings)
	settings.save()
	return get_return_settings()


def write_sheet(settings, sheet: dict) -> None:
	"""Any of {on, label, paper, tips}."""
	if not isinstance(sheet, dict):
		frappe.throw(_("{0} is not a choice.").format(cstr(sheet)))
	if "on" in sheet:
		settings.set(return_sheet.SHEET_FIELD, 1 if cint(sheet["on"]) else 0)
	if "paper" in sheet:
		settings.set(return_sheet.PAPER_FIELD, pick(PAPERS, sheet["paper"]))
	if "tips" in sheet:
		return_sheet.write_tips(settings, sheet["tips"])
	if "label" in sheet:
		payer = pick(SHEET_PAYERS, sheet["label"])
		if payer != NO_LABEL and not return_sheet.is_label_chosen(settings, payer):
			frappe.throw(_("Choose this return label first."))
		settings.set(return_sheet.PAYER_FIELD, payer)


def leave_out_a_missing_label(settings) -> None:
	"""The sheet no longer names a label the store gave up."""
	payer = settings.get(return_sheet.PAYER_FIELD)
	if payer in PAYERS.values() and not return_sheet.is_label_chosen(settings, payer):
		settings.set(return_sheet.PAYER_FIELD, NO_LABEL)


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
		if label := clean_reason(reason.get("label")):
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
