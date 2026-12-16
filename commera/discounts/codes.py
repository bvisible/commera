import secrets

import frappe
from frappe import _

# //// Neoffice — dates of a switched-off discount's codes
from frappe.utils.data import add_days, cint, cstr, today

from commera.plugin_events import get_handlers, handle_hook_error

MAX_GENERATED_CODES = 5000
MAX_CODES_IN_REQUEST = 200
# Leaves room for the 8 random characters within a code's 64.
MAX_PREFIX_LENGTH = 56
# //// Neoffice — a shop code is ERPNext's Coupon Code, not a row of upstream's doctype.
MAX_CODE_LENGTH = 64
# No 0/O or 1/I: a code read off a receipt must not be mistyped.
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def normalize_code(code: str | None) -> str:
	return cstr(code).strip().upper()


# //// Neoffice — a shop code is an ERP Coupon Code on a Pricing Rule the shop applies (discounts/records.py).
def get_coupon(code: str, fields: list[str] | None = None, for_update: bool = False) -> frappe._dict | None:
	fields = fields or [
		"name",
		"pricing_rule",
		"used",
		"maximum_use",
		"valid_from",
		"valid_upto",
		"customer",
		"custom_shop_generated",
	]
	return frappe.db.get_value(
		"Coupon Code", {"coupon_code": normalize_code(code)}, fields, as_dict=True, for_update=for_update
	)


def validate_code_shape(code: str):
	if not code or len(code) > MAX_CODE_LENGTH or any(char.isspace() for char in code):
		frappe.throw(_("A code needs 1 to {0} characters and no spaces.").format(MAX_CODE_LENGTH))
	# Frappe refuses them in a record's name, with a message no shop owner can read.
	# //// Neoffice — a character a record's name cannot hold
	if "<" in code or ">" in code:
		frappe.throw(_("A code cannot contain < or >."))


def code_terms(rule) -> dict:
	"""What the till and the ERP read on a code itself: the discount's dates and its one customer."""
	return {
		"valid_from": rule.valid_from or None,
		# Neither looks at the rule's "Disable": the code of a switched-off discount has run out.
		"valid_upto": add_days(today(), -1) if cint(rule.disable) else rule.valid_upto or None,
		"customer": rule.customer if rule.applicable_for == "Customer" else None,
	}


# //// Neoffice — a Coupon Code of a shop rule keeps the shop's shape, whoever writes it (screen or desk).
def keep_shop_coupon(coupon, method=None):
	previous = coupon.get_doc_before_save()
	if previous and cint(coupon.used) and coupon.pricing_rule != previous.pricing_rule:
		if frappe.get_cached_value("Pricing Rule", previous.pricing_rule, "custom_applied_by_shop"):
			frappe.throw(_("{0} has been used, so it stays with its discount.").format(coupon.coupon_code))
	rule = coupon.pricing_rule and frappe.db.get_value(
		"Pricing Rule", coupon.pricing_rule, ["custom_applied_by_shop", "custom_shop_method"], as_dict=True
	)
	if not rule or not rule.custom_applied_by_shop:
		return
	coupon.coupon_code = normalize_code(coupon.coupon_code)
	validate_code_shape(coupon.coupon_code)
	if rule.custom_shop_method != "Code":
		frappe.throw(_("Only a code discount takes codes."))


def get_code_discount(code: str) -> str | None:
	# //// Neoffice — a shop code is ERPNext's Coupon Code, not a row of upstream's doctype.
	rule = frappe.db.get_value("Coupon Code", {"coupon_code": normalize_code(code)}, "pricing_rule")
	return rule if rule and frappe.get_cached_value("Pricing Rule", rule, "custom_applied_by_shop") else None


def add_code(discount: str, code: str, is_generated: bool = False) -> str:
	# //// Neoffice — a shop code is ERPNext's Coupon Code, not a row of upstream's doctype.
	code = normalize_code(code)
	validate_code_shape(code)
	if frappe.db.exists("Coupon Code", {"coupon_code": code}) or frappe.db.exists("Coupon Code", code):
		frappe.throw(_("The code {0} is already in use.").format(code), frappe.DuplicateEntryError)
	# //// Neoffice — the code takes its discount's terms
	rule = frappe.db.get_value(
		"Pricing Rule",
		discount,
		[
			"custom_applied_by_shop",
			"custom_shop_method",
			"custom_shop_usage_limit",
			# //// Neoffice — what a new code takes from its discount
			"disable",
			"valid_from",
			"valid_upto",
			"applicable_for",
			"customer",
		],
		as_dict=True,
	)
	if not rule or not rule.custom_applied_by_shop or rule.custom_shop_method != "Code":
		frappe.throw(_("Only a code discount takes codes."))
	coupon = frappe.get_doc(
		{
			"doctype": "Coupon Code",
			"coupon_name": code,
			"coupon_code": code,
			"coupon_type": "Promotional",
			"pricing_rule": discount,
			"maximum_use": 1 if is_generated else cint(rule.custom_shop_usage_limit),
			"custom_shop_generated": cint(is_generated),
			# //// Neoffice — dates and customer, read by the till on the code
			**code_terms(rule),
		}
	)
	# //// Neoffice — a shop code is ERPNext's Coupon Code, not a row of upstream's doctype.
	# The ERP refuses a code on a rule switched off; a discount still being prepared gets its codes too.
	coupon.flags.ignore_validate = True
	coupon.insert(ignore_permissions=True)
	return code


def validate_code_count(count: int, prefix: str = ""):
	if not 0 < cint(count) <= MAX_GENERATED_CODES:
		frappe.throw(_("Generate between 1 and {0} codes at a time.").format(MAX_GENERATED_CODES))
	if len(normalize_code(prefix)) > MAX_PREFIX_LENGTH:
		frappe.throw(_("A code prefix holds at most {0} characters.").format(MAX_PREFIX_LENGTH))


def generate_codes(discount: str, count: int, prefix: str = "") -> list[str]:
	validate_code_count(count, prefix)
	count, prefix = cint(count), normalize_code(prefix)
	codes = []
	while len(codes) < count:
		batch = {
			prefix + "".join(secrets.choice(CODE_ALPHABET) for _index in range(8))
			for _row in range(count - len(codes))
		}
		taken = set(
			# //// Neoffice — a shop code is ERPNext's Coupon Code, not a row of upstream's doctype.
			frappe.get_all("Coupon Code", filters={"coupon_code": ["in", list(batch)]}, pluck="coupon_code")
		)
		codes += [add_code(discount, code, is_generated=True) for code in batch - taken]
	return codes


def enqueue_codes(discount: str, count: int, prefix: str = "") -> int:
	"""Returns how many were made now; a large batch is made by a background job instead."""
	validate_code_count(count, prefix)
	if cint(count) <= MAX_CODES_IN_REQUEST:
		return len(generate_codes(discount, count, prefix))
	frappe.enqueue(
		generate_codes,
		queue="long",
		enqueue_after_commit=True,
		discount=discount,
		count=cint(count),
		prefix=prefix,
	)
	return 0


def get_discount_code_refusal(quotation, code: str) -> str | None:
	for handler in get_handlers("commera_hooks", "validate_discount_code"):
		reason = None
		with handle_hook_error(
			"validate_discount_code", handler, quotation, bool(quotation.flags.strict_plugin_fees)
		):
			reason = frappe.get_attr(handler)(quotation, code)
			if reason and not isinstance(reason, str):
				raise TypeError(
					f'commera_hooks["validate_discount_code"] must return a str or None, got {reason!r}'
				)
		if reason:
			return reason
	return None
