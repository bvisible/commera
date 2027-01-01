# //// Neoffice — added file (no upstream equivalent)
"""The business accounts asked for, in one list whoever asks. A visitor, or a person who fills in an opening link, files a
request the Neoffice theme keeps; a customer of the shop asks on their own record. Nothing is copied from one to the other:
each is read, and answered, where it is kept (api/admin/account_requests.py)."""

from urllib.parse import quote

import frappe
from frappe import _
from frappe.translate import print_language
from frappe.utils import cint, cstr, flt, get_fullname

from commera import shop
from commera.b2b import groups
from commera.b2b.card import get_effective_list
from commera.b2b.neo_settings import is_sold_in_a_market
from commera.b2b.settings import is_b2b_enabled
from commera.commera_b2b.customer_list import get_customer_list
from commera.commera_b2b.method_rules import get_group_lineage
from commera.commera_b2b.refused_accounts import REFUSAL_REASON, REFUSED_ON
from commera.localization import street
from commera.localization.language_names import get_name_in
from commera.platform.roles import SHOP_OWNER_ROLES, has_app_permission

REQUEST = "B2B Account Request"
VISITOR, CUSTOMER = "visitor", "customer"
WAITING, ACCEPTED, REFUSED = "waiting", "accepted", "refused"
FILED_AS = {WAITING: ("New", "In Progress"), ACCEPTED: ("Approved",), REFUSED: ("Rejected",)}
KEPT_AS = {WAITING: ("Pending",), ACCEPTED: ("Approved",), REFUSED: ("Rejected",)}
TAB = "b2b_pending"
MAX_PAGE = 100
FILED_FIELDS = (
	"name",
	"status",
	"company_name",
	"first_name",
	"last_name",
	"email",
	"tax_id",
	"city",
	"website_profile",
	"invitation",
	"requested_on",
	"creation",
	"handled_on",
	"rejection_reason",
)


def split_key(key: str) -> tuple[str, str]:
	"""« visitor:DEM-PRO-2026-00012 », « customer:Hotel du Lac »: who keeps the request, and under which name."""
	kind, _sign, name = cstr(key).partition(":")
	doctype = {VISITOR: REQUEST, CUSTOMER: "Customer"}.get(kind)
	if not doctype or (kind == VISITOR and not keeps_requests()) or not frappe.db.exists(doctype, name):
		throw_gone()
	return kind, name


def throw_gone() -> None:
	frappe.throw(_("This request does not exist any more."), frappe.DoesNotExistError)


def keeps_requests() -> bool:
	"""The theme is here: it files what a visitor asks."""
	return bool(frappe.db.exists("DocType", REQUEST, cache=True))


def get_page(key: str) -> str:
	return f"/commera/customers?tab={TAB}&request={quote(key, safe='')}"


def get_request_page(name: str, user: str | None = None) -> str | None:
	"""Hook `account_request_page` of the theme: who runs the shop answers a request here, not at the desk."""
	if user and not set(SHOP_OWNER_ROLES) & set(frappe.get_roles(user)):
		return None
	return get_page(f"{VISITOR}:{name}")


# The list.


def read_list(state: str = WAITING) -> list[dict]:
	"""Every request in this state, the latest first."""
	rows = [*read_filed(state), *read_kept(state)]
	return sorted(rows, key=lambda row: row["received"] or "", reverse=True)


def read_filed(state: str) -> list[dict]:
	if not keeps_requests():
		return []
	rows = frappe.get_all(
		REQUEST, filters={"status": ["in", FILED_AS[state]]}, fields=list(FILED_FIELDS), limit_page_length=0
	)
	return [
		{
			"key": f"{VISITOR}:{row.name}",
			"customer": None,
			"title": row.company_name,
			"contact": get_person(row),
			"email": row.email,
			"city": row.city,
			"shop": row.website_profile or shop.get_default_name() or None,
			"origin": "link" if row.invitation else VISITOR,
			"received": cstr(row.requested_on or row.creation)[:19],
			"answered": cstr(row.handled_on)[:19] or None,
			"reason": row.rejection_reason,
			"company_name": row.company_name,
			"tax_id": row.tax_id,
		}
		for row in rows
	]


