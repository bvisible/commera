# //// Neoffice — added file (no upstream equivalent)
"""The wholesale page: the groups of business customers with their list, their terms and what they are offered, the
accounts asked for, and the three choices of selling to businesses."""

import frappe
from frappe import _
from frappe.utils import cint, cstr

from commera.api.admin.customers import read_customer_addresses
from commera.api.admin.settings import write_settings_fields
from commera.api.admin.shops import check_read, check_write, read_json
from commera.b2b import groups as wholesale_groups
from commera.b2b.neo_settings import is_sold_in_a_market, validate_sold_list
from commera.b2b.quotes import effective_quote_status
from commera.b2b.settings import (
	B2B_SETTINGS_FIELDS,
	is_b2b_enabled,
)
from commera.b2b.visitor_request import ADDRESSES_FIELD, theme_installed
from commera.commera_b2b.method_rules import get_group_lineage
from commera.commera_b2b.partner_api import access
from commera.shop_notices import clean_addresses, get_addresses

GROUP = wholesale_groups.GROUP
GROUP_VALUES = ("price_list", "payment_days", "first_order", "catalogues")
FIRST_ORDERS = ("invoice_now", "transfer_first")
MAX_DAYS = 365
SETTINGS = {
	"order_reference_required": "b2b_require_po_number",
	"default_wholesale_list": "b2b_default_price_list",
	"request_recipients": ADDRESSES_FIELD,
}


def check_customers() -> None:
	check_read()
	frappe.has_permission("Customer", ptype="read", throw=True)


def check_group(group: str) -> str:
	if not group or not frappe.db.exists(GROUP, group):
		frappe.throw(_("This customer group does not exist."), frappe.DoesNotExistError)
	if frappe.db.get_value(GROUP, group, "is_group"):
		frappe.throw(_("{0} holds other groups, not customers: choose one of them.").format(group))
	return group


def read_values(values, allowed) -> dict:
	if not (values := read_json(values, dict)):
		frappe.throw(_("Nothing to save."))
	if unknown := set(values) - set(allowed):
		frappe.throw(_("Unknown field: {0}").format(", ".join(sorted(unknown))))
	return values


def read_requests() -> list:
	"""The customers whose business account waits for an answer, the oldest request first."""
	fields = ["name", "customer_name", "commera_b2b_company_name", "email_id", "mobile_no"]
	fields += ["customer_primary_contact", "commera_b2b_requested_on", "commera_b2b_requested_shop"]
	meta = frappe.get_meta("Customer")
	rows = frappe.get_list(
		"Customer",
		filters={"commera_b2b_status": "Pending", "disabled": 0},
		fields=[field for field in fields if field == "name" or meta.has_field(field)],
		order_by="creation asc",
		limit_page_length=0,
	)
	addresses = read_customer_addresses([row.name for row in rows])
	requests = [
		{
			"customer": row.name,
			"title": row.commera_b2b_company_name or row.customer_name,
			"city": (addresses.get(row.name) or {}).get("city"),
			"received": cstr(row.commera_b2b_requested_on)[:10] or None,
			"shop": row.commera_b2b_requested_shop or None,
			"contact": frappe.db.get_value("Contact", row.customer_primary_contact, "full_name")
			if row.customer_primary_contact
			else row.customer_name,
			"email": row.email_id,
			"phone": row.mobile_no,
		}
		for row in rows
	]
	return sorted(requests, key=lambda request: request["received"] or "")


