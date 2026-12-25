# //// Neoffice — added file (no upstream equivalent): stock comes into the shop through the ERP's own documents, a
# //// Purchase Receipt from a supplier or a Stock Entry, and never at a cost of zero.

import frappe
from frappe import _
from frappe.utils.data import cint, cstr, flt

from commera.search.spellings import anywhere
from commera.webshop_catalog.stock import get_receiving_warehouse


def takes_serial_numbers() -> bool:
	"""ERPNext 16 refuses a serial number on an item until the stock settings allow it; ERPNext 15 always takes one."""
	field = "enable_serial_and_batch_no_for_item"
	if not frappe.get_meta("Stock Settings").has_field(field):
		return True
	return bool(cint(frappe.db.get_single_value("Stock Settings", field)))


def receive(
	quantities: dict, rates: dict, warehouse: str, supplier: str | None = None, serials: dict | None = None
) -> str:
	"""Submit the document that takes these items in and return its name. `rates` holds the costs typed, `serials` the
	serial number of an item that has one."""
	supplier = cstr(supplier).strip()
	frappe.has_permission("Purchase Receipt" if supplier else "Stock Entry", ptype="create", throw=True)
	costs = get_costs(list(quantities), warehouse, from_supplier=bool(supplier))

	rows = []
	for item_code, quantity in quantities.items():
		typed = flt(rates.get(item_code))
		if typed < 0:
			frappe.throw(_("Valuation Rate cannot be negative for {0}").format(item_code))
		rate = typed or costs.get(item_code)
		if not rate:
			item_name = frappe.db.get_value("Item", item_code, "item_name") or item_code
			frappe.throw(_("Enter what one {0} costs: stock cannot come in at zero.").format(item_name))
		row = {"item_code": item_code, "qty": quantity, "rate": rate}
		if serial_no := (serials or {}).get(item_code):
			row |= {"use_serial_batch_fields": 1, "serial_no": serial_no}
		rows.append(row)

	company = frappe.get_cached_value("Warehouse", warehouse, "company")
	if supplier:
		return submit_purchase_receipt(supplier, company, warehouse, rows)
	return submit_stock_entry(company, warehouse, rows)


def open_stock(item_code: str, quantity: float, cost: float, warehouse: str | None = None) -> str:
	"""The stock a new product starts with, in the warehouse sent, else the store's. Entered as ERPNext 15 enters it, against
	the company's stock adjustment account: a row left to itself takes the purchase account of the item's group."""
	from erpnext.stock.doctype.stock_entry.stock_entry_utils import make_stock_entry

	frappe.has_permission("Stock Entry", ptype="create", throw=True)
	warehouse = warehouse or get_receiving_warehouse()
	if not warehouse:
		frappe.throw(_("Set Ecommerce Warehouse in Commera Settings before receiving stock"))
	company = frappe.get_cached_value("Warehouse", warehouse, "company")
	entry = make_stock_entry(item_code=item_code, target=warehouse, qty=quantity, rate=cost, company=company)
	entry.add_comment("Comment", _("Opening Stock"))
	return entry.name


def submit_purchase_receipt(supplier: str, company: str, warehouse: str, rows: list) -> str:
	receipt = frappe.new_doc("Purchase Receipt")
	receipt.supplier = supplier
	receipt.company = company
	# The costs are typed in the shop's currency, whatever the supplier usually bills in.
	receipt.currency = frappe.get_cached_value("Company", company, "default_currency")
	receipt.conversion_rate = 1
	for row in rows:
		receipt.append("items", {**row, "warehouse": warehouse})
	receipt.insert()
	receipt.submit()
	return receipt.name


def submit_stock_entry(company: str, warehouse: str, rows: list) -> str:
	entry = frappe.new_doc("Stock Entry")
	entry.stock_entry_type = "Material Receipt"
	entry.company = company
	for row in rows:
		entry.append(
			"items",
			{
				"item_code": row["item_code"],
				"qty": row["qty"],
				"t_warehouse": warehouse,
				"basic_rate": row["rate"],
				"set_basic_rate_manually": 1,
				**{key: row[key] for key in ("use_serial_batch_fields", "serial_no") if key in row},
			},
		)
	entry.insert()
	entry.submit()
	return entry.name


def get_costs(item_codes: list, warehouse: str, from_supplier: bool = False) -> dict:
	"""What one of each item costs, from what the ERP knows: the stock's own value (not for a supplier's delivery),
	the buying price list, the last purchase, the item's buying price. An item nothing is known of is left out."""
	sources = []
	if not from_supplier:
		sources.append(
			frappe.get_all(
				"Bin",
				filters={"item_code": ["in", item_codes], "warehouse": warehouse},
				fields=["item_code", "valuation_rate as rate"],
			)
		)
	if price_list := frappe.db.get_single_value("Buying Settings", "buying_price_list"):
		sources.append(
			frappe.get_all(
				"Item Price",
				filters={"item_code": ["in", item_codes], "price_list": price_list},
				fields=["item_code", "price_list_rate as rate"],
				order_by="valid_from desc, modified desc",
			)
		)
	item_fields = ["name as item_code", "last_purchase_rate as rate"]
	sources.append(frappe.get_all("Item", filters={"name": ["in", item_codes]}, fields=item_fields))
	if frappe.get_meta("Item").has_field("buying_standard_rate"):
		item_fields = ["name as item_code", "buying_standard_rate as rate"]
		sources.append(frappe.get_all("Item", filters={"name": ["in", item_codes]}, fields=item_fields))

	costs = {}
	for rows in sources:
		for row in rows:
			if flt(row.rate) > 0:
				costs.setdefault(row.item_code, flt(row.rate))
	return costs


# Both are asked at the address of the stock's screen (api/admin/inventory.py)
@frappe.whitelist()
@frappe.read_only()
def get_receive_costs(item_codes: list | str, supplier: str | None = None) -> dict:
	"""What each item costs, for the Add stock window to start from."""
	frappe.has_permission("Stock Entry", ptype="create", throw=True)
	item_codes = [cstr(code) for code in frappe.parse_json(item_codes)]
	warehouse = get_receiving_warehouse()
	if not item_codes:
		return {}
	return get_costs(item_codes, warehouse, from_supplier=bool(cstr(supplier).strip()))


@frappe.whitelist()
@frappe.read_only()
def search_suppliers(search: str | None = None) -> list:
	"""The ERP's suppliers, for a delivery received in the store."""
	return frappe.get_list(
		"Supplier",
		filters={"disabled": 0},
		or_filters=anywhere("Supplier", cstr(search).strip(), ("name", "supplier_name")),
		fields=["name as value", "supplier_name as label"],
		order_by="supplier_name asc",
		limit=20,
	)
