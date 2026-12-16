import frappe
from frappe import _
from frappe.query_builder.functions import Count
from frappe.utils.data import cint, cstr, flt, getdate, today

from commera import telemetry

# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
from commera.discounts import records
from commera.discounts.cart_context import get_cart_context
from commera.discounts.codes import add_code, enqueue_codes, normalize_code
from commera.discounts.preview import get_preview_quotation
from commera.discounts.selection import get_unmet_reason

# //// Neoffice — a shop discount is an ERP Pricing Rule (discounts/records.py).
DOCTYPE = records.RULE
PAGE_LENGTH = 20
MAX_PAGE_LENGTH = 100
MAX_TEST_LINES = 20

# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
LIST_FIELDS = (
	"name",
	"title",
	"currency",
	"method",
	"discount_type",
	"enabled",
	"starts_on",
	"ends_on",
	"value_type",
	"value",
	"maximum_discount",
	"tiered",
	"payment_condition",
	"eligibility",
	"once_per_customer",
	"usage_limit",
	"budget",
	"times_used",
	"discount_given",
	"exclude_sale_items",
	"minimum_requirement",
	"minimum_subtotal",
	"minimum_quantity",
	"buy_requirement",
	"buy_value",
	"get_quantity",
	"get_value_type",
	"get_value",
	"shipping_percentage",
	"combines_with_product",
	"combines_with_order",
	"combines_with_shipping",
)


@frappe.whitelist()
@frappe.read_only()
def get_discounts(
	tab: str = "all", search: str | None = None, start: int = 0, page_length: int = PAGE_LENGTH
):
	frappe.has_permission(DOCTYPE, ptype="read", throw=True)

	# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
	rule = frappe.qb.DocType(DOCTYPE)
	condition = rule.custom_applied_by_shop == 1
	if tab_condition := get_tab_condition(rule, tab):
		condition &= tab_condition
	if search:
		matching = frappe.get_all(
			# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
			"Coupon Code",
			filters={"coupon_code": ("like", f"%{cstr(search)}%"), "pricing_rule": ("is", "set")},
			pluck="pricing_rule",
		)
		# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
		by_text = rule.title.like(f"%{cstr(search)}%")
		condition &= by_text | rule.name.isin(matching) if matching else by_text

	names = (
		frappe.qb.from_(rule)
		.select(rule.name)
		.where(condition)
		.orderby(rule.creation, order=frappe.qb.desc)
		.limit(min(cint(page_length) or PAGE_LENGTH, MAX_PAGE_LENGTH))
		.offset(cint(start))
		# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
	).run(pluck=True)

	codes = get_code_summaries(names)
	return {
		# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
		"discounts": [as_row(records.get(name), codes.get(name, {})) for name in names],
		"total": frappe.qb.from_(rule).select(Count(rule.name)).where(condition).run()[0][0],
	}


def as_row(discount, codes: dict) -> dict:
	return {
		**{field: discount.get(field) for field in LIST_FIELDS},
		**codes,
		"tiers": [dict(tier) for tier in discount.tiers],
		"status": discount.status,
	}


# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
def get_tab_condition(rule, tab: str):
	day = getdate(today())
	if tab in ("active", "used_up"):
		# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
		started = rule.valid_from.isnull() | (rule.valid_from <= day)
		running = rule.valid_upto.isnull() | (rule.valid_upto >= day)
		used_up = (
			(rule.custom_shop_usage_limit > 0) & (rule.custom_shop_times_used >= rule.custom_shop_usage_limit)
		) | ((rule.custom_shop_budget > 0) & (rule.custom_shop_discount_given >= rule.custom_shop_budget))
		live = (rule.disable == 0) & started & running
		return live & used_up if tab == "used_up" else live & used_up.negate()
	if tab == "scheduled":
		# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
		return (rule.disable == 0) & (rule.valid_from > day)
	if tab == "expired":
		return rule.valid_upto < day
	if tab == "disabled":
		# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
		return rule.disable == 1
	return None


# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
def get_code_summaries(discounts: list[str]) -> dict[str, dict]:
	summaries = {}
	for row in records.get_codes(discounts):
		summary = summaries.setdefault(
			row.discount, {"code": None, "generated_codes": 0, "generated_codes_used": 0}
		)
		if row.is_generated:
			summary["generated_codes"] += 1
			summary["generated_codes_used"] += 1 if row.times_used else 0
		elif not summary["code"]:
			summary["code"] = row.code
	return summaries


