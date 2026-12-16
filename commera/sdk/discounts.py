import frappe

# //// Neoffice — the SDK reads and writes ERPNext's records.
from commera.discounts import records
from commera.discounts.allocations import get_allocations
from commera.discounts.codes import add_code as add_discount_code
from commera.discounts.codes import generate_codes as generate_discount_codes
from commera.discounts.preview import get_preview_quotation
from commera.sdk.types import Discount, DiscountAllocation, DiscountInput

__all__ = [
	"add_code",
	"create_discount",
	"generate_codes",
	"get_discount",
	"get_order_discounts",
	"list_discounts",
	"preview_cart",
	"update_discount",
]

# //// Neoffice — a shop discount is an ERP Pricing Rule (discounts/records.py).
DOCTYPE = records.RULE


def get_discount(name: str) -> Discount:
	# //// Neoffice — the SDK reads and writes ERPNext's records.
	"""Needs read permission on Pricing Rule."""
	frappe.has_permission(DOCTYPE, "read", name, throw=True)
	return as_discount(records.get(name))


def list_discounts(status: str | None = None, limit: int = 100) -> list[Discount]:
	"""status is computed, so it filters after the read (may return < limit)."""
	# //// Neoffice — the SDK reads and writes ERPNext's records.
	names = frappe.get_list(
		DOCTYPE, filters={records.SHOP: 1}, pluck="name", order_by="creation desc", limit=limit
	)
	codes = get_codes(names)
	# //// Neoffice — the SDK reads and writes ERPNext's records.
	discounts = [as_discount(records.get(name), codes) for name in names]
	return [discount for discount in discounts if not status or discount["status"] == status]


def create_discount(values: DiscountInput, code: str | None = None) -> Discount:
	# //// Neoffice — the SDK reads and writes ERPNext's records.
	return as_discount(records.get(records.save({"method": "Code", **values, "code": code})))


def update_discount(name: str, values: dict) -> Discount:
	"""A table in values replaces the stored rows."""
	# //// Neoffice — the SDK reads and writes ERPNext's records.
	return as_discount(records.get(records.save(values, name)))


def add_code(discount: str, code: str) -> str:
	frappe.has_permission(DOCTYPE, "write", discount, throw=True)
	return add_discount_code(discount, code)


def generate_codes(discount: str, count: int, prefix: str = "") -> list[str]:
	frappe.has_permission(DOCTYPE, "write", discount, throw=True)
	return generate_discount_codes(discount, count, prefix)


def preview_cart(lines: list[dict], codes: list[str] | None = None, payment_kind: str = "prepaid") -> dict:
	flags = {"commera_payment_kind": "cod" if payment_kind == "cod" else "prepaid"}
	user = None if frappe.session.user == "Guest" else frappe.session.user
	quotation = get_preview_quotation(lines, "\n".join(codes or []), user, flags)
	return {
		"lines": [
			{
				"item_code": item.item_code,
				"qty": item.qty,
				"price": item.price_list_rate,
				"rate": item.rate,
				"amount": item.amount,
				"discount": item.custom_discount,
			}
			for item in quotation.items
		],
		"discounts": get_allocations(quotation),
		"subtotal": quotation.total,
		"total": quotation.net_total,
	}


def get_order_discounts(sales_order: str) -> list[DiscountAllocation]:
	doc = frappe.get_doc("Sales Order", sales_order)
	doc.check_permission("read")
	return get_allocations(doc)


def get_codes(discounts: list[str]) -> dict[str, list[str]]:
	codes = {}
	# //// Neoffice — the SDK reads and writes ERPNext's records.
	for row in records.get_codes(discounts):
		codes.setdefault(row.discount, []).append(row.code)
	return codes


# //// Neoffice — the SDK reads and writes ERPNext's records.
def as_discount(discount, codes: dict[str, list[str]] | None = None) -> Discount:
	if codes is None:
		codes = get_codes([discount.name])
	return {
		# //// Neoffice — the SDK reads and writes ERPNext's records.
		**{field: discount.get(field) for field in (*records.FIELDS, *records.COUNTERS)},
		**{table: [dict(row) for row in discount.get(table)] for table in records.TABLES},
		"name": discount.name,
		"status": discount.status,
		"discount_class": discount.discount_class,
		"codes": codes.get(discount.name, []),
	}
