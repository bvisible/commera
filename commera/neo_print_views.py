# //// Neoffice — added file (no upstream equivalent)
"""What the printed invoice says of the money received, and of who is billed."""

import json

from frappe import _
from frappe.utils import cint, flt

from commera.account_papers import CENT, read_refunded_notes
from commera.checkout.recipients import describe_recipient, is_same
from commera.commera_b2b.offline import get_method_name
from commera.orders.neo_payments import read_credited_whole, read_note_journals


# A PDF takes its margins from the last `.print-format` rule of the page, and a site's print style may set them to 0 (ours does:
# the ERP's own formats bring theirs). Upstream's papers only say theirs to a browser (`@page`): their PDFs came out cut at both
# sides. This page says them again, after the site's style, then draws the paper.
def keep_margins(template: str) -> dict:
	return {"template": "commera/templates/print/neo_margins.html", "paper": template}


def name_method(sales_order) -> str | None:
	"""How the order was paid, as its buyer read it on the checkout."""
	return get_method_name(sales_order.custom_ecommerce_payment_mode, sales_order) if sales_order else None


# One address for both carries the name typed for the delivery, and the invoice is the customer's.
def bill_the_customer(addresses: dict, doc) -> dict:
	customer, address = doc.get("customer_name"), addresses["billing"] or addresses["shipping"]
	if doc.get("customer_address") not in (None, "", doc.get("shipping_address_name")):
		return addresses  # a billing address of its own keeps the name typed for it
	if not address or not customer or is_same(address["name"], customer):
		return addresses
	return {**addresses, "billing": {**address, "name": customer}}


def get_delivery_phone(delivery_note) -> str | None:
	"""The phone typed beside the name the parcel is for: it was printed with the buyer's."""
	return describe_recipient(delivery_note)["recipient_phone"] or delivery_note.contact_mobile


# Upstream says « Paid in full » and « refunded » of any balance at zero: a credit note taken off an unpaid
# invoice brings both to zero, and no money moved either way.
def say_settled(invoice) -> str:
	if read_credited_whole([invoice]):
		return _("Credited in full", context="Invoice")
	return _("Paid in full", context="State of an order")


# A journal can set the credit against another invoice than the one it corrects.
def read_invoices_taken_off(credit_note) -> list[str]:
	name = credit_note.name
	if cint(credit_note.docstatus) != 1 or -flt(credit_note.outstanding_amount) > CENT:
		return []
	if read_refunded_notes([name]):
		return []
	invoices = set().union(*read_note_journals([name]).get(name, []))
	if not cint(credit_note.update_outstanding_for_self) and credit_note.return_against:
		invoices.add(credit_note.return_against)
	return sorted(invoices)


# See get_rate_buckets: the rates of each tax row on Frappe 15, in the document's currency.
def add_legacy_rate_buckets(invoice, buckets: dict) -> None:
	net_by_item: dict[str, float] = {}
	for item in invoice.get("items") or []:
		key = item.get("item_code") or item.get("item_name")
		net_by_item[key] = net_by_item.get(key, 0.0) + flt(item.get("net_amount"))
	for row in invoice.get("taxes") or []:
		try:
			details = json.loads(row.get("item_wise_tax_detail") or "{}")
		except ValueError:
			continue
		for key, detail in details.items():
			if key not in net_by_item or not isinstance(detail, list | tuple) or len(detail) < 2:
				continue
			bucket = buckets.setdefault(row.name, {}).setdefault(
				flt(detail[0]), {"amount": 0.0, "taxable_value": 0.0}
			)
			bucket["amount"] += flt(detail[1])
			bucket["taxable_value"] += net_by_item[key]
