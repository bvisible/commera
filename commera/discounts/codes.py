import secrets

import frappe
from frappe import _

# //// Neoffice — dates of a switched-off discount's codes
from frappe.utils.data import cint, cstr

from commera.discounts import neo_codes  # //// Neoffice
from commera.plugins.hooks import get_handlers, handle_hook_error

MAX_GENERATED_CODES = 5000
MAX_CODES_IN_REQUEST = 200
# Leaves room for the 8 random characters within a code's 64.
MAX_PREFIX_LENGTH = 56
# No 0/O or 1/I: a code read off a receipt must not be mistyped.
CODE_ALPHABET = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"


def normalize_code(code: str | None) -> str:
	return cstr(code).strip().upper()


def get_code_owner(code: str) -> str | None:
	"""The discount a code belongs to, even a retired one that past orders still name."""
	# //// Neoffice — a shop code is ERPNext's Coupon Code, not a row of upstream's doctype.
	return neo_codes.get_code_rule(code, or_retired=True)


def get_code_discount(code: str) -> str | None:
	"""The discount a shopper gets by entering this code now."""
	return neo_codes.get_code_rule(code)  # //// Neoffice — see above


def add_code(discount: str, code: str, is_generated: bool = False) -> str:
	# //// Neoffice — a shop code is ERPNext's Coupon Code, not a row of upstream's doctype.
	code = normalize_code(code)
	neo_codes.validate_code_shape(code)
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
			**neo_codes.code_terms(rule),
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
