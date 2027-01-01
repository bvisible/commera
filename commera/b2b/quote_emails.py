# //// Neoffice — added file (no upstream equivalent): upstream writes to the buyer once, when their quote is ready.
"""What the shop writes about a quote: the copy of the request, and the quote ready to accept (notifications.py)."""

import frappe
from frappe import _
from frappe.translate import print_language
from frappe.utils import cint, cstr, flt, formatdate

from commera import shop
from commera.b2b.quote_access import get_quote_link
from commera.b2b.quote_settings import get_announced_answer, get_new_valid_till
from commera.checkout.charges import get_charge_amount
from commera.localization.formatter import email_money
from commera.webshop_catalog.quantities import describe_unit

REQUESTED_EMAIL = "quote_requested"


def send_requested(quotation) -> None:
	from commera.emails.notifications import is_customer_email_enabled, send_customer_email

	if not quotation.contact_email or not is_customer_email_enabled(REQUESTED_EMAIL):
		return
	with print_language(quotation.language):
		send_customer_email(
			REQUESTED_EMAIL,
			[quotation.contact_email],
			get_requested_args(quotation),
			reference=quotation,
			language=quotation.language,
		)


def get_requested_args(quotation) -> dict:
	args = get_common_args(quotation)
	by_visitor = quotation.owner == "Guest"
	# The merchant has not answered: only a signed-in buyer has a page to follow it on.
	args["quote_url"] = None if by_visitor else get_quote_link(quotation, with_key=False)
	args["answer_time"] = get_announced_answer()
	# Nobody proved that a visitor's address is theirs: the shop sends no words of theirs to it.
	args["note"] = "" if by_visitor else cstr(quotation.get("commera_b2b_buyer_note"))
	return args


def get_ready_args(quotation) -> dict:
	"""« Your quote is ready »: its lines, its total, the merchant's word, and the link that opens and pays it."""
	from commera.b2b.quotes import get_quote_cod_fee

	args = get_common_args(quotation)
	args["quote"]["cod_fee"] = get_quote_cod_fee(quotation)
	args["quote_url"] = get_quote_link(quotation)
	args["merchant_note"] = cstr(quotation.get("commera_b2b_merchant_note"))
	return args


def get_common_args(quotation) -> dict:
	from commera.b2b.quotes import quote_display_id
	from commera.emails.notifications import get_brand_context, get_order_totals
	from commera.storefront.access import get_store_name

	items = get_lines(quotation)
	total = get_charge_amount(quotation)
	display_id = quote_display_id(quotation.name)
	return {
		"brand": get_brand_context(
			quotation.company, origin=shop.get_origin(quotation.get(shop.STAMP_FIELD))
		),
		"store_name": get_store_name(),
		"first_name": (quotation.contact_display or quotation.customer_name or "").split(" ")[0],
		"quote_id": display_id,
		"quote": {
			"display_id": display_id,
			"total": total,
			"currency": quotation.currency,
			"valid_till": formatdate(quotation.valid_till) if quotation.valid_till else "",
		},
		"order": {
			"name": quotation.name,
			"currency": quotation.currency,
			"line_items": items,
			"totals": get_order_totals(quotation, items, total),
		},
	}


def get_lines(quotation) -> list[dict]:
	"""An order's lines, with the unit price a quote is about: twelve at CHF 21.00. Before the answer, what is asked at
	a price nobody was shown is « On request »."""
	from commera.emails.notifications import get_order_items
	from commera.guest_gates import hides_prices

	hidden = not cint(quotation.docstatus) and hides_prices()
	lines = get_order_items(quotation)
	for line, row in zip(lines, quotation.items, strict=True):
		if hidden or flt(row.rate) <= 0:
			line.update({"amount": 0.0, "was_amount": None, "amount_text": _("On request")})
		else:
			line["unit_text"] = f"{flt(row.qty):g} \u00d7 {email_money(row.rate, quotation.currency)}"
			if sold_by := describe_unit(row.qty, row.uom):
				line["unit_text"] += f" {sold_by['price']}"
	return lines


# The merchant's preview (Settings, E-mails)


def get_sample_args(brand: dict) -> dict:
	line = {
		"item_code": "SAMPLE-ITEM",
		"item_name": _("Sample product"),
		"variant": None,
		"qty": "12",
		"amount": 252.0,
		"was_amount": 288.0,
		"image": None,
	}
	currency = frappe.db.get_default("currency") or "CHF"
	totals = {"subtotal": 252.0, "discounts": [], "charges": [], "included_taxes": [], "total": 252.0}
	return {
		"brand": brand,
		"store_name": brand["name"],
		"first_name": frappe.db.get_value("User", frappe.session.user, "first_name") or "",
		"quote_id": "2026-00001",
		"quote_url": shop.get_url("/account/quotes", None),
		"answer_time": get_announced_answer(),
		"note": "",
		"merchant_note": _("Volume pricing applied."),
		"quote": {
			"display_id": "2026-00001",
			"total": 252.0,
			"currency": currency,
			"valid_till": formatdate(get_new_valid_till()),
		},
		"order": {
			"name": "2026-00001",
			"currency": currency,
			"line_items": [{**line, "unit_text": f"12 \u00d7 {email_money(21, currency)}"}],
			"totals": totals,
		},
	}
