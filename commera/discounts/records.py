# //// Neoffice — added file (no upstream equivalent). A shop discount IS the ERP's Pricing Rule and its codes are
# //// Coupon Codes; only this module knows where each field of the "Discounts" screen sits on them.
import json

import frappe
from frappe import _
from frappe.model.delete_doc import raise_link_exists_exception
from frappe.query_builder import Case
from frappe.utils.data import cint, cstr, flt, getdate, today
from frappe.utils.nestedset import get_root_of

from commera.commera_loyalty.ledger import TILL_FLAG
from commera.discounts.allocations import ALLOCATIONS_FIELD
from commera.discounts.codes import add_code, normalize_code
from commera.discounts.neo_codes import code_terms, validate_code_shape
from commera.discounts.shop_discount import PERCENTAGE, ShopDiscount, get_company_exchange_rate

RULE = "Pricing Rule"
SHOP = "custom_applied_by_shop"
# The ERP's own engine skips a rule whose condition is false: the shop applies its rules itself, to every document.
NEVER = "0"
MAX_CUSTOMERS = 100
# What the screen has and the ERP has not: each sits in the "custom_shop_" field of the same name.
SHOP_FIELDS = (
	"method",
	"discount_type",
	"maximum_discount",
	"fixed_applies_to",
	"tiered",
	"applies_to",
	"exclude_sale_items",
	"buy_requirement",
	"buy_value",
	"uses_per_order",
	"get_quantity",
	"get_value_type",
	"get_value",
	"delivery_options",
	"shipping_percentage",
	"maximum_shipping_rate",
	"payment_condition",
	"eligibility",
	"combines_with_product",
	"combines_with_order",
	"combines_with_shipping",
	"usage_limit",
	"once_per_customer",
	"budget",
	"campaign",
	"discount_account",
)
NOT_NEGATIVE = (
	"value",
	"maximum_discount",
	"buy_value",
	"uses_per_order",
	"get_quantity",
	"get_value",
	"shipping_percentage",
	"maximum_shipping_rate",
	"minimum_subtotal",
	"minimum_quantity",
	"usage_limit",
	"budget",
)
# //// Neoffice — the fields of the screen that hold a switch or a count, and those that hold an amount (see draft).
WHOLE_NUMBERS = (
	"enabled",
	"tiered",
	"exclude_sale_items",
	"combines_with_product",
	"combines_with_order",
	"combines_with_shipping",
	"once_per_customer",
	"uses_per_order",
	"get_quantity",
	"minimum_quantity",
	"usage_limit",
)
# //// Neoffice — the counts of the screen: half a use would be stored as 0, which reads as no limit (api/admin/discounts.py).
COUNTS = ("uses_per_order", "get_quantity", "minimum_quantity", "usage_limit")
DECIMALS = (
	"value",
	"maximum_discount",
	"buy_value",
	"get_value",
	"shipping_percentage",
	"maximum_shipping_rate",
	"minimum_subtotal",
	"budget",
)
# Written by the orders that use the discount, never by the screen.
COUNTERS = ("times_used", "discount_given", "sales")
TABLES = {
	"tiers": ("minimum_subtotal", "value"),
	"targets": ("role", "target_type", "target"),
	"customer_groups": ("customer_group",),
	"customers": ("customer", "customer_name"),
}
# Held by the ERP's own fields, so a change made on the Pricing Rule itself is the shop's too.
NATIVE_FIELDS = (
	"title",
	"currency",
	"enabled",
	"starts_on",
	"ends_on",
	"value_type",
	"value",
	"minimum_requirement",
	"minimum_subtotal",
	"minimum_quantity",
)
FIELDS = (*NATIVE_FIELDS, *SHOP_FIELDS)
DEFAULTS = {
	"method": "Code",
	"enabled": 1,
	"value_type": PERCENTAGE,
	"fixed_applies_to": "Each Item",
	"applies_to": "All Products",
	"buy_requirement": "Quantity",
	"get_quantity": 1,
	"get_value_type": "Free",
	"shipping_percentage": 100,
	"minimum_requirement": "None",
	"payment_condition": "Any",
	"eligibility": "Everyone",
	"combines_with_shipping": 1,
}
# The ERP table and column a kind of target is mirrored into.
NATIVE_TARGETS = {
	"Item": ("Item Code", "items", "item_code"),
	"Item Group": ("Item Group", "item_groups", "item_group"),
	"Brand": ("Brand", "brands", "brand"),
}


