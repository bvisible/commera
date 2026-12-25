# //// Neoffice — added file (no upstream equivalent). Payrexx and Wallee bind their account to the shop's channel in the
# //// payments app's setup. TWINT has no such setup: it went on in Commera, and every payment was then refused.
"""The account TWINT pays the shop on, chosen for each payment and carried by it.

Money never goes to an account picked by guess: in doubt there is none, TWINT does not go on and says so.
"""

import frappe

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
	"""The merchant the payments app names for the shop, else the only account that is surely the shop's."""
	provider = frappe.get_doc("Payment Provider", gateway.find_provider())
	named = provider.get_credentials().get(MERCHANT_KEY)  # the till is paid on it too
	bound = frappe.get_all(BINDING_DOCTYPE, {"channel": gateway.channel}, ["name", "provider"])
	if binding := next((row.name for row in bound if row.provider == provider.name), None):
		if of_the_shop := frappe.get_doc(BINDING_DOCTYPE, binding).get_config().get(MERCHANT_KEY):
			return of_the_shop
		if named and not is_another_companys(named):
			return named
		return find_shop_account(provider)
	if bound or not is_only_provider(gateway):
		return None
	return find_shop_account(provider, named)


def is_another_companys(merchant: str) -> bool:
	from commera.migrate import get_shop_company

	company = frappe.db.get_value("Twint Bridge Settings", merchant, "linked_company")
	return bool(company) and company != get_shop_company()


def is_only_provider(gateway) -> bool:
	providers = {"enabled": 1, "driver_class": ("like", gateway.driver_modules)}
	return frappe.db.count("Payment Provider", providers) == 1


def find_shop_account(provider, named: str | None = None) -> str | None:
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
