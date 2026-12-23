# //// Neoffice — added file (no upstream equivalent)
"""The PDF of a quote for whoever its access lets in: the ERP's own print of it, the one its seller would send."""

import frappe
from frappe import _
from frappe.utils import cint

FALLBACK = "wkhtmltopdf"


def get_quote_pdf(quotation) -> bytes:
	"""The caller has checked who asks (quote_access.py): the ERP's print rights know no visitor with a link."""
	if cint(quotation.docstatus) != 1:
		frappe.throw(_("This quote is not ready yet."))
	print_format = frappe.get_meta("Quotation").default_print_format or "Standard"
	before, request = frappe.local.flags.ignore_print_permissions, frappe.local.form_dict
	frappe.local.flags.ignore_print_permissions = True
	# The ERP's print reads its settings and its generator in the request: the address of a link chooses neither.
	frappe.local.form_dict = frappe._dict()
	try:
		return print_with(get_generators(print_format), quotation, print_format)
	finally:
		frappe.local.flags.ignore_print_permissions = before
		frappe.local.form_dict = request


def print_with(generators: list[str], quotation, print_format: str) -> bytes:
	"""A site whose browser does not start still hands the PDF over, drawn by the other generator."""
	for generator in generators:
		try:
			return frappe.get_print(
				"Quotation",
				quotation.name,
				print_format,
				doc=quotation,
				as_pdf=True,
				pdf_generator=generator,
			)
		except Exception:
			if generator == generators[-1]:
				raise
			frappe.log_error(title=f"Quote PDF: {generator} failed", message=frappe.get_traceback())


def get_generators(print_format: str) -> list[str]:
	"""The one the print format was made for, then the one every site has."""
	chosen = None
	if print_format != "Standard" and frappe.get_meta("Print Format").has_field("pdf_generator"):
		chosen = frappe.get_cached_value("Print Format", print_format, "pdf_generator")
	return [chosen, FALLBACK] if chosen and chosen != FALLBACK else [FALLBACK]