def shop_field(name: str) -> str:
	return f"custom_shop_{name}"


def is_shop_rule(name: str | None) -> bool:
	return bool(name and frappe.get_cached_value(RULE, name, SHOP))


def get(name: str) -> ShopDiscount:
	rule = frappe.get_cached_doc(RULE, name)
	if not rule.get(SHOP):
		raise frappe.DoesNotExistError(_("{0} is not a shop discount.").format(name))
	return ShopDiscount(as_values(rule))


def as_values(rule) -> dict:
	percentage = rule.rate_or_discount == "Discount Percentage"
	values = {name: rule.get(shop_field(name)) for name in (*SHOP_FIELDS, *COUNTERS)}
	values.update(
		name=rule.name,
		creation=rule.creation,
		title=rule.title,
		currency=rule.currency,
		enabled=0 if cint(rule.disable) else 1,
		starts_on=rule.valid_from,
		ends_on=rule.valid_upto,
		value_type=PERCENTAGE if percentage else "Fixed Amount",
		value=flt(rule.discount_percentage if percentage else rule.discount_amount),
		minimum_requirement="Subtotal" if flt(rule.min_amt) else "Quantity" if flt(rule.min_qty) else "None",
		minimum_subtotal=flt(rule.min_amt),
		minimum_quantity=cint(rule.min_qty),
	)
	for table, fields in TABLES.items():
		values[table] = rows_of(rule.get(shop_field(table)), fields)
	return values


def rows_of(rows, fields: tuple[str, ...]) -> list:
	return [frappe._dict({field: row.get(field) for field in fields}) for row in rows or []]


def draft(values: dict) -> ShopDiscount:
	"""A discount as typed, never saved: what the screen's test prices."""
	record = dict.fromkeys(("name", *FIELDS))
	record.update(dict.fromkeys(COUNTERS, 0))
	record.update(DEFAULTS)
	record.update({name: values[name] for name in FIELDS if values.get(name) is not None})
	record.update({table: rows_of(values.get(table), fields) for table, fields in TABLES.items()})
	# //// Neoffice — the form sends numbers as text and this draft has no Document to cast them (upstream calls
	# //// _fix_numeric_types on its draft): a "0" would read as a limit. Ported from api/admin/discounts.py.
	for name in WHOLE_NUMBERS:
		if record.get(name) is not None:
			record[name] = cint(record[name])
	for name in DECIMALS:
		if record.get(name) is not None:
			record[name] = flt(record[name])
	for tier in record["tiers"]:
		tier.minimum_subtotal, tier.value = flt(tier.minimum_subtotal), flt(tier.value)
	record["tiers"].sort(key=lambda tier: flt(tier.minimum_subtotal))
	return ShopDiscount(record)


def save(values: dict, name: str | None = None, ignore_permissions: bool = False) -> str:
	"""Writes the screen's record onto a new rule, or onto the rule it came from; `values` may hold a part."""
	rule = frappe.get_doc(RULE, name) if name else frappe.new_doc(RULE)
	if name and not rule.get(SHOP):
		frappe.throw(_("{0} is not a shop discount.").format(name))
	record = as_values(rule) if name else {**dict.fromkeys(FIELDS), **DEFAULTS, **no_rows()}
	record.update({field: values[field] for field in (*FIELDS, *TABLES) if field in values})
	if not name and "starts_on" not in values:
		record["starts_on"] = today()

	code = normalize_code(values.get("code"))
	if record["method"] != "Code" and code:
		frappe.throw(_("Only a code discount takes codes."))
	if record["method"] == "Code" and not name and "code" in values and not code:
		frappe.throw(_("A code discount needs a code."))
	if code and not name:
		# Before the rule is saved: the code is its title, and one too long was refused in the ERP's own words.
		validate_code_shape(code)
	record["title"] = record["title"] or code or None
	validate(record)

	write(rule, record)
	rule.save(ignore_permissions=ignore_permissions or None)
	if not name and record["method"] == "Code" and code:
		add_code(rule.name, code)
	return rule.name


