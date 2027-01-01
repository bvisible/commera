import frappe
from frappe import _
from frappe.query_builder import Case
from frappe.query_builder.functions import Count, Sum
from frappe.utils.data import cint, cstr, flt, getdate, today

from commera.commera.doctype.commera_cart.commera_cart import get_selection_reason

# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
from commera.discounts import neo_codes, records
from commera.discounts.activity import get_code_change_note
from commera.discounts.allocations import get_allocations
from commera.discounts.cart_context import get_cart_context
from commera.discounts.codes import (
	add_code,
	enqueue_codes,
	get_code_discount,
	get_discount_code_refusal,
	normalize_code,
)

# //// Neoffice — upstream reads its own doctype here: see shop_discount, below.
from commera.discounts.preview import get_preview_quotation
from commera.discounts.selection import (
	Selection,
	get_unmet_reason,  # //// Neoffice — upstream's is_single_use_spent is defined in this file: codes are Coupon Codes here
	validate_new_discount_code,
)
from commera.discounts.selection import (
	get_discount as get_live_discount,
)

# //// Neoffice — SHIPPING and DiscountCodeError live in shop_discount.py (the Commera Discount doctype is gone).
from commera.discounts.shop_discount import SHIPPING, DiscountCodeError
from commera.platform import telemetry
from commera.platform.list_query import parse_list_conditions
from commera.search.spellings import holds  # //// Neoffice — names in every spelling

# //// Neoffice — a shop discount is an ERP Pricing Rule (discounts/records.py).
DOCTYPE = records.RULE
PAGE_LENGTH = 20
MAX_PAGE_LENGTH = 100
MAX_TEST_LINES = 20

# The Discounts list's sortable columns and filterable fields; `creation` breaks ties.
DISCOUNT_SORT_FIELDS = {
	"created": "creation",
	"title": "title",
	# //// Neoffice — the counters sit in the "custom_shop_" columns of the Pricing Rule (records.shop_field).
	"used": records.shop_field("times_used"),
	"given": records.shop_field("discount_given"),
}
DISCOUNT_FILTER_FIELDS = ("method", "discount_type", "times_used", "discount_given")
DISCOUNT_COUNTED_TABS = ("active", "scheduled")

# //// Neoffice — what the screen edits and saves is listed where it is stored, on the ERP's Pricing Rule (discounts/records.py).
EDITABLE_FIELDS = records.FIELDS
TABLES = records.TABLES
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
	"fixed_applies_to",
	"applies_to",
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
	tab: str = "all",
	search: str | None = None,
	start: int = 0,
	page_length: int = PAGE_LENGTH,
	sort_by: str = "created",
	sort_order: str = "desc",
	conditions: list | str | None = None,
):
	frappe.has_permission(DOCTYPE, ptype="read", throw=True)
	if sort_by not in DISCOUNT_SORT_FIELDS:
		frappe.throw(_("Cannot sort by {0}.").format(sort_by))

	# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes: the list is read as names, and each
	# row is built from the shop's own record (records.get) so that the tiers and the status come from one place.
	rule = frappe.qb.DocType(DOCTYPE)
	narrowing = get_narrowing_condition(rule, search, conditions)
	condition = join_conditions(narrowing, get_tab_condition(rule, tab))
	order = frappe.qb.asc if sort_order == "asc" else frappe.qb.desc
	# //// Neoffice — the rows are listed by name, ordered on the Pricing Rule's own columns (the counters are custom_shop_ ones).
	query = frappe.qb.from_(rule).select(rule.name).where(condition)
	query = query.orderby(rule[DISCOUNT_SORT_FIELDS[sort_by]], order=order)
	if sort_by != "created":
		# //// Neoffice — creation breaks ties on every sort but the default one.
		query = query.orderby(rule.creation, order=order)
	query = query.limit(min(cint(page_length) or PAGE_LENGTH, MAX_PAGE_LENGTH)).offset(cint(start))
	names = query.run(pluck=True)

	codes = get_code_summaries(names)
	# //// Neoffice — each row is read from the Pricing Rule, with its tiers
	rows = [records.get(name) for name in names]
	matches = get_matched_codes(rows, codes, search)
	return {
		# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
		"discounts": [
			{**as_row(row, codes.get(row.name, {})), "matched_code": matches.get(row.name)} for row in rows
		],
		"total": frappe.qb.from_(rule).select(Count(rule.name)).where(condition).run()[0][0],
		"tab_counts": count_discount_tabs(rule, narrowing),
	}


