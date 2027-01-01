# //// Neoffice — added file (no upstream equivalent)
"""A business account asked for, read and answered from Commera, whoever asked: a visitor's request makes the customer and
the account (the theme's own approval), a customer's opens the prices of their group on the record they have."""

import frappe
from frappe import _
from frappe.utils import cint, cstr

from commera.api.admin.b2b import save_customer_b2b
from commera.api.admin.customers import save_customer_group
from commera.api.admin.shops import check_write
from commera.api.admin.wholesale import check_customers
from commera.b2b.neo_settings import plain_line
from commera.b2b.settings import is_b2b_enabled
from commera.commera_b2b import account_requests
from commera.commera_b2b.account_requests import ACCEPTED, CUSTOMER, REQUEST, WAITING
from commera.commera_b2b.customer_list import get_list_to_approve
from commera.commera_b2b.refused_accounts import REFUSAL_REASON, note_answer
from commera.platform.roles import is_commera_admin

REASON_MAX = 500
# What the answer did to the prices: opened, or worth nothing without a price list, or stopped by an error, or left as they
# were on the record the account was opened on.
OPEN, UNPRICED, FAILED, KEPT = "open", "unpriced", "failed", "kept"


def check_answer() -> None:
	check_write()
	frappe.has_permission("Customer", ptype="write", throw=True)


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_account_request(request: str) -> dict:
	check_customers()
	return account_requests.read_request(request) | {
		"can_answer": is_commera_admin() and frappe.has_permission("Customer", ptype="write")
	}


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_refused_account_requests() -> list[dict]:
	check_customers()
	kept = ("key", "title", "origin", "shop", "answered", "reason")
	rows = account_requests.read_list(account_requests.REFUSED)
	rows.sort(key=lambda row: row["answered"] or "", reverse=True)
	return [{field: row[field] for field in kept} for row in rows]


@frappe.whitelist(methods=["POST"])
def correct_account_request(
	request: str, company: str, tax_id: str | None = None, shown: str | None = WAITING
) -> dict:
	"""The company is another one than the customer it looks like: its name or its VAT number says so first."""
	check_answer()
	state = read_to_answer(request, shown)["state"]
	doc = get_filed(request)
	if state == ACCEPTED:
		frappe.throw(_("This request is accepted already: change the customer's record."))
	if not (company := plain_line(company)) or len(company) > 140:
		frappe.throw(_("Enter the name of the company, 140 characters at most."))
	doc.company_name, doc.tax_id = company, plain_line(tax_id) or None
	doc.save(ignore_permissions=True)
	return account_requests.read_request(request)


@frappe.whitelist(methods=["POST"])
def accept_account_request(
	request: str,
	customer_group: str | None = None,
	customer: str | None = None,
	shown: str | None = WAITING,
) -> dict:
	"""`customer`: the record the merchant says is theirs, among those the request looks like. `shown`: the state their
	window says, for a request a colleague refused meanwhile is only accepted by who sees that it was refused."""
	check_answer()
	kind, name = account_requests.split_key(request)
	before = read_to_answer(request, shown)
	if before["state"] == ACCEPTED:
		frappe.throw(_("This request is accepted already."))
	if customer:
		check_theirs(customer, before)
	elif customer_group not in [row["group"] for row in before["groups"]]:
		frappe.throw(_("Choose the customer group of the new account."))
	answer = (
		accept_customer(name, customer_group)
		if kind == CUSTOMER
		else accept_filed(request, customer_group, customer)
	)
	return answer | read_answered(request)


def read_to_answer(request: str, shown: str | None) -> dict:
	"""The request, held until this answer is given. Of two people who answer at once, the second waits here and is told: an
	ordinary reading shows them the request as it was when their own call began. Who answers from a window opened before
	a colleague's answer is told too: it still shows the state (`shown`) their answer was meant for."""
	before = account_requests.read_request(request)
	if account_requests.hold(request) != before["state"] or before["state"] != shown:
		frappe.throw(_("Somebody has just answered this request."))
	return before


def check_theirs(customer: str, request: dict) -> None:
	"""The record the account opens on: its owner will read its orders and prices."""
	match = next((row for row in request["look_alikes"] if row["customer"] == customer), None)
	if not match:
		frappe.throw(_("Choose this customer among those the request looks like."))
	if match["kept_out"]:
		frappe.throw(
			_("{0} does not admit the group of this customer: change it on their page first.").format(
				request["shop"]
			)
		)
	frappe.has_permission("Customer", doc=customer, ptype="write", throw=True)


