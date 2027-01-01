# //// Neoffice — added file (no upstream equivalent)
"""The shop's stocks (store, supplier) as the dashboard sets them: the engine of `commera.multi_warehouse`, its settings.
`Webshop Settings` is written by System Manager only, so these methods check the Commera role themselves."""

import frappe
from frappe import _
from frappe.utils import cint, cstr

from commera.platform.roles import COMMERA_ADMIN
from commera.search.spellings import anywhere
from commera.webshop_catalog import order_warehouses, sources
from commera.webshop_catalog.follow import get_website_item

SETTINGS = "Webshop Settings"
SOURCE_DOCTYPE = "Webshop Warehouse Source"
SWITCHES = ("enable_multi_warehouse", "enable_supplier_procurement", "reserve_stock_on_receipt")
# //// Neoffice — what the engine also reads in `Webshop Settings` and the old shop let the merchant set: how a supplier
# //// purchase is made, and the holidays on which no delivery counts (the delay of a stock owed by a supplier).
PROCUREMENT_MODES = ("Purchase Order", "Material Request")
SOURCE_SWITCHES = ("is_supplier_source", "auto_enable_if_stock")
SOURCE_NUMBERS = ("lead_time_days",)
SOURCE_TEXTS = ("display_label", "supplier", "visibility")
SOURCE_FIELDS = ("warehouse", *SOURCE_TEXTS, *SOURCE_SWITCHES, *SOURCE_NUMBERS)
MODES = ("Auto", "Custom", "Off")
LINK_OPTIONS = {
	"Warehouse": {"is_group": 0, "disabled": 0},
	"Supplier": {"disabled": 0},
}


def check_access():
	frappe.only_for((COMMERA_ADMIN, "System Manager"))


def is_available() -> bool:
	"""False on a site without the engine's settings: the shop then sells from its one warehouse."""
	return sources.has_engine_settings()


def get_settings_to_write():
	check_access()
	if not is_available():
		frappe.throw(_("Selling from several stocks needs the Webshop app."))
	settings = frappe.get_doc(SETTINGS)
	settings.flags.ignore_permissions = True
	return settings


def describe_settings(settings) -> dict:
	meta = frappe.get_meta(SOURCE_DOCTYPE)
	return {
		"available": True,
		"shop": order_warehouses.describe_shop(),
		**{fieldname: cint(settings.get(fieldname)) for fieldname in SWITCHES},
		"procurement_mode": settings.get("procurement_mode") or PROCUREMENT_MODES[0],
		"procurement_mode_options": list(PROCUREMENT_MODES),
		"delivery_holiday_list": settings.get("delivery_holiday_list") or "",
		"holiday_lists": frappe.get_all("Holiday List", pluck="name", order_by="name", limit=200),
		"visibility_options": cstr(meta.get_field("visibility").options).split("\n"),
		"sources": [
			{fieldname: row.get(fieldname) for fieldname in SOURCE_FIELDS}
			for row in settings.get("warehouse_sources") or []
		],
	}


@frappe.whitelist()
def get_stock_settings():
	check_access()
	if not is_available():
		return {"available": False, "shop": order_warehouses.describe_shop()}
	return describe_settings(frappe.get_doc(SETTINGS))


@frappe.whitelist(methods=["POST"])
def save_stock_switches(**kwargs):
	settings = get_settings_to_write()
	for fieldname in SWITCHES:
		if fieldname in kwargs:
			settings.set(fieldname, cint(kwargs[fieldname]))
	if "procurement_mode" in kwargs:
		mode = cstr(kwargs["procurement_mode"]).strip()
		if mode not in PROCUREMENT_MODES:
			frappe.throw(_("Choose how a supplier purchase is made: a purchase order or a material request."))
		settings.set("procurement_mode", mode)
	if "delivery_holiday_list" in kwargs:
		holidays = cstr(kwargs["delivery_holiday_list"]).strip()
		if holidays and not frappe.db.exists("Holiday List", holidays):
			frappe.throw(_("This list of holidays does not exist."))
		settings.set("delivery_holiday_list", holidays or None)
	settings.save()
	return describe_settings(settings)