def count_waiting_quotes() -> int:
	if not frappe.has_permission("Quotation", ptype="read"):
		return 0
	fields = ["docstatus", "valid_till", "commera_b2b_quote_status"]
	fields += ["commera_b2b_sales_order", "commera_b2b_superseded_by"]
	rows = frappe.get_all("Quotation", filters={"commera_is_b2b_quote": 1, "docstatus": 0}, fields=fields)
	return sum(effective_quote_status(row) == "Requested" for row in rows)


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_wholesale() -> dict:
	check_customers()
	names = wholesale_groups.get_groups()
	lineages = [get_group_lineage(name) for name in names]
	payments, deliveries = wholesale_groups.read_payments(), wholesale_groups.read_deliveries()

	def list_kept(name: str, offers: list) -> list:
		# What is open to everyone changes nothing from one group to the next: the page says so once.
		offers = wholesale_groups.keep_for(name, offers)
		return [row["title"] for row in offers if wholesale_groups.get_scope(row, lineages) != "everyone"]

	requests = read_requests()
	# Read from the database: a visitor's page built while the merchant saves can put the former settings back in
	# Frappe's cache, and this page would then show what was replaced.
	settings = frappe.get_doc("Commera Settings")
	default_list = settings.get("b2b_default_price_list")
	return {
		"enabled": is_b2b_enabled(),
		"totals": {
			"resellers": wholesale_groups.count_resellers(),
			"groups": len(names),
			"requests": len(requests),
		},
		"groups": [
			{
				**wholesale_groups.read_group(name),
				"payments": list_kept(name, payments),
				"deliveries": list_kept(name, deliveries),
			}
			for name in names
		],
		"default_wholesale_list": default_list if is_sold_in_a_market(default_list) else None,
		"company_terms": wholesale_groups.read_company_terms(),
		"invoice_method": wholesale_groups.read_invoice_method(),
		"settings": {
			"order_reference_required": bool(cint(settings.get("b2b_require_po_number"))),
			"partner_api": access.enabled(),
			# None: nothing files a request here, so there is nobody to choose.
			"request_recipients": cstr(settings.get(ADDRESSES_FIELD)) if theme_installed() else None,
			"request_recipients_default": ", ".join(get_addresses()) if theme_installed() else None,
		},
		"requests": [
			{key: request[key] for key in ("customer", "title", "city", "received", "shop")}
			for request in requests
		],
		"quotes_waiting": count_waiting_quotes(),
	}


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_wholesale_group(group: str) -> dict:
	check_customers()
	check_group(group)
	lineages = [get_group_lineage(name) for name in wholesale_groups.get_groups()]

	def describe(offers: list) -> list:
		return [
			{
				"name": offer["title"],
				"scope": wholesale_groups.get_scope(offer, lineages),
				"shops": offer["shops"],
				"groups": offer["groups"],
			}
			for offer in wholesale_groups.keep_for(group, offers)
		]

	return {
		**wholesale_groups.read_group(group),
		"payments": describe(wholesale_groups.read_payments()),
		"deliveries": describe(wholesale_groups.read_deliveries()),
	}


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_account_requests() -> list:
	check_customers()
	return read_requests()


@frappe.whitelist(methods=["POST"])
def save_wholesale_group(group: str, values: dict | str) -> dict:
	"""Change the group's own list and terms, those sent and no other."""
	check_write()
	check_group(group)
	values = read_values(values, GROUP_VALUES)
	current = frappe.db.get_value(GROUP, group, "default_price_list")
	leave_a_list_not_shown(values, "price_list", current)
	if values.get("price_list") != current:
		validate_sold_list(values.get("price_list"))
	if values.get("payment_days") is not None:
		days = cstr(values["payment_days"]).strip()
		if not days.isdecimal() or int(days) > MAX_DAYS:
			frappe.throw(_("Write the days to pay as a whole number from 0 to {0}.").format(MAX_DAYS))
		values["payment_days"] = int(days)
	if "first_order" in values and values["first_order"] not in FIRST_ORDERS:
		frappe.throw(_("Choose how the first order is paid."))
	if "catalogues" in values:
		values["catalogues"] = cint(values["catalogues"])
	wholesale_groups.save_group(group, values)
	return get_wholesale_group(group)


def leave_a_list_not_shown(values: dict, key: str, current: str | None) -> None:
	"""A list no market sells in is shown as none: a form that sends that back did not choose to drop it."""
	if key in values and not values[key] and current and not is_sold_in_a_market(current):
		del values[key]


@frappe.whitelist(methods=["POST"])
def add_wholesale_group(group: str) -> dict:
	"""Put an existing customer group on the page; it changes nothing to what the group is offered."""
	check_write()
	wholesale_groups.set_wholesale(check_group(group), True)
	return get_wholesale()


@frappe.whitelist(methods=["POST"])
def remove_wholesale_group(group: str) -> dict:
	check_write()
	check_group(group)
	if shops := wholesale_groups.get_admitting_shops(group):
		frappe.throw(
			_("The shop {0} admits this group: take it out of the shop first.").format(", ".join(shops))
		)
	wholesale_groups.set_wholesale(group, False)
	return get_wholesale()


@frappe.whitelist(methods=["POST"])
def save_wholesale_settings(values: dict | str) -> dict:
	check_write()
	values = read_values(values, SETTINGS)
	current = frappe.get_cached_doc("Commera Settings").get(SETTINGS["default_wholesale_list"])
	leave_a_list_not_shown(values, "default_wholesale_list", current)
	validate_sold_list(values.get("default_wholesale_list"))
	if "request_recipients" in values:
		values["request_recipients"] = clean_addresses(values["request_recipients"])
	write_settings_fields(
		(*B2B_SETTINGS_FIELDS, ADDRESSES_FIELD), {SETTINGS[key]: value for key, value in values.items()}
	)
	return get_wholesale()