def has_own_value(record: dict) -> bool:
	"""Whether the discount's one value is what it takes off: not a delivery, a free article or a tier."""
	if record["discount_type"] == "Amount Off Order":
		return not cint(record["tiered"])
	return record["discount_type"] == "Amount Off Products"


def validate(record: dict):
	if not record["discount_type"]:
		frappe.throw(_("Choose what the discount gives."), frappe.MandatoryError)
	if cint(record["enabled"]) and has_own_value(record) and flt(record["value"]) <= 0:
		frappe.throw(_("Give the discount a value above 0."))
	if any(flt(record[name]) < 0 for name in NOT_NEGATIVE):
		frappe.throw(_("A discount takes no negative number."), frappe.NonNegativeError)
	if (
		record["starts_on"]
		and record["ends_on"]
		and getdate(record["starts_on"]) > getdate(record["ends_on"])
	):
		frappe.throw(_("Starts On must be on or before Ends On."))

	percentages = [record["shipping_percentage"]]
	if record["value_type"] == PERCENTAGE:
		percentages += [record["value"], *(tier.get("value") for tier in record["tiers"])]
	if record["get_value_type"] == PERCENTAGE:
		percentages.append(record["get_value"])
	if any(flt(percentage) > 100 for percentage in percentages):
		frappe.throw(_("A percentage cannot be more than 100."))

	# Ported from upstream's CommeraDiscount.validate_values.
	if record["discount_type"] == "Amount Off Order" and cint(record["tiered"]):
		if cint(record["enabled"]) and not record["tiers"]:
			frappe.throw(_("Add at least one spend tier, or turn spend tiers off."))
		thresholds = [flt(tier.get("minimum_subtotal")) for tier in record["tiers"]]
		if len(set(thresholds)) < len(thresholds):
			frappe.throw(_("Each spend tier needs a different spend amount."))

	roles = {target.get("role") for target in record["targets"]}
	if record["discount_type"] == "Buy X Get Y":
		if not {"Buys", "Gets"} <= roles or not flt(record["buy_value"]) or not cint(record["get_quantity"]):
			frappe.throw(_("Buy X Get Y needs what the customer buys, how much, and what they get."))
	elif roles & {"Buys", "Gets"}:
		frappe.throw(_("Buys and Gets rows are only for Buy X Get Y."))

	if cint(record["enabled"]):
		if record["eligibility"] == "Customer Groups" and not record["customer_groups"]:
			frappe.throw(_("Choose at least one customer group, or let everyone use this discount."))
		if record["eligibility"] == "Specific Customers" and not record["customers"]:
			frappe.throw(_("Choose at least one customer, or let everyone use this discount."))
	if len(record["customers"]) > MAX_CUSTOMERS:
		frappe.throw(_("A discount can be limited to at most {0} customers.").format(MAX_CUSTOMERS))


def adopt(name: str, settings: dict):
	"""An ERP rule becomes the shop's and keeps its value, dates and minimum: only the shop's fields are written."""
	rule = frappe.get_doc(RULE, name)
	native = as_values(rule)
	record = {
		**dict.fromkeys(FIELDS),
		**DEFAULTS,
		**no_rows(),
		**{field: native[field] for field in NATIVE_FIELDS},
		**settings,
	}
	validate(record)
	write_shop_fields(rule, record)
	rule.save(ignore_permissions=True)


def release(name: str, condition: str | None):
	"""Back to the ERP's own engine; its codes never left."""
	rule = frappe.get_doc(RULE, name)
	rule.set(SHOP, 0)
	rule.condition = condition
	rule.save(ignore_permissions=True)


def no_rows() -> dict:
	return {table: [] for table in TABLES}


def write_shop_fields(rule, record: dict):
	rule.update({SHOP: 1, "condition": NEVER, **{shop_field(name): record[name] for name in SHOP_FIELDS}})
	for table, fields in TABLES.items():
		rows = rows_of(record[table], fields)
		if table == "tiers":
			rows.sort(key=lambda tier: flt(tier.minimum_subtotal))
		# Untouched rows stay, so the history does not say they changed.
		if has_other_rows(rule.get(shop_field(table)), rows, fields):
			rule.set(shop_field(table), rows)


def has_other_rows(current, rows: list[dict], fields: tuple[str, ...]) -> bool:
	"""Upstream's, of api/admin/discounts.py."""

	def comparable(row):
		# The form sends numbers as text, so "2000" is the stored 2000.0.
		return [flt(row.get(field)) if field in DECIMALS else cstr(row.get(field)) for field in fields]

	return [comparable(row) for row in current or []] != [comparable(row) for row in rows]