# //// Neoffice — a row of the list, read from the Pricing Rule.
def as_row(discount, codes: dict) -> dict:
	return {
		**{field: discount.get(field) for field in LIST_FIELDS},
		**codes,
		"tiers": [dict(tier) for tier in discount.tiers],
		"status": discount.status,
	}


def get_matched_codes(rows, codes: dict[str, dict], search: str | None) -> dict[str, dict]:
	"""The code a search found a discount by, when nothing else in its row would match: one that was
	replaced, or the exact unique code."""
	text = cstr(search).strip().lower()
	if not text:
		return {}
	unexplained = [
		row.name
		for row in rows
		if text not in f"{row.title} {codes.get(row.name, {}).get('code') or ''}".lower()
	]
	if not unexplained:
		return {}
	# //// Neoffice — the codes are Coupon Codes, each pointing at its Pricing Rule.
	code = frappe.qb.DocType("Coupon Code")
	found = (
		frappe.qb.from_(code)
		.select(
			code.pricing_rule.as_("discount"),  # //// Neoffice — the names upstream's rows carry
			code.coupon_code.as_("code"),
			code.custom_shop_generated.as_("is_generated"),
			code.used.as_("times_used"),
		)
		.where(code.pricing_rule.isin(unexplained))
		.where(
			# //// Neoffice — as above
			((code.custom_shop_retired == 1) & code.coupon_code.like(f"%{text}%"))
			| ((code.custom_shop_generated == 1) & (code.coupon_code == normalize_code(search)))
		)
	).run(as_dict=True)
	return {row.discount: {"code": row.code, "state": get_match_state(row)} for row in found}


def get_match_state(row) -> str:
	if not row.is_generated:
		return "replaced"
	return "used" if row.times_used else "unused"


# //// Neoffice — the screen's fields sit in "custom_shop_" columns of the Pricing Rule, and only the shop's own rules are
# listed: the ERP's other pricing rules never appear here, nor in the counts of the tabs.
def get_narrowing_condition(rule, search: str | None, conditions: list | str | None):
	"""What the search box and the Filter control leave, before a tab narrows it further."""
	# //// Neoffice — only the shop's own Pricing Rules are listed.
	condition = rule.custom_applied_by_shop == 1
	parsed = parse_list_conditions(conditions, DISCOUNT_FILTER_FIELDS)
	if parsed:
		# //// Neoffice — the Filter control reads the custom_shop_ columns.
		filters = [[records.shop_field(field), operator, value] for field, operator, value in parsed]
		filtered = frappe.qb.get_query(DOCTYPE, fields=["name"], filters=filters)
		condition = condition & rule.name.isin(filtered)
	if search:
		matching = frappe.get_all(
			# //// Neoffice — the codes are Coupon Codes, each pointing at its Pricing Rule.
			"Coupon Code",
			filters={"coupon_code": ("like", f"%{cstr(search)}%"), "pricing_rule": ("is", "set")},
			pluck="pricing_rule",
		)
		# //// Neoffice — a search also matches the Coupon Codes of a rule.
		by_text = holds(rule.title, cstr(search))
		condition = join_conditions(condition, by_text | rule.name.isin(matching) if matching else by_text)
	return condition


def join_conditions(first, second):
	if first is None or second is None:
		return second if first is None else first
	return first & second


# //// Neoffice — the Active and Scheduled tab sizes count the shop's Pricing Rules.
def count_discount_tabs(rule, narrowing) -> dict:
	"""The Active and Scheduled tabs' sizes under the same search and filters, in one pass."""
	# //// Neoffice — one pass over the Pricing Rule table, with the tab conditions of get_tab_condition.
	active, scheduled = (
		Sum(Case().when(get_tab_condition(rule, tab), 1).else_(0)) for tab in DISCOUNT_COUNTED_TABS
	)
	# //// Neoffice — the counts run on the Pricing Rule table, narrowed like the list.
	query = frappe.qb.from_(rule).select(active, scheduled)
	if narrowing is not None:
		query = query.where(narrowing)
	counts = query.run()[0]
	return dict(zip(DISCOUNT_COUNTED_TABS, (cint(count) for count in counts), strict=True))


# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
def get_tab_condition(rule, tab: str):
	day = getdate(today())
	if tab in ("active", "used_up"):
		# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
		started = rule.valid_from.isnull() | (rule.valid_from <= day)
		running = rule.valid_upto.isnull() | (rule.valid_upto >= day)
		used_up = (
			(rule.custom_shop_usage_limit > 0) & (rule.custom_shop_times_used >= rule.custom_shop_usage_limit)
		) | (
			# //// Neoffice — upstream's count in the company's currency, on the Pricing Rule's columns
			(rule.custom_shop_budget > 0)
			& (rule.custom_shop_discount_given >= records.get_company_budget(rule))
		)
		live = (rule.disable == 0) & started & running  # //// Neoffice — the Pricing Rule's own switch
		return live & used_up if tab == "used_up" else live & used_up.negate()
	if tab == "scheduled":
		# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
		return (rule.disable == 0) & (rule.valid_from > day)
	if tab == "expired":
		# As the status reads: switched off wins over ended, and a start still to come over both dates.
		started = rule.valid_from.isnull() | (rule.valid_from <= day)
		return (
			(rule.disable == 0) & started & (rule.valid_upto < day)
		)  # //// Neoffice — the Pricing Rule's dates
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
	record = {field: discount.get(field) for field in EDITABLE_FIELDS}
	for table in TABLES:
		record[table] = [dict(row) for row in discount.get(table)]
	add_target_titles(record["targets"])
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


def add_target_titles(targets: list[dict]):
	"""Products are picked by name, so a saved one must not read back as its item code."""
	codes = [row["target"] for row in targets if row["target_type"] == "Item"]
	if not codes:
		return
	names = dict(
		frappe.get_all("Item", filters={"name": ["in", codes]}, fields=["name", "item_name"], as_list=True)
	)
	for row in targets:
		if row["target"] in names:
			row["title"] = names[row["target"]]


def note_change(discount: str, text: str):
	"""Codes are records of their own, so the discount's history would not show them otherwise."""
	frappe.get_doc(DOCTYPE, discount).add_comment("Edit", text)


@frappe.whitelist(methods=["POST"])
def save_discount(discount: dict | str) -> dict:
	values = frappe.parse_json(discount)
	name = values.get("name")
	frappe.has_permission(DOCTYPE, ptype="write" if name else "create", throw=True)

	# //// Neoffice — checked on what was sent: there is no Shop Discount document to hold it.
	refuse_part_numbers(values)
	if name and "code" in values and not normalize_code(values["code"]):
		refuse_cleared_code(name)
	# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
	saved = records.save(values, name)

	if not name:
		telemetry.capture("discount_created")
	# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes.
	elif values.get("code") and records.get(saved).method == "Code":
		set_single_code(saved, values["code"])
	return get_discount(saved)


# //// Neoffice — asked of the values as typed: the record is a Pricing Rule, written by records.save. So is the next one, and
# //// upstream's has_other_rows is there.
def refuse_part_numbers(values: dict):
	"""Frappe would store half a use as 0, which reads as no limit."""
	for name in records.COUNTS:
		number = flt(values.get(name))
		if number < 0 or number != int(number):
			# //// Neoffice — the label of the Pricing Rule's own column
			column = "min_qty" if name == "minimum_quantity" else records.shop_field(name)
			label = frappe.get_meta(DOCTYPE).get_label(column)
			frappe.throw(_("{0} must be a whole number.").format(_(label)))


# //// Neoffice — upstream hands it the document: here the name of the rule is enough
def refuse_cleared_code(name: str):
	"""A blank code changes nothing on the server, so it must not look saved while shoppers still use it."""
	if (
		code := get_code_summaries([name]).get(name, {}).get("code")
	):  # //// Neoffice — read from its Coupon Codes
		frappe.throw(_("Enter a code to replace {0}.").format(code))


def set_single_code(discount: str, code: str):
	code = normalize_code(code)
	# //// Neoffice — the codes are Coupon Codes, whose name is not always the code: one of the former shop has its own.
	owned = [row for row in records.get_codes([discount], or_retired=True) if not row.is_generated]
	current = [row for row in owned if not row.is_retired]
	if current and normalize_code(current[0].code) == code:
		return
	# //// Neoffice — see above
	if held := next((row for row in owned if normalize_code(row.code) == code), None):
		neo_codes.put_back(held.name, discount)
	else:
		add_code(discount, code)
	for row in current:
		if normalize_code(row.code) != code:  # //// Neoffice
			retire_code(row)
	if current:
		note_change(
			discount, get_code_change_note(current[0].code, code)
		)  # //// Neoffice — `code`, see above
		# A new discount is titled with its code, and shoppers read the title in checkout messages.
		if frappe.db.get_value(DOCTYPE, discount, "title") == current[0].code:
			frappe.db.set_value(DOCTYPE, discount, "title", code)


