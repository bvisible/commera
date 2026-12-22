# //// Neoffice — added file (no upstream equivalent). The merchant's side of the partner API.
"""The merchant's side of the partner API: switch it on, give, change, suspend or refuse an access, take a key back,
read the journal. He never makes, shows or renews a key: its owner does, once (api/storefront/partner_api.py)."""

import frappe
from frappe import _
from frappe.query_builder.functions import Count
from frappe.utils import cint

from commera.api.permission import has_app_permission
from commera.commera_b2b.partner_api import SETTING, access, journal
from commera.shop import get_default_name

SETTINGS = "Commera Settings"
CHOICES = (
	"shop",
	"scope_catalogue",
	"scope_prices",
	"scope_stock",
	"stock_as_quantity",
	"scope_orders",
	"scope_send_orders",
	"auto_confirm_orders",
	"calls_per_minute",
	"calls_per_day",
	"stock_warehouses",
)


def check_customer(customer: str, permission: str = "write"):
	if not has_app_permission():
		raise frappe.PermissionError
	frappe.has_permission("Customer", doc=customer, ptype=permission, throw=True)


def calls_today(names: list[str]) -> dict:
	"""The calls each access made since midnight (the query builder: one spelling for every Frappe version)."""
	if not names:
		return {}
	call = frappe.qb.DocType(journal.DOCTYPE)
	rows = (
		frappe.qb.from_(call)
		.select(call.access, Count(call.name).as_("calls"))
		.where(call.access.isin(names) & (call.creation >= frappe.utils.today()))
		.groupby(call.access)
		.run(as_dict=True)
	)
	return {row.access: row.calls for row in rows}


def check_read():
	if not has_app_permission():
		raise frappe.PermissionError
	frappe.has_permission(access.DOCTYPE, ptype="read", throw=True)


def chosen(values: dict) -> dict:
	"""The choices the merchant named, as access.py takes them: a warehouse list may come as JSON text."""
	made = {name: values[name] for name in CHOICES if values.get(name) is not None}
	if isinstance(made.get("stock_warehouses"), str):
		made["stock_warehouses"] = frappe.parse_json(made["stock_warehouses"]) or []
	return made


def state(customer: str) -> dict:
	return {**(access.describe(customer) or {}), **journal.summarize(customer)}


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_partner_api_settings() -> dict:
	check_read()
	return {
		"enabled": access.enabled(),
		"base_url": frappe.utils.get_url("/partner/v1"),
		"contract_url": frappe.utils.get_url("/partner/v1/openapi.yaml"),
	}


@frappe.whitelist(methods=["POST"])
def save_partner_api_settings(enabled: bool | int | str) -> dict:
	"""Switch the partner API on or off. Off, the address answers like one that does not exist; the keys are kept."""
	if not has_app_permission():
		raise frappe.PermissionError
	frappe.has_permission(SETTINGS, ptype="write", throw=True)
	frappe.db.set_single_value(SETTINGS, SETTING, 1 if cint(enabled) else 0)
	frappe.clear_document_cache(SETTINGS, SETTINGS)
	return get_partner_api_settings()


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_partner_access_options() -> dict:
	"""What an access is chosen from, names only: the shops and the warehouses. The shop's admin reads neither
	doctype, and the check above already limits the caller to who may read an access."""
	check_read()
	has_shops = frappe.db.exists("DocType", "Website Profile")
	return {
		"shops": frappe.get_all("Website Profile", pluck="name", order_by="name") if has_shops else [],
		"default_shop": get_default_name(),
		"warehouses": frappe.get_all(
			"Warehouse", filters={"is_group": 0, "disabled": 0}, pluck="name", order_by="name"
		),
	}


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def list_partner_accesses(status: str | None = None, page: int = 1, page_size: int = 50) -> dict:
	check_read()
	page, page_size = max(cint(page), 1), min(max(cint(page_size), 1), 100)
	filters = {"status": status} if status else {}
	rows = frappe.get_all(
		access.DOCTYPE,
		filters=filters,
		fields=[
			"customer",
			"status",
			"shop",
			"scope_orders",
			"scope_send_orders",
			"auto_confirm_orders",
			"calls_per_minute",
			"calls_per_day",
			"key_id",
			"last_used_on",
			"requested_on",
		],
		order_by="modified desc",
		limit_start=(page - 1) * page_size,
		limit_page_length=page_size,
	)
	today = calls_today([row.customer for row in rows])
	for row in rows:
		row.calls_today = today.get(row.customer, 0)
		row.key_id = f"{access.KEY_PREFIX}{row.key_id}" if row.key_id else ""
	return {
		"page": page,
		"page_size": page_size,
		"total": frappe.db.count(access.DOCTYPE, filters),
		"accesses": rows,
	}


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_partner_access(customer: str) -> dict:
	check_customer(customer, "read")
	return state(customer)


@frappe.whitelist(methods=["GET", "POST"])
@frappe.read_only()
def get_partner_calls(
	customer: str | None = None, status: int | None = None, page: int = 1, page_size: int = 50
) -> dict:
	if customer:
		check_customer(customer, "read")
	else:
		check_read()
	return journal.list_calls(customer, cint(status) or None, page, page_size)


@frappe.whitelist(methods=["POST"])
def give_partner_access(
	customer: str,
	shop: str | None = None,
	scope_catalogue: int | None = None,
	scope_prices: int | None = None,
	scope_stock: int | None = None,
	stock_as_quantity: int | None = None,
	scope_orders: int | None = None,
	scope_send_orders: int | None = None,
	auto_confirm_orders: int | None = None,
	calls_per_minute: int | None = None,
	calls_per_day: int | None = None,
	stock_warehouses: list | str | None = None,
	note: str = "",
) -> dict:
	"""Give the access to a customer, or answer its request: it reads the shop named and what the merchant ticked."""
	check_customer(customer)
	access.give(customer, note, **chosen(locals()))
	return state(customer)


@frappe.whitelist(methods=["POST"])
def save_partner_access_limits(
	customer: str,
	shop: str | None = None,
	scope_catalogue: int | None = None,
	scope_prices: int | None = None,
	scope_stock: int | None = None,
	stock_as_quantity: int | None = None,
	scope_orders: int | None = None,
	scope_send_orders: int | None = None,
	auto_confirm_orders: int | None = None,
	calls_per_minute: int | None = None,
	calls_per_day: int | None = None,
	stock_warehouses: list | str | None = None,
) -> dict:
	"""Change what an access may read and how often: the key stays, the next call reads with the new choices."""
	check_customer(customer)
	access.change(customer, **chosen(locals()))
	return state(customer)


@frappe.whitelist(methods=["POST"])
def refuse_partner_access(customer: str, note: str = "") -> dict:
	check_customer(customer)
	access.refuse(customer, note)
	return state(customer)


@frappe.whitelist(methods=["POST"])
def suspend_partner_access(customer: str, note: str = "") -> dict:
	"""The key stops working at once. The customer keeps their portal, their orders and their invoices."""
	check_customer(customer)
	access.suspend(customer, note)
	return state(customer)


@frappe.whitelist(methods=["POST"])
def resume_partner_access(customer: str) -> dict:
	check_customer(customer)
	access.resume(customer)
	return state(customer)


@frappe.whitelist(methods=["POST"])
def revoke_partner_key(customer: str) -> dict:
	"""Take the key back for good: it cannot be restored, its owner makes another one."""
	check_customer(customer)
	access.revoke_key(customer)
	return state(customer)