def get_company() -> str:
	"""The shop sells for one company: its rules carry it, and only its documents are priced by them."""
	return frappe.db.get_single_value("Commera Settings", "company") or frappe.defaults.get_global_default(
		"company"
	)


def write(rule, record: dict):
	company = get_company()
	percentage = record["value_type"] == PERCENTAGE
	# The till reads the rule's own value: a discount whose value is not what it takes off keeps 0 there.
	value = flt(record["value"]) if has_own_value(record) else 0
	write_shop_fields(rule, record)
	rule.update(
		{
			"title": record["title"],
			"selling": 1,
			"buying": 0,
			"company": company,
			"currency": record["currency"] or frappe.get_cached_value("Company", company, "default_currency"),
			"disable": 0 if cint(record["enabled"]) else 1,
			"valid_from": record["starts_on"] or None,
			"valid_upto": record["ends_on"] or None,
			"coupon_code_based": 1 if record["method"] == "Code" else 0,
			"price_or_product_discount": "Price",
			"rate_or_discount": "Discount Percentage" if percentage else "Discount Amount",
			"discount_percentage": value if percentage else 0,
			"discount_amount": 0 if percentage else value,
			"min_amt": flt(record["minimum_subtotal"]) if record["minimum_requirement"] == "Subtotal" else 0,
			"min_qty": cint(record["minimum_quantity"]) if record["minimum_requirement"] == "Quantity" else 0,
		}
	)
	mirror_eligibility(rule, record)
	mirror_targets(rule, record)
	if rule.meta.has_field("one_time_per_customer"):
		rule.one_time_per_customer = cint(record["once_per_customer"])


def mirror_eligibility(rule, record: dict):
	"""The ERP's "Applicable For" holds one customer or one group; the shop's lists are what decides."""
	rule.applicable_for = ""
	if record["eligibility"] == "Customer Groups" and len(record["customer_groups"]) == 1:
		rule.applicable_for = "Customer Group"
		rule.customer_group = record["customer_groups"][0].get("customer_group")
	elif record["eligibility"] == "Specific Customers" and len(record["customers"]) == 1:
		rule.applicable_for = "Customer"
		rule.customer = record["customers"][0].get("customer")


def mirror_targets(rule, record: dict):
	"""The ERP asks a rule to name what it applies to; the shop's own targets are what decides."""
	if record["discount_type"] in ("Amount Off Order", "Free Shipping"):
		rule.apply_on = "Transaction"
		return
	role = "Gets" if record["discount_type"] == "Buy X Get Y" else "Applies To"
	targets = [row for row in record["targets"] if row.get("role") == role]
	if role == "Applies To" and record["applies_to"] == "All Products":
		targets = []
	kind = targets[0].get("target_type") if targets else "Item Group"
	apply_on, table, column = NATIVE_TARGETS[kind]
	named = [row.get("target") for row in targets if row.get("target_type") == kind]
	rule.apply_on = apply_on
	rule.set(table, [{column: value} for value in dict.fromkeys(named or [get_root_of("Item Group")])])


def get_company_budget(rule):
	"""Upstream's, on the Pricing Rule's columns: the budgets of a list in the company currency, which Discount given is
	kept in, at each discount currency's rate."""
	filters = {SHOP: 1, shop_field("budget"): [">", 0], "currency": ["is", "set"]}
	currencies = frappe.get_all(RULE, filters=filters, pluck="currency", distinct=True)
	rates = {currency: get_company_exchange_rate(currency) for currency in currencies}
	foreign = {currency: rate for currency, rate in rates.items() if rate != 1}
	if not foreign:
		return rule.custom_shop_budget
	budget = Case()
	for currency, rate in sorted(foreign.items()):
		budget = budget.when(rule.currency == currency, rule.custom_shop_budget * rate)
	return budget.else_(rule.custom_shop_budget)