def read_kept(state: str) -> list[dict]:
	"""The customers who asked from the shop: only a shop that sells to businesses lets them."""
	from commera.api.admin.customers import read_customer_addresses

	meta = frappe.get_meta("Customer")
	if not is_b2b_enabled() or (state == REFUSED and not meta.has_field(REFUSED_ON)):
		return []
	fields = ["name", "customer_name", "commera_b2b_company_name", "email_id", "customer_primary_contact"]
	fields += ["commera_b2b_requested_on", "commera_b2b_requested_shop", REFUSED_ON, REFUSAL_REASON]
	rows = frappe.get_list(
		"Customer",
		filters=get_kept_filters(state),
		fields=[field for field in fields if field == "name" or meta.has_field(field)],
		limit_page_length=0,
	)
	contacts = [row.customer_primary_contact for row in rows if row.customer_primary_contact]
	names = dict(
		frappe.get_all(
			"Contact", filters={"name": ["in", contacts or [""]]}, fields=["name", "full_name"], as_list=True
		)
	)
	reads_addresses = frappe.has_permission("Address", ptype="read")
	addresses = read_customer_addresses([row.name for row in rows]) if reads_addresses else {}
	return [
		{
			"key": f"{CUSTOMER}:{row.name}",
			"customer": row.name,
			"title": row.commera_b2b_company_name or row.customer_name,
			"contact": names.get(row.customer_primary_contact) or row.customer_name,
			"email": row.email_id,
			"city": (addresses.get(row.name) or {}).get("city"),
			"shop": row.commera_b2b_requested_shop or shop.get_default_name() or None,
			"origin": CUSTOMER,
			"received": cstr(row.commera_b2b_requested_on)[:19] or None,
			"answered": cstr(row.get(REFUSED_ON))[:19] or None,
			"reason": row.get(REFUSAL_REASON),
		}
		for row in rows
	]


def get_kept_filters(state: str) -> dict:
	filters = {"commera_b2b_status": ["in", KEPT_AS[state]], "disabled": 0}
	return filters | ({REFUSED_ON: ["is", "set"]} if state == REFUSED else {})


def count_waiting() -> int:
	count = frappe.db.count(REQUEST, {"status": ["in", FILED_AS[WAITING]]}) if keeps_requests() else 0
	if is_b2b_enabled():
		filters = get_kept_filters(WAITING)
		count += len(frappe.get_list("Customer", filters=filters, pluck="name", limit_page_length=0))
	return count


def summarize_refused() -> dict:
	"""How many were refused and when the last one was. The requests themselves are read when their list is opened."""
	days = []
	if keeps_requests():
		filters = {"status": ["in", FILED_AS[REFUSED]]}
		days += frappe.get_all(REQUEST, filters=filters, pluck="handled_on", limit_page_length=0)
	if is_b2b_enabled() and frappe.get_meta("Customer").has_field(REFUSED_ON):
		filters = get_kept_filters(REFUSED)
		days += frappe.get_list("Customer", filters=filters, pluck=REFUSED_ON, limit_page_length=0)
	return {"count": len(days), "latest": max((cstr(day)[:19] for day in days), default="") or None}


def search(rows: list[dict], text: str | None) -> list[dict]:
	"""Typed with its accents or without them: « sarl » finds « Sàrl »."""
	from commera.commera_loyalty.card_import import fold

	words = fold(cstr(text)).split()
	fields = ("key", "title", "contact", "email", "city")
	return [
		row
		for row in rows
		if all(word in fold(" ".join(cstr(row[field]) for field in fields)) for word in words)
	]


def mark_look_alikes(rows: list[dict]) -> list[dict]:
	"""The rows of one screen, those that look like a customer said so: it is only found out by reading them all."""
	filed = [row for row in rows if row["origin"] != CUSTOMER]
	matches = find_look_alikes(filed)
	alike = {row["key"] for row, found in zip(filed, matches, strict=True) if found}
	kept = ("key", "customer", "title", "contact", "email", "city", "shop", "origin", "received")
	return [{field: row[field] for field in kept} | {"look_alike": row["key"] in alike} for row in rows]


def find_look_alikes(rows: list[dict]) -> list[list[dict]]:
	"""The theme's own rule, which stops the approval too: company name, VAT number, e-mail address."""
	if not rows:
		return []
	from neoffice_theme.neoffice_theme.doctype.b2b_account_request.b2b_account_request import look_alikes

	people = {}
	for person in frappe.get_all(
		"B2B Request Contact",
		filters={"parenttype": REQUEST, "parent": ["in", [split_name(row) for row in rows]]},
		fields=["parent", "email"],
	):
		people.setdefault(person.parent, []).append(person)
	return look_alikes([frappe._dict(row, extra_contacts=people.get(split_name(row))) for row in rows])