def retire_code(row):
	# A used code is kept so its orders still link, but it no longer works.
	# //// Neoffice — it is a Coupon Code, which the till and the desk must refuse too (discounts/neo_codes.py).
	if row.times_used:
		neo_codes.retire(row.name)
	else:
		frappe.delete_doc("Coupon Code", row.name, ignore_permissions=True)  # //// Neoffice — see above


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
	note_change(name, _("generated {0} unique codes").format(cint(count)))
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
@frappe.read_only()
def test_discount(
	discount: dict | str,
	lines: list | str,
	payment_kind: str = "prepaid",
	first_order: int = 0,
	customer: str | None = None,
	delivery: float | None = None,
	codes: list | str | None = None,
) -> dict:
	# With a customer, first_order is ignored: their group and history decide.
	frappe.has_permission(DOCTYPE, ptype="read", throw=True)
	if customer:
		frappe.has_permission("Customer", doc=customer, ptype="read", throw=True)
	values = frappe.parse_json(discount)
	lines = [
		{"item_code": cstr(line["item_code"]), "qty": get_test_quantity(line.get("qty", 1))}
		for line in (frappe.parse_json(lines) or [])[:MAX_TEST_LINES]
		if line.get("item_code")
	]
	if not lines:
		return {"lines": [], "subtotal": 0, "discount": 0, "total": 0, "codes": [], "reasons": []}

	# //// Neoffice — the Discounts screen works on ERPNext's Pricing Rules and Coupon Codes: the draft is built by
	# //// records.draft, which also casts the numbers the form sends as text (what upstream does on a Document).
	# The test shows the rules' effect today, whatever the switch and dates say.
	title = values.get("title") or normalize_code(values.get("code")) or _("this discount")
	draft = records.draft({**values, "enabled": 1, "starts_on": None, "ends_on": None, "title": title})
	is_budget_spent = carry_saved_uses(draft, values.get("name"))
	selections = get_test_selections(draft, values, frappe.parse_json(codes) or [])
	flags = {
		"commera_discounts": selections,
		"commera_payment_kind": "cod" if payment_kind == "cod" else "prepaid",
		"commera_first_order": None if customer else bool(cint(first_order)),
	}
	quotation = get_preview_quotation(
		lines, flags=flags, fields={"party_name": customer} if customer else None
	)
	for selection in selections:
		if selection.code and (refusal := get_discount_code_refusal(quotation, selection.code)):
			frappe.throw(refusal, DiscountCodeError)
	code_states, reasons = get_test_outcome(quotation, selections, draft)
	# //// Neoffice — the subtotal is the list price, so the total is read on the same basis: a tax-inclusive
	# //// price holds its VAT, which the net total leaves out (8.00 at 15 % showed 1.71 off and 6.29, not 1.20 and 6.80).
	subtotal = sum(flt(item.price_list_rate) * flt(item.qty) for item in quotation.items)
	from commera.neo_cart_charges import get_goods_total  # //// Neoffice

	total = get_goods_total(quotation)
	estimate = preview_payable(quotation, delivery, payment_kind, total) if delivery is not None else None
	return {
		"estimate": estimate,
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
		# //// Neoffice — the discount and the total on the basis the subtotal is read (see above).
		"discount": subtotal - total,
		"total": total,
		"codes": code_states,
		"reasons": reasons,
		"budget_limit": None if is_budget_spent else get_reached_budget(quotation, draft),
		"budget_spent": is_budget_spent,
		"includes_discount": any(selection.discount is draft for selection in selections),
	}


# //// Neoffice — upstream reads Commera Discount Code; a generated code is a single-use ERPNext Coupon Code here,
# //// spent once used (the same test as selection.get_coupon_refusal, without its dates: the test ignores them).
def is_single_use_spent(code: str) -> bool:
	coupon = neo_codes.get_coupon(code)
	return bool(coupon and coupon.custom_shop_generated and coupon.used)


def get_test_quantity(value) -> int:
	quantity = flt(value)
	if quantity < 1 or quantity != int(quantity):
		frappe.throw(_("Enter a whole quantity of 1 or more."))
	return int(quantity)


def carry_saved_uses(draft, name: str | None) -> bool:
	"""Tests against what shoppers have used and saved so far. Returns whether the budget is spent: then
	it is tested whole, to show what the rules give."""
	if not records.is_shop_rule(name):  # //// Neoffice — a Pricing Rule, as is the count below
		return False
	draft.name = name
	draft.discount_given = flt(frappe.db.get_value(DOCTYPE, name, records.shop_field("discount_given")))
	if draft.budget_left != 0:
		return False
	draft.discount_given = 0
	return True


