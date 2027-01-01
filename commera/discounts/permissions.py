# //// Neoffice — added file (no upstream equivalent). A shop discount is the ERP's Pricing Rule and Coupon Code:
# //// the shop's administrator reaches the shop's own, neither the ERP's other rules nor its gift cards.
import frappe

from commera.discounts import records
from commera.platform.roles import COMMERA_ADMIN


def only_the_shop_role(doctype: str, user: str | None) -> bool:
	"""Whether Commera Admin is the only role that opens this doctype to the user."""
	user = user or frappe.session.user
	roles = set(frappe.get_roles(user))
	if user == "Administrator" or COMMERA_ADMIN not in roles:
		return False
	opening = {row.role for row in frappe.get_meta(doctype).permissions if row.read and not row.permlevel}
	return not roles & (opening - {COMMERA_ADMIN})


# A hook that has no objection answers True: Frappe 15 reads None as "no opinion", Frappe 16 reads it as a refusal.
def has_rule_permission(doc, ptype=None, user=None, debug=False):
	if not only_the_shop_role("Pricing Rule", user):
		return True
	# What is stored counts too: an ERP rule is not taken over by ticking the shop's box.
	stored = frappe.db.get_value("Pricing Rule", doc.name, records.SHOP) if doc.name else None
	return bool(doc.get(records.SHOP) and stored != 0)


# Commera Admin holds no right on Coupon Code any more (roles.ADMIN_PERMISSIONS). This guards the gift cards on a site
# that still gives it: its code is updated before its patches run, and a right can be given back at the desk.
def has_code_permission(doc, ptype=None, user=None, debug=False):
	if not only_the_shop_role("Coupon Code", user):
		return True
	# A gift card is money, whatever rule it hangs from.
	fields = ["coupon_type", "pricing_rule"]
	if frappe.get_meta("Coupon Code").has_field("pos_next_gift_card"):
		fields.append("pos_next_gift_card")
	stored = frappe.db.get_value("Coupon Code", doc.name, fields, as_dict=True) if doc.name else None
	for coupon in filter(None, (doc, stored)):
		if coupon.get("coupon_type") == "Gift Card" or coupon.get("pos_next_gift_card"):
			return False
		if not records.is_shop_rule(coupon.get("pricing_rule")):
			return False
	return True


def get_rule_conditions(user=None) -> str:
	if not only_the_shop_role("Pricing Rule", user):
		return ""
	return f"`tabPricing Rule`.`{records.SHOP}` = 1"


def get_code_conditions(user=None) -> str:
	if not only_the_shop_role("Coupon Code", user):
		return ""
	return (
		"`tabCoupon Code`.`coupon_type` != 'Gift Card' and `tabCoupon Code`.`pricing_rule` in "
		f"(select `name` from `tabPricing Rule` where `{records.SHOP}` = 1)"
	)
