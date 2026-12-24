from dataclasses import dataclass

import frappe
from frappe import _

# //// Neoffice — discounts and codes are read from ERPNext's records.
from frappe.utils.data import cstr, flt, getdate

from commera.discounts import records
from commera.discounts.cart_context import get_cart_context

# //// Neoffice — discounts and codes are read from ERPNext's records.
from commera.discounts.codes import get_code_discount, get_discount_code_refusal, normalize_code
from commera.discounts.neo_codes import get_coupon  # //// Neoffice
from commera.discounts.shop_discount import DiscountCodeError, ShopDiscount
from commera.discounts.usage import has_used_before, is_first_order

MAX_DISCOUNT_CODES = 5


def clear_automatic_discounts_cache(*_args, **_kwargs):
	from commera.storefront_cache import bump_discounts

	bump_discounts()


def get_automatic_discount_names() -> list[str]:
	from commera.storefront_cache import get_epoch_cached

	return get_epoch_cached(
		"automatic_discounts",
		(),
		("discounts",),
		lambda: frappe.get_all(
			# //// Neoffice — discounts and codes are read from ERPNext's records.
			"Pricing Rule",
			filters={"custom_applied_by_shop": 1, "disable": 0, "custom_shop_method": "Automatic"},
			pluck="name",
			order_by="creation",
		),
		ttl=300,
	)


@dataclass
class Selection:
	# //// Neoffice — discounts and codes are read from ERPNext's records.
	discount: ShopDiscount
	code: str | None = None


def get_discount_codes(doc) -> list[str]:
	fieldname = "discount_codes" if doc.doctype == "Commera Cart" else "custom_discount_codes"
	return [code for code in cstr(doc.get(fieldname)).splitlines() if code.strip()]


# //// Neoffice — discounts and codes are read from ERPNext's records.
def get_discount(name: str) -> ShopDiscount:
	return records.get(name)


def validate_new_discount_code(code: str, codes: list[str], active_codes: list[str] | None = None) -> str:
	# Only active_codes can refuse it for not combining.
	code = normalize_code(code)
	discount_name = get_code_discount(code)
	if not discount_name:
		frappe.throw(_("{0} is not a valid discount code.").format(code), DiscountCodeError)
	if code in codes:
		frappe.throw(_("{0} is already applied.").format(code), DiscountCodeError)
	if len(codes) >= MAX_DISCOUNT_CODES:
		frappe.throw(
			_("A cart holds at most {0} discount codes.").format(MAX_DISCOUNT_CODES), DiscountCodeError
		)

	# //// Neoffice — discounts and codes are read from ERPNext's records.
	if reason := get_coupon_refusal(code):
		frappe.throw(reason, DiscountCodeError)
	discount = get_discount(discount_name)
	discount.validate_usable()
	for applied_code in codes:
		applied_name = get_code_discount(applied_code)
		if applied_name == discount_name:
			frappe.throw(
				_("{0} gives the same discount as {1}, which is already applied.").format(code, applied_code),
				DiscountCodeError,
			)
		if active_codes is not None and applied_code not in active_codes:
			continue
		if applied_name and not discount.can_combine_with(get_discount(applied_name)):
			frappe.throw(_("{0} cannot be combined with {1}.").format(code, applied_code), DiscountCodeError)
	return code


def get_unusable_code_reason(doc, code: str) -> str | None:
	discount_name = get_code_discount(code)
	if not discount_name:
		return _("{0} is no longer a valid discount code.").format(code)
	# //// Neoffice — discounts and codes are read from ERPNext's records.
	if reason := get_coupon_refusal(code, doc):
		return reason
	discount = get_discount(discount_name)
	if reason := discount.get_unusable_reason():
		return reason
	if discount.once_per_customer and has_used_before(discount.name, get_cart_context(doc)):
		return _("You have already used {0}.").format(discount.title)
	return get_discount_code_refusal(doc, code)


# //// Neoffice — what the ERP's coupon itself says; without a document its holder is not looked at.
def get_coupon_refusal(code: str, doc=None) -> str | None:
	coupon = get_coupon(code)
	if not coupon:
		return None
	if coupon.custom_shop_generated and coupon.used:
		return _("{0} has already been used.").format(code)
	if coupon.valid_from and getdate(coupon.valid_from) > getdate():
		return _("{0} is not active yet.").format(code)
	# A switched-off discount's code carries a past date for the till; the discount itself says it is off.
	# //// Neoffice — see above
	past = coupon.valid_upto and getdate(coupon.valid_upto) < getdate()
	if past and not frappe.get_cached_value("Pricing Rule", coupon.pricing_rule, "disable"):
		return _("{0} has expired.").format(code)
	if doc is not None and coupon.customer and coupon.customer != get_cart_context(doc).customer:
		return _("{0} is kept for another customer.").format(code)
	return None


def get_candidates(doc) -> list[Selection]:
	if doc.flags.commera_discounts is not None:
		return [
			discount if isinstance(discount, Selection) else Selection(discount)
			for discount in doc.flags.commera_discounts
		]

	candidates = []
	for code in get_discount_codes(doc):
		discount_name = get_code_discount(code)
		# //// Neoffice — discounts and codes are read from ERPNext's records.
		if discount_name and not get_coupon_refusal(code, doc) and not get_discount_code_refusal(doc, code):
			candidates.append(Selection(get_discount(discount_name), code))
	automatic = get_automatic_discount_names()
	return candidates + [Selection(get_discount(name)) for name in automatic]


# //// Neoffice — discounts and codes are read from ERPNext's records.
def get_unmet_reason(discount: ShopDiscount, cart) -> str | None:
	if reason := discount.get_unmet_condition(cart):
		return reason
	# //// Neoffice — a first order and a use per customer cannot be told of a customer of passage (the till's, discounts/till.py).
	if cart.doc.flags.commera_anonymous and (
		discount.eligibility == "First Order" or discount.once_per_customer
	):
		return _("{0} needs a customer.").format(discount.title)
	is_first = cart.doc.flags.commera_first_order
	if discount.eligibility == "First Order" and not (
		is_first if is_first is not None else is_first_order(cart)
	):
		return _("{0} is for a first order only.").format(discount.title)
	if discount.once_per_customer and has_used_before(discount.name, cart):
		return _("You have already used {0}.").format(discount.title)
	return None