def split_name(row: dict) -> str:
	return row["key"].partition(":")[2]


# The tab of the Customers screen, which upstream fills with the customers who wait.


def keep_tab(unavailable: set) -> None:
	"""A shop open to everybody is asked for business accounts too, before it sells to any business."""
	if TAB in unavailable and has_app_permission() and keeps_requests() and frappe.db.exists(REQUEST, {}):
		unavailable.discard(TAB)


def complete_tab(answer: dict, tab: str, text: str | None, sort: tuple, start: int, page_length: int) -> dict:
	"""What the Customers screen answers, with every request counted and, in their tab, listed."""
	if TAB not in answer["tabs"] or not has_app_permission():
		return answer
	if tab != TAB:
		answer["tab_counts"][TAB] = len(search(read_list(), text)) if text else count_waiting()
		return answer
	rows = search(read_list(), text)
	answer["tab_counts"][TAB] = len(rows)
	field, order = sort
	if field == "name":
		rows.sort(key=lambda row: cstr(row["title"]).casefold())
	if (order == "asc") != (field == "name"):
		rows.reverse()
	start = cint(start)
	page = rows[start : start + min(cint(page_length) or 20, MAX_PAGE)]
	answer["requests"] = mark_look_alikes(page)
	answer["refused"] = summarize_refused()
	answer["total"] = len(rows)
	return answer


# One request.


def get_person(row) -> str:
	return " ".join(filter(None, (cstr(row.first_name).strip(), cstr(row.last_name).strip())))


def read_request(key: str) -> dict:
	kind, name = split_key(key)
	request = describe_filed(name) if kind == VISITOR else describe_kept(name)
	if not request["state"]:
		throw_gone()
	return {"key": key} | request


def hold(key: str) -> str | None:
	"""The state of a request as it is now, locked until this call ends."""
	kind, name = split_key(key)
	doctype, field, states = (
		(REQUEST, "status", FILED_AS) if kind == VISITOR else ("Customer", "commera_b2b_status", KEPT_AS)
	)
	return get_state(states, frappe.db.get_value(doctype, name, field, for_update=True))


def get_state(states: dict, status: str) -> str | None:
	return next((state for state, known in states.items() if status in known), None)


def describe_filed(name: str) -> dict:
	doc = frappe.get_doc(REQUEST, name)
	stamp = doc.website_profile or shop.get_default_name() or None
	state = get_state(FILED_AS, doc.status)
	place = {"city": doc.city, "pincode": doc.pincode, "country": doc.country}
	line = street.compose_street_line(doc.address_line1, doc.house_number, doc.country)
	row = {
		"key": f"{VISITOR}:{name}",
		"company_name": doc.company_name,
		"tax_id": doc.tax_id,
		"email": doc.email,
	}
	return {
		"state": state,
		"origin": "link" if doc.invitation else VISITOR,
		"company": doc.company_name,
		"individual": doc.customer_type == "Individual",
		"contact": get_person(doc),
		"tax_id": doc.tax_id,
		"email": doc.email,
		"website": doc.website,
		"phone": doc.phone,
		"billing": write_place(line, place),
		"deliveries": [write_delivery(row, doc.country) for row in doc.delivery_addresses],
		"people": [
			{
				"name": get_person(person),
				"email": person.email,
				"role": person.designation,
				"signs_in": bool(person.can_sign_in),
			}
			for person in doc.extra_contacts
		],
		"message": doc.message,
		"shop": stamp,
		"received": cstr(doc.requested_on or doc.creation)[:19],
		"language": name_language(doc.language),
		"answered": cstr(doc.handled_on)[:19] or None,
		"answered_by": get_fullname(doc.handled_by) if doc.handled_by else None,
		"reason": doc.rejection_reason,
		"customer": doc.customer,
		"look_alikes": describe_look_alikes(row, stamp) if state != ACCEPTED else [],
		"refusal": write_refusal(doc.language, stamp),
		**read_groups(stamp, doc.customer_group),
	}