def get_codes(rules: list[str], or_retired: bool = False) -> list:
	"""The codes a shopper may enter; `or_retired`, those that were replaced too (neo_codes.retire)."""
	if not rules:
		return []
	return frappe.get_all(
		"Coupon Code",
		filters={"pricing_rule": ("in", rules), **({} if or_retired else {"custom_shop_retired": 0})},
		fields=[
			"name",
			"coupon_code as code",
			"pricing_rule as discount",
			"used as times_used",
			"custom_shop_generated as is_generated",
			"custom_shop_retired as is_retired",
		],
		order_by="creation asc",
	)


def keep_out_of_the_erp_engine(rule, method=None):
	"""A rule the shop applies stays out of the ERP's own engine, whoever saves it, so it applies once; a change
	made on the rule itself passes the screen's own checks."""
	if rule.get(SHOP):
		rule.condition = NEVER
		validate(as_values(rule))


def get_a_gift_card_of(rule: str) -> str | None:
	"""A gift card hung from a discount at the desk: it is money, so the discount stays while it does."""
	marks = {"coupon_type": "Gift Card"}
	if frappe.get_meta("Coupon Code").has_field(TILL_FLAG):
		marks[TILL_FLAG] = 1
	found = frappe.get_all(
		"Coupon Code", filters={"pricing_rule": rule}, or_filters=marks, pluck="name", limit=1
	)
	return found[0] if found else None


def refuse_used_or_drop_codes(rule, method=None):
	if not rule.get(SHOP):
		return
	if frappe.db.exists("Commera Discount Use", {"discount": rule.name}):
		frappe.throw(_("Orders used this discount, so it is kept for their records. Switch it off instead."))
	if card := get_a_gift_card_of(rule.name):
		raise_link_exists_exception(rule, "Coupon Code", card)
	for coupon in get_codes([rule.name], or_retired=True):
		frappe.delete_doc("Coupon Code", coupon.name, ignore_permissions=True)
	release_open_carts(rule)


def release_open_carts(rule):
	"""A cart still being shopped is priced again without the discount, so its lines stop naming the rule."""
	carts = set()
	for doctype, filters, column in (
		("Quotation Item", {"custom_discount": rule.name}, "parent"),
		("Pricing Rule Detail", {"pricing_rule": rule.name, "parenttype": "Quotation"}, "parent"),
		("Quotation", {"custom_shipping_discount_id": rule.name}, "name"),
		# A discount on the whole order names its rule nowhere but in what the cart was given.
		("Quotation", {ALLOCATIONS_FIELD: ("like", f'%"discount": {json.dumps(rule.name)}%')}, "name"),
	):
		carts.update(frappe.get_all(doctype, filters={**filters, "docstatus": 0}, pluck=column))
	if not carts:
		return
	from commera.discounts.selection import clear_automatic_discounts_cache  # selection imports this module

	rule.db_set("disable", 1)
	clear_automatic_discounts_cache()
	# A quote typed at the desk keeps naming its rule, and the ERP keeps the rule for it.
	shop_carts = {"name": ("in", list(carts)), "order_type": "Shopping Cart"}
	for name in frappe.get_all("Quotation", filters=shop_carts, pluck="name"):
		price_cart_again(name)


def price_cart_again(name: str):
	cart = frappe.get_doc("Quotation", name)
	cart.flags.ignore_permissions = True
	cart.save()


def mirror_codes(rule, method=None):
	"""A change of the discount's dates, customer or uses reaches its codes, where the till and the ERP read them."""
	before = rule.get_doc_before_save()
	# A new discount has no code yet, and an ERP rule taken over leaves its codes their own terms.
	if not (before and before.get(SHOP) and rule.get(SHOP)):
		return
	old = code_terms(before)
	changed = {
		key: value for key, value in code_terms(rule).items() if str(value or "") != str(old[key] or "")
	}
	# One count for the shop, the till and the desk: the code's own number of uses. Left as it was, it is not written: a code
	# of the former shop has its own, for a single use, which its rule never said.
	limit = shop_field("usage_limit")
	uses = {"maximum_use": cint(rule.get(limit))} if cint(rule.get(limit)) != cint(before.get(limit)) else {}
	for coupon in get_codes([rule.name], or_retired=True) if changed or uses else ():
		# A code that was replaced has run out, and takes the dates of its discount when it is put back (neo_codes.put_back).
		terms = {} if coupon.is_retired else changed
		if values := terms if coupon.is_generated else {**terms, **uses}:
			frappe.db.set_value("Coupon Code", coupon.name, values)
