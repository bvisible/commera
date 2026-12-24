# //// Neoffice — added file (no upstream equivalent): the quote of any buyer, with an account or by its e-mail's link.
"""Ask for a quote, open it by its link, accept it, give an address (paying and declining: wholesale.py). Open to a
visitor: what a method reads or writes follows the quote's access (b2b/quote_access.py), never its name alone."""

import frappe
from frappe.rate_limiter import rate_limit

from commera.b2b import quote_acceptance, quote_print, quote_requests
from commera.b2b.neo_quotes import lock_buyer_quote
from commera.b2b.quotes import format_quote_detail, load_buyer_quote


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=20, seconds=3600)
def request_quote(
	contact: dict | str,
	lines: list | str | None = None,
	note: str | None = None,
	needed_by: str | None = None,
	po_no: str | None = None,
	source: str | None = None,
	token: str = "",
	elapsed: str = "",
	captcha: str = "",
) -> dict:  # permission-check: ok a request anybody may send, behind the guard of the open forms
	"""The page « Ask for a quote ». `lines` None: the browser's cart. The file comes as the request's `file` part;
	`token`, `elapsed` and `captcha` from the guard of a visitor's form (guest_form.js)."""
	return quote_requests.submit_request(
		frappe.parse_json(contact) or {},
		lines=frappe.parse_json(lines) if lines else None,
		note=note,
		needed_by=needed_by,
		po_no=po_no,
		source=source,
		attachment=read_file(),
		proof={"token": token, "elapsed": elapsed, "captcha": captcha},
	)


def read_file() -> tuple[str, bytes] | None:
	sent = frappe.request.files.get("file") if frappe.request else None
	if not sent or not sent.filename:
		return None
	# One byte more than allowed is enough to refuse it: the rest is not read into memory.
	return sent.filename, sent.stream.read(quote_requests.MAX_FILE_BYTES + 1)


@frappe.whitelist(allow_guest=True, methods=["GET", "POST"])
@rate_limit(limit=300, seconds=3600)
def get_quote(
	quote_name: str, key: str | None = None
) -> dict:  # permission-check: ok the quote's own customer, or the key of its email (load_buyer_quote)
	quotation, _customer = load_buyer_quote(quote_name, key=key)
	return format_quote_detail(quotation, for_buyer=True)


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=60, seconds=3600)
def accept_quote(
	quote_name: str, key: str | None = None
) -> dict:  # permission-check: ok the quote's own customer, or the key of its email (load_buyer_quote)
	quotation, customer = load_buyer_quote(quote_name, for_update=True, key=key)
	quote_acceptance.accept(quotation, customer)
	return format_quote_detail(quotation, for_buyer=True)


@frappe.whitelist(allow_guest=True, methods=["POST"])
@rate_limit(limit=60, seconds=3600)
def set_quote_address(
	quote_name: str,
	address: dict | str | None = None,
	billing_address: dict | str | None = None,
	key: str | None = None,
	saved_address: str | None = None,
) -> dict:  # permission-check: ok the quote's own customer, or the key of its email (load_buyer_quote)
	"""Typed (`address`, and `billing_address` when it is another), or one of the buyer's account (`saved_address`). One the
	quote was not made for comes back as `checkout.asked_address`: the shop is asked for a quote that is."""
	quotation, customer = lock_buyer_quote(quote_name, key)
	if saved_address:
		quote_acceptance.set_saved_address(quotation, customer, saved_address)
	else:
		quote_acceptance.set_address(
			quotation, customer, frappe.parse_json(address) or {}, frappe.parse_json(billing_address) or None
		)
	return format_quote_detail(quotation, for_buyer=True)


@frappe.whitelist(allow_guest=True, methods=["GET"])
@rate_limit(limit=30, seconds=3600)
def download_quote(
	quote_name: str, key: str | None = None
) -> None:  # permission-check: ok the quote's own customer, or the key of its email (load_buyer_quote)
	quotation, _customer = load_buyer_quote(quote_name, key=key)
	pdf = quote_print.get_quote_pdf(quotation)
	frappe.local.response.filename = f"{quotation.name.replace('/', '-')}.pdf"
	frappe.local.response.filecontent = pdf
	frappe.local.response.type = "pdf"