def describe_kept(name: str) -> dict:
	from commera.api.admin.customers import read_customer_order_stats_batch

	doc = frappe.get_doc("Customer", name)
	doc.check_permission("read")
	stamp = doc.get("commera_b2b_requested_shop") or shop.get_default_name() or None
	asked = doc.get("commera_b2b_requested_on")
	state = get_state(KEPT_AS, doc.commera_b2b_status)
	refused = state == REFUSED
	reads_orders = frappe.has_permission("Sales Order", ptype="read")
	orders, _latest = (
		read_customer_order_stats_batch([name]).get(name, (0, None)) if reads_orders else (None, None)
	)
	# What they pay today: their request changes nothing until it is accepted.
	paid = get_effective_list(frappe._dict(doc.as_dict(), commera_b2b_status=""), stamp)
	contact = doc.customer_primary_contact
	return {
		"state": state,
		"origin": CUSTOMER,
		"company": doc.commera_b2b_company_name or doc.customer_name,
		"contact": (contact and frappe.db.get_value("Contact", contact, "full_name")) or doc.customer_name,
		"email": get_address(doc),
		"since": cstr(doc.creation)[:10],
		"orders": orders,
		"spent": read_spent(name),
		"pays": paid["name"] if paid else None,
		# With a list of their own they can be accepted in a group that has none.
		"has_list": is_sold_in_a_market(get_customer_list(doc)),
		"message": doc.commera_b2b_notes,
		"shop": stamp,
		"received": cstr(asked)[:19] or None,
		"language": name_language(doc.get("language")),
		"answered": (cstr(doc.get(REFUSED_ON))[:19] or None) if refused else None,
		"answered_by": None,
		"reason": doc.get(REFUSAL_REASON) if refused else None,
		"customer": name,
		"look_alikes": [],
		"refusal": write_refusal(doc.get("language"), stamp),
		**read_groups(stamp, doc.customer_group, theirs=True),
	}


def read_spent(customer: str) -> float | None:
	from commera.api.admin.customer_payments import read_customer_payment_metrics_batch

	if not all(frappe.has_permission(doctype, ptype="read") for doctype in ("Sales Order", "Payment Entry")):
		return None
	return flt(read_customer_payment_metrics_batch([customer]).get(customer, (0.0, 0))[0])


def get_address(customer) -> str | None:
	"""The account they sign in with, else the address of their record."""
	from commera.emails.notifications import get_portal_user_email

	return get_portal_user_email(customer.name) or customer.email_id or None


def write_place(line: str | None, place: dict) -> list[str]:
	return street.get_address_lines(frappe._dict(place, address_line1=line)) if line or place["city"] else []


def write_delivery(row, country: str | None) -> dict:
	place = {"city": row.city, "pincode": row.pincode, "country": row.country or country}
	line = street.compose_street_line(row.address_line1, row.house_number, place["country"])
	return {"name": row.label, "lines": write_place(line, place)}


def name_language(code: str | None) -> str | None:
	return get_name_in(code, frappe.local.lang) if code else None


def describe_look_alikes(row: dict, stamp: str | None) -> list[dict]:
	"""What tells the merchant whether it is the same company: its group, its orders, whether the shop would let it in, and
	whether that customer knows the address of who asks. A name and a VAT number are public: anybody can type them, and so
	can they add a known address among the other people."""
	from commera.api.admin.customers import read_customer_order_stats_batch

	matches, by_address = find_look_alikes([row, {"key": f"{VISITOR}:", "email": row["email"]}])
	holders = {match["customer"] for match in by_address}
	names = [match["customer"] for match in matches]
	fields = ["name", "customer_group", "disabled"]
	records = {row.name: row for row in frappe.get_all("Customer", {"name": ["in", names or [""]]}, fields)}
	reads_orders = names and frappe.has_permission("Sales Order", ptype="read")
	orders = read_customer_order_stats_batch(names) if reads_orders else {}
	admitted = shop.get_reseller_groups(stamp)
	described = []
	for match in matches:
		record = records[match["customer"]]
		count, latest = orders.get(record.name, (0, None))
		described.append(
			{
				"customer": record.name,
				"name": match["customer_name"],
				"reasons": match["reasons"],
				"knows_them": match["customer"] in holders,
				"group": record.customer_group,
				"orders": count,
				"last_order": cstr(latest)[:10] or None,
				"disabled": bool(record.disabled),
				"kept_out": bool(admitted) and record.customer_group not in admitted,
			}
		)
	return described


# The group of the new account.