@frappe.whitelist()
@frappe.read_only()
def get_discount(name: str) -> dict:
	frappe.has_permission(DOCTYPE, ptype="read", throw=True)
	# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
	discount = records.get(name)
	record = {field: discount.get(field) for field in records.FIELDS}
	for table in records.TABLES:
		record[table] = [dict(row) for row in discount.get(table)]
	return {
		"name": discount.name,
		**record,
		**get_code_summaries([discount.name]).get(
			discount.name, {"code": None, "generated_codes": 0, "generated_codes_used": 0}
		),
		"status": discount.status,
		"discount_class": discount.discount_class,
		"performance": {
			"orders": cint(discount.times_used),
			"discount_given": flt(discount.discount_given),
			"sales": flt(discount.sales),
			"budget_left": discount.budget_left,
		},
	}


@frappe.whitelist(methods=["POST"])
def save_discount(discount: dict | str) -> dict:
	values = frappe.parse_json(discount)
	name = values.get("name")
	frappe.has_permission(DOCTYPE, ptype="write" if name else "create", throw=True)

	# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
	saved = records.save(values, name)

	if not name:
		telemetry.capture("discount_created")
	# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
	elif values.get("code") and records.get(saved).method == "Code":
		set_single_code(saved, values["code"])
	return get_discount(saved)


def set_single_code(discount: str, code: str):
	# A used code is kept, not renamed, so its orders still link.
	code = normalize_code(code)
	# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
	current = [row for row in records.get_codes([discount]) if not row.is_generated]
	if any(normalize_code(row.code) == code for row in current):
		return
	add_code(discount, code)
	for row in current:
		if not row.times_used:
			# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
			frappe.delete_doc("Coupon Code", row.name, ignore_permissions=True)


@frappe.whitelist(methods=["POST"])
def delete_discount(name: str):
	# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
	if not records.is_shop_rule(name):
		frappe.throw(_("{0} is not a shop discount.").format(name))
	frappe.delete_doc(DOCTYPE, name)


@frappe.whitelist(methods=["POST"])
def create_codes(name: str, count: int, prefix: str | None = None) -> dict:
	frappe.has_permission(DOCTYPE, ptype="write", throw=True)
	created = enqueue_codes(name, count, prefix or "")
	return {"created": created, "queued": cint(count) - created}


@frappe.whitelist()
def download_codes(name: str):
	frappe.has_permission(DOCTYPE, ptype="read", throw=True)
	# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
	rows = [row for row in records.get_codes([name]) if row.is_generated]
	frappe.response["filename"] = f"{name}-codes.csv"
	frappe.response["filecontent"] = "code,used\n" + "".join(
		f"{row.code},{cint(row.times_used)}\n" for row in rows
	)
	frappe.response["type"] = "download"


@frappe.whitelist(methods=["POST"])
def test_discount(
	discount: dict | str,
	lines: list | str,
	payment_kind: str = "prepaid",
	first_order: int = 0,
	customer: str | None = None,
) -> dict:
	# With a customer, first_order is ignored: their group and history decide.
	frappe.has_permission(DOCTYPE, ptype="read", throw=True)
	if customer:
		frappe.has_permission("Customer", doc=customer, ptype="read", throw=True)
	values = frappe.parse_json(discount)
	lines = [
		{"item_code": cstr(line["item_code"]), "qty": max(cint(line.get("qty")), 1)}
		for line in (frappe.parse_json(lines) or [])[:MAX_TEST_LINES]
		if line.get("item_code")
	]
	if not lines:
		return {"lines": [], "subtotal": 0, "discount": 0, "total": 0, "reasons": []}

	# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
	# The test shows the rules' effect today, whatever the switch and dates say.
	draft = records.draft(
		{
			**values,
			"enabled": 1,
			"starts_on": None,
			"ends_on": None,
			"title": values.get("title") or _("this discount"),
		}
	)
	flags = {
		"commera_discounts": [draft],
		"commera_payment_kind": "cod" if payment_kind == "cod" else "prepaid",
		"commera_first_order": None if customer else bool(cint(first_order)),
	}
	quotation = get_preview_quotation(
		lines, flags=flags, fields={"party_name": customer} if customer else None
	)
	subtotal = sum(flt(item.price_list_rate) * flt(item.qty) for item in quotation.items)
	return {
		"lines": [
			{
				"item_code": item.item_code,
				"title": item.item_name,
				"qty": flt(item.qty),
				"price": flt(item.price_list_rate),
				"discount": flt(item.custom_code_discount) * flt(item.qty),
				"amount": flt(item.amount),
			}
			for item in quotation.items
		],
		"currency": quotation.currency,
		"subtotal": subtotal,
		"discount": subtotal - flt(quotation.net_total),
		"total": flt(quotation.net_total),
		"reasons": [reason[0].upper() + reason[1:]]
		if (reason := get_unmet_reason(draft, get_cart_context(quotation)))
		else [],
	}