def read_source_values(values: dict) -> dict:
	"""Only the fields the dashboard shows, each cast by its kind; the other fields of a row stay as they are."""
	read = {fieldname: cstr(values[fieldname]).strip() for fieldname in SOURCE_TEXTS if fieldname in values}
	read.update(
		{
			fieldname: cint(values[fieldname])
			for fieldname in (*SOURCE_SWITCHES, *SOURCE_NUMBERS)
			if fieldname in values
		}
	)
	if read.get("lead_time_days", 0) < 0:
		frappe.throw(_("The delay cannot be negative."))
	return read


@frappe.whitelist(methods=["POST"])
def save_stock_source(warehouse: str, **kwargs):
	"""Add the stock of a warehouse, or change the one already listed."""
	settings = get_settings_to_write()
	if not frappe.db.exists("Warehouse", {"name": warehouse, "is_group": 0}):
		frappe.throw(_("Choose a warehouse that holds stock."))

	row = next((row for row in settings.get("warehouse_sources") or [] if row.warehouse == warehouse), None)
	if not row:
		label = frappe.db.get_value("Warehouse", warehouse, "warehouse_name")
		row = settings.append("warehouse_sources", {"warehouse": warehouse, "display_label": label})
	row.update(read_source_values(kwargs))
	settings.save()
	return describe_settings(settings)


@frappe.whitelist(methods=["POST"])
def delete_stock_source(warehouse: str):
	settings = get_settings_to_write()
	rows = [row for row in settings.get("warehouse_sources") or [] if row.warehouse != warehouse]
	settings.set("warehouse_sources", rows)
	# webshop refuses the several stocks switched on with none listed.
	if not rows:
		settings.enable_multi_warehouse = 0
	settings.save()
	return describe_settings(settings)


@frappe.whitelist()
def get_stock_link_options(doctype: str, search_text: str = "") -> list[dict]:
	check_access()
	if doctype not in LINK_OPTIONS:
		frappe.throw(_("Unknown list {0}").format(doctype))
	title = "warehouse_name" if doctype == "Warehouse" else "supplier_name"
	rows = frappe.get_all(
		doctype,
		filters=LINK_OPTIONS[doctype],
		or_filters=anywhere(doctype, search_text, ("name", title)) if search_text else None,
		fields=["name", title],
		order_by=f"{title} asc",
		limit=20,
	)
	return [{"value": row.name, "label": row.get(title) or row.name} for row in rows]


def get_product_website_items(item_template: str) -> list[str]:
	"""Every Website Item of a product: its own, and those of its variants."""
	codes = [item_template, *frappe.get_all("Item", filters={"variant_of": item_template}, pluck="name")]
	return frappe.get_all("Website Item", filters={"item_code": ["in", codes]}, pluck="name")


@frappe.whitelist()
def get_product_stock_sources(item_template: str):
	check_access()
	if not is_available():
		return {"available": False}
	settings = frappe.get_doc(SETTINGS)
	website_item = get_website_item(item_template)
	if not website_item or not settings.get("enable_multi_warehouse"):
		return {"available": False}

	doc = frappe.get_doc("Website Item", website_item)
	return {
		"available": True,
		"mode": doc.get("warehouse_sources_mode") or "Auto",
		"warehouses": [row.warehouse for row in doc.get("additional_warehouse_sources") or []],
		"sources": [
			{"warehouse": row.warehouse, "label": row.display_label or row.warehouse}
			for row in settings.get("warehouse_sources") or []
		],
	}


@frappe.whitelist(methods=["POST"])
def save_product_stock_sources(item_template: str, mode: str, warehouses: list | str | None = None):
	settings = get_settings_to_write()
	if mode not in MODES:
		frappe.throw(_("Unknown choice {0}").format(mode))
	chosen = frappe.parse_json(warehouses) if isinstance(warehouses, str) else warehouses or []
	listed = {row.warehouse for row in settings.get("warehouse_sources") or []}
	if mode == "Custom" and not set(chosen) <= listed:
		frappe.throw(_("Choose among the stocks listed in the settings."))

	warehouses_of_mode = chosen if mode == "Custom" else []
	for name in get_product_website_items(item_template):
		set_source_mode(name, mode, warehouses_of_mode)
	return get_product_stock_sources(item_template)


def set_source_mode(website_item: str, mode: str, warehouses: list):
	doc = frappe.get_doc("Website Item", website_item)
	doc.check_permission("write")
	doc.warehouse_sources_mode = mode
	doc.set("additional_warehouse_sources", [{"warehouse": warehouse} for warehouse in warehouses])
	doc.save()
