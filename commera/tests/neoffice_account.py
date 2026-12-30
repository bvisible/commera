# //// Neoffice — added file (no upstream equivalent). The Stripe account of the site the tests run on.
"""The shop is paid on the account connected in Neoffice: on a site that has one, the keys a test types would serve nothing."""

import frappe

STRIPE = {"driver_class": ["like", "payments.drivers.stripe.%"]}


def forget_neoffice_account():
	if "payments" not in frappe.get_installed_apps():
		return
	providers = frappe.get_all("Payment Provider", STRIPE, pluck="name")
	frappe.db.delete("Provider Channel Settings", {"provider": ["in", [*providers, "stripe"]]})
	frappe.db.delete("Payment Provider", STRIPE)
	frappe.db.delete("Stripe Settings")
