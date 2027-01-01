# //// Neoffice — added file (no upstream equivalent)
"""The shop's form asks through the one door of the site's newsletter, the theme's: it mails the link to confirm, and keeps
the proof of the consent (Newsletter Consent Log). Upstream writes the address at once: a stranger could undo an opt-out."""

import frappe

SHOP_LIST = "Newsletter"
DOOR = "neoffice_theme.newsletter.api.request_subscription"
CHROME, CHROME_OF_A_SITE = "Website Header Footer Config", "Website Header Footer Variant"


def ask(email: str) -> None:
	frappe.get_attr(DOOR)(
		email, SHOP_LIST, language=frappe.local.lang, source="shop", write=lambda *link: send(email, *link)
	)


def send(email: str, confirm_url: str, days: int) -> None:
	"""The mail the merchant dresses, in place of the theme's."""
	# Imported here, as send_otp does: the notifications module loads most of the app.
	from commera.emails.notifications import get_brand_context, send_customer_email

	brand = get_brand_context()
	context = {
		"brand": brand,
		"store_name": brand["name"],
		"confirm_url": confirm_url,
		"expires_in_days": days,
	}
	send_customer_email("newsletter_confirmation", [email.strip().lower()], context, now=True)


def get_groups() -> list[str]:
	"""Every list a form of this instance fills, to know who LEFT one. Never who said yes: the letter of a club is no yes to
	the shop's reminders, which read SHOP_LIST alone (is_email_subscribed)."""
	groups = {SHOP_LIST}
	if frappe.db.exists("DocType", CHROME):
		groups.add(frappe.db.get_single_value(CHROME, "newsletter_email_group"))
	if frappe.db.exists("DocType", CHROME_OF_A_SITE):
		groups.update(frappe.get_all(CHROME_OF_A_SITE, pluck="newsletter_email_group", limit=0))
	return sorted(filter(None, groups))
