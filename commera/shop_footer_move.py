# //// Neoffice — added file (no upstream equivalent)
"""What a shop typed for its own footer is copied once into the site's footer, which its pages now wear.
Only where the site has nothing yet; a value the site would refuse (not a phone number, a private file) stays behind."""

import re

import frappe
from frappe.utils import cint, strip_html_tags, validate_email_address, validate_phone_number

CONFIG = "Website Header Footer Config"
VARIANT = "Website Header Footer Variant"
SHOP_SETTINGS = "Commera Settings"
THEME_SETTINGS = "Commera Standard Settings"

#: the network fields of the theme and the site's field for each
NETWORKS = {
	"instagram_url": "instagram_url",
	"facebook_url": "facebook_url",
	"x_url": "twitter_url",
	"pinterest_url": "pinterest_url",
	"youtube_url": "youtube_url",
}
# the networks of the classic footer, kept in the shop's own settings, where the theme has not said better
SHOP_NETWORKS = {
	"facebook_url": "facebook_url",
	"twitter_url": "twitter_url",
	"instagram_url": "instagram_url",
}
CONTACT_FIELDS = ("business_phone", "business_email")
SHORT_TEXT = 140  # the length of a Data field
HOURS_LIMIT = 500
WEB_ADDRESS = re.compile(r"https?://[^\s\"'<>\\]+")


def footer_blocks_exist() -> bool:
	"""Whether the Builder installed here draws the blocks (contact, hours, payment methods) the move fills."""
	try:
		from builder.hf_utils.footer_details import public_image
	except ImportError:
		return False
	return bool(frappe.db.exists("DocType", CONFIG)) and frappe.get_meta(CONFIG).has_field(
		"footer_hours_text"
	)


def move_shop_footer_to_the_site() -> dict[str, dict[str, object]]:
	"""Fill what the site's footers lack with what the shop typed; return, by footer, what was written."""
	if not footer_blocks_exist():
		return {}
	wanted = what_the_shop_typed()
	if not wanted:
		return {}
	written = {}
	for doctype, name in footers():
		current = read(doctype, name)
		changes = {field: value for field, value in wanted.items() if not current.get(field)}
		if not changes:
			continue
		# the shop showed its contact and its networks: they stay shown
		if any(field in changes for field in CONTACT_FIELDS) and not cint(current.get("show_footer_contact")):
			changes["show_footer_contact"] = 1
		if any(field in changes for field in NETWORKS.values()) and not cint(
			current.get("show_social_links")
		):
			changes["show_social_links"] = 1
		write(doctype, name, changes)
		written[f"{doctype}:{name}"] = changes
	return written


def what_the_shop_typed() -> dict[str, str]:
	"""The shop's values, in the site's fields, and only those the site accepts."""
	from builder.hf_utils.footer_details import public_image

	shop = frappe.db.get_singles_dict(SHOP_SETTINGS) or {}
	theme = frappe.db.get_singles_dict(THEME_SETTINGS) or {}
	wanted = {}

	phone = text(shop.get("contact_phone"))
	if phone and len(phone) <= SHORT_TEXT and validate_phone_number(phone):
		wanted["business_phone"] = phone
	email = text(shop.get("contact_email"))
	if email and len(email) <= SHORT_TEXT and validate_email_address(email) == email:
		wanted["business_email"] = email
	hours = text(strip_html_tags(text(shop.get("working_hours"))))
	if hours and len(hours) <= HOURS_LIMIT:
		wanted["footer_hours_text"] = hours
	payments = public_image(shop.get("payment_methods_image"))
	if payments:
		wanted["footer_payment_image"] = payments
	for source, networks in ((theme, NETWORKS), (shop, SHOP_NETWORKS)):
		for field, site_field in networks.items():
			address = text(source.get(field))
			if site_field not in wanted and len(address) <= SHORT_TEXT and WEB_ADDRESS.fullmatch(address):
				wanted[site_field] = address
	return wanted


def footers() -> list[tuple[str, str]]:
	"""The site's footer settings: the one of the default site, and one per site that has its own."""
	found = [(CONFIG, CONFIG)]
	if frappe.db.exists("DocType", VARIANT):
		found += [(VARIANT, name) for name in frappe.get_all(VARIANT, pluck="name")]
	return found


def read(doctype: str, name: str) -> dict:
	if doctype == CONFIG:
		return frappe.db.get_singles_dict(CONFIG) or {}
	return frappe.db.get_value(doctype, name, "*", as_dict=True) or {}


def write(doctype: str, name: str, changes: dict) -> None:
	if doctype == CONFIG:
		for field, value in changes.items():
			frappe.db.set_single_value(CONFIG, field, value)
		return
	frappe.db.set_value(doctype, name, changes)
	frappe.clear_document_cache(doctype, name)


def text(value) -> str:
	return str(value or "").strip()