def get_reached_budget(quotation, draft) -> float | None:
	budget_left = draft.get_budget_left(get_cart_context(quotation))
	if budget_left is None:
		return None
	given = sum(flt(row["amount"]) for row in get_allocations(quotation) if row["discount"] == draft.name)
	# A unit rate is rounded down, so a capped discount can end up to a paisa a unit under the budget.
	rounding = 0.01 * sum(flt(item.qty) for item in quotation.items)
	return flt(budget_left, 2) if given and given >= budget_left - rounding else None


def get_test_selections(draft, values: dict, codes: list[str]) -> list[Selection]:
	# //// Neoffice — upstream's draft has no method until the form sends one, so it is priced as an automatic
	# //// discount; ours is born with the method "Code" (records.draft), which would price nothing without a code.
	is_code_discount = draft.method == "Code" and "method" in values
	selections = [] if is_code_discount else [Selection(draft)]
	applied_codes = []
	for code in [normalize_code(code) for code in codes]:
		discount_name = get_code_discount(code)
		is_own_code = code and code == normalize_code(values.get("code"))
		if is_code_discount and (is_own_code or (discount_name and discount_name == values.get("name"))):
			if discount_name and is_single_use_spent(code):
				frappe.throw(_("{0} has already been used.").format(code), DiscountCodeError)
			if applied := next((row for row in selections if row.discount is draft), None):
				frappe.throw(
					_("{0} gives the same discount as {1}, which is already applied.").format(
						code, applied.code
					),
					DiscountCodeError,
				)
			selections.append(Selection(draft, code))
		else:
			validate_new_discount_code(code, applied_codes, active_codes=[])
			discount = get_live_discount(discount_name)
			if discount.discount_class == SHIPPING:
				frappe.throw(
					_(
						"{0} only discounts delivery. Enter the final rate in Delivery after discounts."
					).format(code),
					DiscountCodeError,
				)
			selections.append(Selection(discount, code))
		applied_codes.append(code)
	return selections


def get_test_outcome(quotation, selections: list[Selection], draft) -> tuple[list[dict], list[str]]:
	cart = get_cart_context(quotation)
	chosen = quotation.flags.get("_commera_selected_discounts") or []
	allocations = get_allocations(quotation)
	code_states, reasons = [], []
	for selection in selections:
		if selection.code:
			amount = sum(flt(row["amount"]) for row in allocations if row["code"] == selection.code)
			reason = None if amount else get_selection_reason(cart, selection, chosen)
			code_states.append(
				{
					"code": selection.code,
					"applied": bool(amount),
					"amount": flt(amount, 2),
					"reason": reason,
					"is_own": selection.discount is draft,
				}
			)
		elif reason := get_unmet_reason(selection.discount, cart):
			reasons.append(reason)
		elif len(selections) > 1 and not any(row.discount is selection.discount for row in chosen):
			reasons.append(get_selection_reason(cart, selection, chosen))
	return code_states, [reason[0].upper() + reason[1:] for reason in reasons]


@frappe.whitelist()
@frappe.read_only()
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
@frappe.read_only()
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


# //// Neoffice — goods_total is the goods on their prices' own basis (get_goods_total): the tax line is what is left.
def preview_payable(quotation, delivery: float, payment_kind: str, goods_total: float) -> dict:
	"""The test rate is the final delivery charge after any shipping discounts."""
	from math import isfinite

	from commera.checkout.charges import (
		add_cod_charge,
		get_charge_amount,
		get_cod_charge,
		set_delivery_charge_row,
	)
	from commera.checkout.cod import get_charge_account_head

	if not isfinite(delivery) or delivery < 0:
		frappe.throw(_("Enter a non-negative delivery charge."))
	set_delivery_charge_row(quotation, delivery, _("Delivery"))
	fee = get_cod_charge(quotation) if payment_kind == "cod" else 0
	if fee:
		add_cod_charge(quotation, fee, get_charge_account_head())
		quotation.calculate_taxes_and_totals()
	payable = get_charge_amount(quotation)
	return {
		"delivery": delivery,
		"cod": fee,
		# //// Neoffice — only what the goods' prices do not already hold: the goods total carries its own VAT.
		"tax": flt(quotation.grand_total - goods_total - delivery - fee, quotation.precision("grand_total")),
		"rounding": flt(payable - quotation.grand_total, quotation.precision("grand_total")),
		"payable": payable,
	}
