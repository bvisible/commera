# //// Neoffice — added file (no upstream equivalent). Payrexx and Wallee bind their account to the shop's channel in the
# //// payments app's setup. TWINT has no such setup: it went on in Commera, and every payment was then refused.
"""The account TWINT pays a company on, chosen for each payment and carried by it.

Money never goes to an account picked by guess: in doubt there is none, TWINT does not go on and says so.
"""

from contextlib import contextmanager

import frappe

BINDING_DOCTYPE = "Provider Channel Settings"
WEB_DRIVER = "payments.drivers.twint.web_driver.TwintWebDriver"


def lay_shop_channel(gateway):
	"""The channel and its binding, where TWINT never was. A binding already there, on or off, is left as it is."""
	from payments.setup.payment_channels import provision_payment_channels

	provision_payment_channels(codes=[gateway.channel])
	binding = {"provider": gateway.find_provider(), "channel": gateway.channel}
	if not frappe.db.exists(BINDING_DOCTYPE, binding):
		frappe.get_doc(
			{"doctype": BINDING_DOCTYPE, "driver_class": WEB_DRIVER, "enabled": 1, **binding}
		).insert(ignore_permissions=True)


@contextmanager
def paid_to(company: str | None):
	"""The company the gateway is asked for: the payment engine does not tell it whose invoice it starts."""
	before = frappe.flags.commera_paid_company
	frappe.flags.commera_paid_company = company
	try:
		yield
	finally:
		frappe.flags.commera_paid_company = before


def get_paid_company() -> str:
	from commera.commera_payment_gateways.payment_modes import get_shop_company

	return frappe.flags.commera_paid_company or get_shop_company()


def find_merchant(gateway) -> str | None:
	"""The only account that is surely the paid company's, asked again for each payment. The payments app chooses, for its
	bookings and its own driver too."""
	from payments.drivers.twint.merchant import find_merchant

	return find_merchant(gateway.find_provider(), gateway.channel, get_paid_company())
