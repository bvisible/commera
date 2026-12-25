# //// Neoffice — added file (no upstream equivalent). Payrexx and Wallee bind their account to the shop's channel in the
# //// payments app's setup. TWINT has no such setup: it went on in Commera, and every payment was then refused.
"""The account TWINT pays the shop on, chosen for each payment and carried by it.

Money never goes to an account picked by guess: in doubt there is none, TWINT does not go on and says so.
"""

import frappe
from frappe.utils import cstr

BINDING_DOCTYPE = "Provider Channel Settings"
WEB_DRIVER = "payments.drivers.twint.web_driver.TwintWebDriver"
MERCHANT_KEY = "default_merchant_uuid"


def lay_shop_channel(gateway):
	"""The channel and its binding, where TWINT never was. A binding already there, on or off, is left as it is."""
	from payments.setup.payment_channels import provision_payment_channels

	provision_payment_channels(codes=[gateway.channel])
	binding = {"provider": gateway.find_provider(), "channel": gateway.channel}
	if not frappe.db.exists(BINDING_DOCTYPE, binding):
		frappe.get_doc(
			{"doctype": BINDING_DOCTYPE, "driver_class": WEB_DRIVER, "enabled": 1, **binding}
		).insert(ignore_permissions=True)


def find_merchant(gateway) -> str | None:
	"""The only account that is surely the shop's, asked again for each payment. The one named in the payments app
	comes first, and is held to the same: the till is paid on it too."""
	provider = frappe.get_doc("Payment Provider", gateway.find_provider())
	bindings = frappe.get_all(BINDING_DOCTYPE, {"channel": gateway.channel}, ["name", "provider", "enabled"])
	if not is_only_choice(gateway, provider, bindings):
		return None
	binding = next((row.name for row in bindings if row.provider == provider.name), None)
	config = frappe.get_doc(BINDING_DOCTYPE, binding).get_config() if binding else {}
	named = read_named(config) or read_named(provider.get_credentials())
	return find_shop_account(provider, "" if is_another_companys(named) else named)


def read_named(values: dict) -> str:
	return cstr(values.get(MERCHANT_KEY)).strip()


def is_only_choice(gateway, provider, bindings: list) -> bool:
	"""Between several, the payments app takes the first by name."""
	providers = frappe.get_all(
		"Payment Provider", {"enabled": 1, "driver_class": ("like", gateway.driver_modules)}, ["name", "mode"]
	)
	if provider.name not in [row.provider for row in bindings]:
		return not bindings and len(providers) == 1
	bound = [row.provider for row in bindings if row.enabled]
	return len([row for row in providers if row.name in bound and row.mode == provider.mode]) <= 1


def is_another_companys(merchant: str) -> bool:
	from commera.migrate import get_shop_company

	company = merchant and frappe.db.get_value("Twint Bridge Settings", merchant, "linked_company")
	return bool(company) and company != get_shop_company()


def find_shop_account(provider, named: str) -> str | None:
	from commera.migrate import get_shop_company

	accounts = frappe.get_all(
		"Twint Bridge Settings",
		fields=["name", "enabled", "environment", "linked_payment_provider", "linked_company"],
	)
	if named:
		accounts = [account for account in accounts if account.name == named]
	else:
		# The provider's own account, even switched off, is not replaced by another.
		accounts = [account for account in accounts if account.linked_payment_provider == provider.name] or [
			account for account in accounts if not account.linked_payment_provider
		]
	companies = {get_shop_company()}
	if frappe.db.count("Company") == 1:
		companies |= {None, ""}
	usable = [
		account.name
		for account in accounts
		if account.enabled
		and account.linked_company in companies
		and (account.environment != "sandbox" or provider.mode == "test")
	]
	return usable[0] if len(usable) == 1 else None
