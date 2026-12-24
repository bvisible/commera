# //// Neoffice — added file (no upstream equivalent). The fields of the shop's gift cards.
"""Commera's own fields, never the webshop's: its hooks then act on no order of Commera.

The balance of a card, `Coupon Code.gift_card_amount`, is shared with the till and the webshop: it is made only
when no app made it yet, and never removed, a balance is money owed.
"""

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_field

MODULE = "Commera Loyalty"


def card_field(fieldname: str, label: str, insert_after: str, **extra) -> dict:
	return {
		"fieldname": fieldname,
		"label": label,
		"insert_after": insert_after,
		"module": MODULE,
		"no_copy": 1,
		"print_hide": 1,
		"read_only": 1,
		**extra,
	}


def document_fields(insert_after: str) -> list[dict]:
	# Copied from the cart to its order and kept by an amendment; a desk duplicate drops them (orders.py).
	fields = [
		card_field("custom_gift_card", "Gift Card", insert_after, fieldtype="Link", options="Coupon Code"),
		card_field("custom_gift_card_amount", "Paid By Gift Card", "custom_gift_card", fieldtype="Currency"),
		card_field(
			"custom_gift_card_discount",
			"Gift Card In The Discount",
			"custom_gift_card_amount",
			fieldtype="Currency",
			hidden=1,
		),
	]
	return [{**field, "no_copy": 0} for field in fields]


def points_fields(insert_after: str) -> list[dict]:
	# Copied from the cart to its order (points_orders.py); ERPNext's own loyalty fields stay ERPNext's.
	fields = [
		card_field("custom_loyalty_points", "Shop Loyalty Points", insert_after, fieldtype="Int"),
		card_field(
			"custom_loyalty_amount", "Paid With Shop Points", "custom_loyalty_points", fieldtype="Currency"
		),
	]
	return [{**field, "no_copy": 0} for field in fields]


CUSTOM_FIELDS = {
	# The cards the shop sold: by which invoice line, for how much, and what took them back (sales.py). Then those
	# the merchant gave or brought in from a file, why, and one he switched off with the date it had (cards.py).
	"Coupon Code": [
		card_field(
			"custom_commera_invoice", "Sold By Invoice", "used", fieldtype="Link", options="Sales Invoice"
		),
		card_field(
			"custom_commera_invoice_row", "Invoice Row", "custom_commera_invoice", fieldtype="Data", hidden=1
		),
		card_field("custom_commera_value", "Sold For", "custom_commera_invoice_row", fieldtype="Currency"),
		card_field("custom_commera_voided_by", "Voided By", "custom_commera_value", fieldtype="Data"),
		card_field(
			"custom_commera_source",
			"Made By The Shop",
			"custom_commera_voided_by",
			fieldtype="Select",
			options="\nGiven\nImported",
		),
		card_field("custom_commera_reason", "Given Because", "custom_commera_source", fieldtype="Small Text"),
		card_field("custom_commera_disabled", "Switched Off", "custom_commera_reason", fieldtype="Check"),
		card_field(
			"custom_commera_date_before",
			"Valid Until Before",
			"custom_commera_disabled",
			fieldtype="Date",
			hidden=1,
		),
	],
	"Commera Cart": [
		card_field(
			"custom_gift_card", "Gift Card", "discount_codes", fieldtype="Link", options="Coupon Code"
		),
		card_field("custom_loyalty_points", "Loyalty Points", "custom_gift_card", fieldtype="Int"),
	],
	"Quotation": [*document_fields("discount_amount"), *points_fields("custom_gift_card_discount")],
	"Sales Order": [
		*document_fields("discount_amount"),
		*points_fields("custom_gift_card_discount"),
		card_field(
			"custom_gift_card_journal",
			"Gift Card Journal Entry",
			"custom_gift_card_discount",
			fieldtype="Link",
			options="Journal Entry",
		),
	],
	# What a credit note gave back of the points and the card, booked beside it (returns.py).
	"Journal Entry": [
		card_field(
			"custom_commera_credit_note",
			"Gives Back For Credit Note",
			"user_remark",
			fieldtype="Link",
			options="Sales Invoice",
			search_index=1,
		),
	],
}
PROPERTY_SETTERS = []


def ensure_balance_field():
	if frappe.get_meta("Coupon Code").has_field("gift_card_amount"):
		return
	create_custom_field(
		"Coupon Code",
		{
			"fieldname": "gift_card_amount",
			"label": "Gift Card Balance",
			"fieldtype": "Currency",
			"insert_after": "used",
		},
	)