@frappe.whitelist()
def get_editor_options() -> dict:
	frappe.has_permission(DOCTYPE, ptype="read", throw=True)
	company = frappe.defaults.get_global_default("company")
	return {
		"currency": frappe.get_cached_value("Company", company, "default_currency") if company else None,
		"customer_groups": as_picker_options(
			frappe.get_all("Customer Group", filters={"is_group": 0}, pluck="name", order_by="name")
		),
		"currencies": [
			{"label": currency.name, "value": currency.name, "symbol": currency.symbol}
			for currency in frappe.get_all(
				"Currency", filters={"enabled": 1}, fields=["name", "symbol"], order_by="name"
			)
		],
		# //// Neoffice — a Frappe 15 build without the UTM doctypes has no such table.
		"campaigns": frappe.get_all("UTM Campaign", pluck="name", order_by="name")
		if frappe.db.exists("DocType", "UTM Campaign")
		else [],
		"discount_accounts": frappe.get_all(
			"Account",
			filters={"company": company, "is_group": 0, "disabled": 0},
			pluck="name",
			order_by="name",
			limit=500,
		),
		"delivery_options": as_picker_options(get_delivery_option_titles()),
	}


def as_picker_options(names: list[str]) -> list[dict]:
	return [{"label": name, "value": name} for name in names]


def get_delivery_option_titles() -> list[str]:
	if not frappe.db.exists("DocType", "Shipping Service"):
		return []
	return frappe.get_all("Shipping Service", filters={"enabled": 1}, pluck="title", order_by="title")


@frappe.whitelist()
def search_targets(target_type: str, search: str | None = None, sellable: int = 0) -> list[dict]:
	# sellable returns variants (each size), not the template products.
	search = f"%{cstr(search)}%"
	if target_type == "Item":
		frappe.has_permission("Item", ptype="read", throw=True)
		rows = frappe.get_all(
			"Item",
			filters={"disabled": 0, "has_variants": 0}
			if cint(sellable)
			else {"disabled": 0, "variant_of": ("is", "not set")},
			or_filters={"name": ("like", search), "item_name": ("like", search)},
			fields=["name", "item_name"],
			order_by="item_name",
			limit=20,
		)
		return [{"label": row.item_name, "value": row.name} for row in rows]
	if target_type == "Item Group":
		frappe.has_permission("Item Group", ptype="read", throw=True)
		item_group = frappe.qb.DocType("Item Group")
		names = (
			frappe.qb.from_(item_group)
			.select(item_group.name)
			.where((item_group.rgt == item_group.lft + 1) & item_group.name.like(search))
			.orderby(item_group.name)
			.limit(20)
		).run(pluck=True)
		return [{"label": name, "value": name} for name in names]
	if target_type == "Customer":
		frappe.has_permission("Customer", ptype="read", throw=True)
		rows = frappe.get_list(
			"Customer",
			filters={"disabled": 0},
			or_filters={"name": ("like", search), "customer_name": ("like", search)},
			fields=["name", "customer_name", "customer_group"],
			order_by="customer_name",
			limit=20,
		)
		return [
			{"label": row.customer_name, "value": row.name, "description": row.customer_group} for row in rows
		]
	if target_type == "Brand":
		frappe.has_permission("Brand", ptype="read", throw=True)
		names = frappe.get_all(
			"Brand", filters={"name": ("like", search)}, pluck="name", order_by="name", limit=20
		)
		return [{"label": name, "value": name} for name in names]
	frappe.throw(_("Unknown target type {0}.").format(target_type))