def accept_customer(name: str, group: str) -> dict:
	doc = frappe.get_doc("Customer", name)
	if doc.customer_group != group:
		save_customer_group(name, group)
	frappe.flags.commera_answered_by_letter = (
		True  # the one below, not upstream's "Wholesale approved" beside it
	)
	try:
		save_customer_b2b(name, "Approved")
	finally:
		frappe.flags.commera_answered_by_letter = False
	stamp, language = doc.get("commera_b2b_requested_shop"), doc.get("language")
	words = account_requests.write_acceptance(language, stamp)
	return {
		"told": account_requests.send(account_requests.get_address(doc), words, language, stamp),
		"prices": OPEN,
	}


def accept_filed(request: str, group: str | None, customer: str | None) -> dict:
	doc = get_filed(request)
	done = doc.approve(customer_group=None if customer else group, use_existing_customer=customer)
	if done.get("status") == "duplicate":
		frappe.throw(_("A customer looks like this company: say first whether it is them."))
	return {
		"told": done["told"],
		"activation_link": done["activation_link"],
		"created": not customer,
		"prices": read_kept_prices(customer)
		if customer
		else open_wholesale(done["customer"], doc.company_name),
	}


def read_kept_prices(name: str) -> str | None:
	"""An account opened on a record changes nothing of what that customer pays: the merchant gives them wholesale access on
	their page, or gives it back there after having removed it."""
	if not is_b2b_enabled() or frappe.db.get_value("Customer", name, "commera_b2b_status") == "Approved":
		return None
	return KEPT


def open_wholesale(name: str, company: str) -> str | None:
	"""The new customer of an accepted request buys as a business in every shop, as one approved on their own page. None
	when the shops sell to no business. The account is open and its owner told by now: what fails here is said, it takes
	nothing back and leaves nothing half done."""
	if not is_b2b_enabled():
		return None
	frappe.db.savepoint("open_wholesale")
	try:
		doc = frappe.get_doc("Customer", name, for_update=True)
		if not get_list_to_approve(doc):
			return UNPRICED
		note_answer(doc, "Approved")
		doc.commera_b2b_status = "Approved"
		doc.commera_b2b_company_name = doc.commera_b2b_company_name or company
		doc.flags.ignore_mandatory = True
		doc.save()
		return OPEN
	except Exception:
		frappe.db.rollback(save_point="open_wholesale")
		frappe.log_error("Business account request: the prices were not opened", frappe.get_traceback())
		frappe.clear_messages()
		return FAILED


@frappe.whitelist(methods=["POST"])
def refuse_account_request(
	request: str, reason: str | None = None, notify: bool | int | str = 1, shown: str | None = WAITING
) -> dict:
	"""`reason` stays with the team: the e-mail does not say it."""
	check_answer()
	kind, name = account_requests.split_key(request)
	reason = cstr(reason).strip()
	if len(reason) > REASON_MAX:
		frappe.throw(_("Write the reason in {0} characters at most.").format(REASON_MAX))
	if read_to_answer(request, shown)["state"] != WAITING:
		frappe.throw(_("This request has already been answered."))
	if kind == CUSTOMER:
		save_customer_b2b(name, "Rejected")
		frappe.db.set_value("Customer", name, REFUSAL_REASON, reason or None)
		doc = frappe.get_doc("Customer", name)
		recipient, stamp = account_requests.get_address(doc), doc.get("commera_b2b_requested_shop")
	else:
		doc = get_filed(request)
		doc.reject(reason or None)
		recipient, stamp = doc.email, doc.website_profile
	language = doc.get("language")
	told = None
	if cint(notify):
		told = account_requests.send(
			recipient, account_requests.write_refusal(language, stamp), language, stamp
		)
	return {"told": told} | read_answered(request)


def get_filed(request: str):
	"""The theme's document. Its own rights are those of the desk; who runs the shop was checked above."""
	kind, name = account_requests.split_key(request)
	if kind == CUSTOMER:
		frappe.throw(_("A customer's request is changed on their own page."))
	doc = frappe.get_doc(REQUEST, name)
	doc.flags.ignore_permissions = True
	return doc


def read_answered(request: str) -> dict:
	"""The request as it now stands, how many still wait, and the next one."""
	waiting = account_requests.read_list(WAITING)
	return {
		"request": account_requests.read_request(request),
		"waiting": len(waiting),
		"next": waiting[0]["key"] if waiting else None,
	}
