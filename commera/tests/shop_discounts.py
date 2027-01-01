# //// Neoffice — added file (no upstream equivalent): what tests make, read and change on a shop discount, which is
# //// the ERP's Pricing Rule and its Coupon Codes.
import frappe

from commera.discounts import records
from commera.discounts.shop_discount import ShopDiscount


def create(values: dict) -> str:
	"""As the shop's administrator would, whoever the test is acting as."""
	return records.save(values, ignore_permissions=True)


def read(name: str) -> ShopDiscount:
	return records.get(name)


def change(name: str, **values):
	records.save(values, name, ignore_permissions=True)


def get_counters(name: str, for_update: bool = False) -> tuple:
	"""(times used, discount given, sales)."""
	columns = [records.shop_field(counter) for counter in records.COUNTERS]
	return frappe.db.get_value("Pricing Rule", name, columns, for_update=for_update)


def set_counters(name: str, **counters):
	values = {records.shop_field(counter): value for counter, value in counters.items()}
	frappe.db.set_value("Pricing Rule", name, values)
	frappe.clear_document_cache("Pricing Rule", name)


def switch_off(name: str):
	"""Past the screen's checks, as a cleanup does."""
	frappe.db.set_value("Pricing Rule", name, "disable", 1)
	frappe.clear_document_cache("Pricing Rule", name)


def switch_off_automatic():
	for name in frappe.get_all(
		"Pricing Rule",
		filters={records.SHOP: 1, "custom_shop_method": "Automatic", "disable": 0},
		pluck="name",
	):
		switch_off(name)


def get_codes(name: str, generated: int | None = None) -> list[str]:
	rows = records.get_codes([name])
	return [row.code for row in rows if generated is None or row.is_generated == generated]


def desk_coupon(code: str, rule: str):
	"""A code typed on the ERP's own Coupon Code form, not inserted yet."""
	return frappe.get_doc(
		{
			"doctype": "Coupon Code",
			"coupon_name": f"ZZ Desk {frappe.generate_hash(length=8)}",
			"coupon_code": code,
			"coupon_type": "Promotional",
			"pricing_rule": rule,
		}
	)


def set_used(code: str, uses: int = 1):
	frappe.db.set_value("Coupon Code", {"coupon_code": code}, "used", uses)


def get_uses(code: str, for_update: bool = False) -> int:
	return frappe.db.get_value("Coupon Code", {"coupon_code": code}, "used", for_update=for_update)