def read_groups(stamp: str | None, current: str | None, theirs: bool = False) -> dict:
	"""The groups the merchant may choose. The shop names those it admits; a shop that names none takes any group of the
	Wholesale page. A customer (`theirs`) may always stay in the group they have."""
	admitted = get_admitted_groups(stamp)
	names = (groups.get_groups() or keep_leaves(None)) if admitted is None else admitted
	if current and current not in names and (theirs or admitted is None) and keep_leaves([current]):
		names = [current, *names]
	return {
		"group": current if current in names else (names[0] if len(names) == 1 else None),
		"groups": [describe_group(name, stamp) for name in names],
		"admitted": admitted is not None,
	}


def get_admitted_groups(stamp: str | None) -> list[str] | None:
	"""None when the shop names no group; empty when it only names groups of groups, which hold no customer."""
	if not stamp or not shop.has_profiles():
		return None
	filters = {"parent": stamp, "parenttype": "Website Profile"}
	rows = frappe.get_all(
		"Website Profile Customer Group", filters=filters, pluck="customer_group", order_by="idx"
	)
	kept = keep_leaves(rows) if rows else []
	return [name for name in rows if name in kept] if rows else None


def keep_leaves(names: list | None) -> list[str]:
	"""Groups that hold customers: ERPNext puts none in a group of groups."""
	filters = {"is_group": 0} | ({"name": ["in", names]} if names is not None else {})
	return frappe.get_all("Customer Group", filters=filters, pluck="name", order_by="name")


def describe_group(name: str, stamp: str | None) -> dict:
	facts, invoice = groups.read_group(name), groups.read_invoice_method()
	default = (
		frappe.get_cached_doc("Commera Settings").get("b2b_default_price_list") if is_b2b_enabled() else None
	)
	lists = (facts["price_list"], shop.get_price_list_of(stamp), default)
	on_invoice = (
		invoice["enabled"]
		and (not invoice["shops"] or stamp in invoice["shops"])
		and (not invoice["groups"] or bool(get_group_lineage(name) & set(invoice["groups"])))
	)
	terms = facts["payment_label"] or groups.read_company_terms()["payment_label"]
	return {
		"group": name,
		"price_list": next((price_list for price_list in lists if is_sold_in_a_market(price_list)), None),
		# The delay and the first order are those of an invoice: said only to a group that may pay on one.
		"terms": (invoice["payment_label"] or terms) if on_invoice else None,
		"first_order": facts["first_order"] if on_invoice else None,
	}


# What the shop writes to them.


def get_shop_name(stamp: str | None) -> str:
	from commera.commera_loyalty.card_look import get_look

	return get_look(stamp)["name"]


def write_refusal(language: str | None, stamp: str | None) -> dict:
	"""Word for word what leaves, in the language of who reads it."""
	with print_language(language or frappe.db.get_default("lang")):
		return {
			"subject": _("Your request for a business account"),
			"lines": [
				_("Hello,", context="An e-mail to a business"),
				_(
					"Thank you for your request for a business account. We cannot accept it for the time being."
				),
				get_shop_name(stamp),
			],
		}


def write_acceptance(language: str | None, stamp: str | None) -> dict:
	with print_language(language or frappe.db.get_default("lang")):
		return {
			"subject": _("Your business account is open"),
			"lines": [
				_("Hello,", context="An e-mail to a business"),
				_(
					"Your request for a business account is accepted. Sign in with your usual account: the shop shows your prices."
				),
				get_shop_name(stamp),
			],
		}


def send(recipient: str | None, words: dict, language: str | None, stamp: str | None) -> bool:
	"""Whether the e-mail is on its way: Frappe sends it once this call is over, and shows what a server refused in its
	queue. One that fails never undoes the answer, already given."""
	from commera.commera_loyalty.emails import get_shop_args
	from commera.emails.notifications import send_in_shop_frame

	if not recipient or not frappe.utils.validate_email_address(recipient):
		return False
	body = "".join(f"<p>{frappe.utils.escape_html(line)}</p>" for line in words["lines"])
	try:
		with print_language(language or frappe.db.get_default("lang")):
			send_in_shop_frame(recipient, words["subject"], body, brand=get_shop_args(stamp=stamp)["brand"])
		return True
	except Exception:
		frappe.log_error("Business account request: the answer was not mailed", frappe.get_traceback())
		frappe.clear_messages()
		return False
