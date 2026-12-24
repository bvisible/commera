# //// Neoffice — added file (no upstream equivalent). A reseller's brand and margins, as they are kept.
"""A reseller's brand and margins, one record a customer. Only the customer's own account writes it, through the storefront API;
the merchant's screens never read it: a margin is between the reseller and their customers."""

import frappe

from commera.commera_b2b.reseller_catalogues import PROFILE, brand, choice, logo, margins
from commera.commera_b2b.reseller_catalogues.refusals import Refused

SUGGESTED_PERCENT = 60.0
DEFAULTS = {"margin_percent": SUGGESTED_PERCENT, "rounding": "0.05", "with_vat": 1}
MARGIN_TABLE = "Commera Reseller Markup"


def read(customer: str) -> frappe._dict:
	"""The profile with what the pages and the files need; the defaults while nothing was saved."""
	fields = ["name", "brand_saved", "margins_saved", "logo", *DEFAULTS, *brand.FIELDS]
	profile = frappe.db.get_value(PROFILE, {"customer": customer}, fields, as_dict=True) or frappe._dict()
	if not profile.margins_saved:
		profile.update(DEFAULTS)
	for field, colour in brand.DEFAULT_COLOURS.items():
		profile[field] = profile.get(field) or colour
	profile.margins = (
		frappe.get_all(
			MARGIN_TABLE,
			filters={"parenttype": PROFILE, "parent": profile.name},
			fields=["kind", "target", "percent"],
			order_by="idx asc",
		)
		if profile.name
		else []
	)
	return profile


def open_for_change(customer: str):
	frappe.db.get_value("Customer", customer, "name", for_update=True)  # two first saves make one profile
	if name := frappe.db.get_value(PROFILE, {"customer": customer}, "name", for_update=True):
		doc = frappe.get_doc(PROFILE, name)
	else:
		doc = frappe.new_doc(PROFILE, customer=customer)
	doc.flags.ignore_permissions = True
	# a margin on something since deleted must not stop the brand from being saved
	doc.flags.ignore_links = True
	return doc


def save_brand(customer: str, values: dict, new_logo: str | None = None, remove_logo: bool = False) -> None:
	"""`new_logo`: the data address of a picture. Without it, and unless it is taken off, the logo stays."""
	clean = brand.clean_brand(values)
	picture = logo.read_upload(new_logo) if new_logo else None
	doc = open_for_change(customer)
	doc.update(clean)
	if picture or remove_logo:
		doc.logo = picture
	doc.brand_saved = 1
	doc.save()


def save_margins(customer: str, percent, rounding, with_vat: bool, rules) -> None:
	clean = clean_margins(percent, rounding, with_vat, rules)
	if gone := choice.find_unknown(clean.margins):
		raise Refused("unknown_target", field=choice.name_target(gone))
	doc = open_for_change(customer)
	doc.update({key: clean[key] for key in DEFAULTS})
	doc.set("margins", clean.margins)
	doc.margins_saved = 1
	doc.save()


def clean_margins(percent, rounding, with_vat, rules) -> frappe._dict:
	"""What a browser sends, checked: also what the page prices while it is being typed, saved or not."""
	try:
		percent = float(margins.clean_percent(percent))
	except ValueError:
		raise Refused("bad_percent") from None
	if rounding not in margins.ROUNDINGS:
		raise Refused("bad_rounding")
	try:
		rules = margins.clean_rules(rules)
	except margins.MarginRefused as refusal:
		codes = {"too_many": "too_many_margins", "bad_percent": "bad_percent", "twice": "twice"}
		raise Refused(codes.get(refusal.reason, "unreadable"), margins.MAX_RULES) from None
	return frappe._dict(
		margin_percent=percent, rounding=rounding, with_vat=int(bool(with_vat)), margins=rules
	)
