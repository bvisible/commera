import os
from unittest.mock import patch

import frappe
from bwh_payments_core.connectors.stripe.stub import StubStripeClient  # //// Neoffice
from frappe.installer import update_site_config
from frappe.utils import get_url  # //// Neoffice
from frappe.utils.password import update_password

from commera import install_neoffice_test_shop  # //// Neoffice
from commera.api.admin import integrations  # //// Neoffice
from commera.api.admin.integrations import save_integration
from commera.api.admin.payments import CHECKOUT_PATH, CONFIRMATION_PATH, get_payment_integration
from commera.api.admin.theme import activate_theme
from commera.checkout.payments import get_gateway_payment_request, open_checkout
from commera.checkout.quotation import get_cart_quotation
from commera.commera_payment_gateways import neoffice_stripe  # //// Neoffice — Razorpay is off
from commera.commera_payment_gateways.payment_modes import get_shop_company
from commera.customers.one_time_codes import get_otp_key
from commera.customers.party import get_user_by_email
from commera.platform.roles import COMMERA_ADMIN
from commera.setup.demo import store as install_store_demo
from commera.setup.testing import before_tests
from commera.shop_themes.doctype.shop_theme_settings.shop_theme_settings import DEFAULT_THEME  # //// Neoffice

EMAIL_ACCOUNT = "E2E Outgoing"
CUSTOMER_EMAIL = "customer@e2e.commera.test"  # //// Neoffice
MERCHANT_EMAIL = os.environ.get("COMMERA_MERCHANT_EMAIL", "merchant@e2e.commera.test")
MERCHANT_PASSWORD = os.environ.get("COMMERA_MERCHANT_PASSWORD", "admin")


def seed():
	validate_allow_tests()
	before_tests()
	install_neoffice_test_shop.before_tests()  # //// Neoffice — sign-ups open, the VAT of the shop's fees
	with (
		# //// Neoffice — no site_config key: the seeded site only has to keep no real books (can_install_demo).
		patch.object(install_store_demo, "can_install_demo", return_value=True),
		patch.object(install_store_demo, "seed_storefront_analytics"),
	):
		install_store_demo.install_store_demo()

	save_outgoing_email_account()
	update_site_config("mute_emails", 1)
	save_store_switches()
	save_merchant_user()
	save_website_customer()  # //// Neoffice
	save_bank_account()  # //// Neoffice
	activate_theme(DEFAULT_THEME)
	save_site_header()  # //// Neoffice
	frappe.db.commit()  # nosemgrep: frappe-manual-commit -- bench execute does not commit
	print("E2E_SEED_OK")


def get_signup_code(email: str, purpose: str | None = None) -> int | None:
	validate_allow_tests()
	return frappe.cache.get_value(get_otp_key(email, purpose))


def mark_payment_paid(reference_id: str) -> str:
	validate_allow_tests()
	payment_request = get_gateway_payment_request(reference_id)
	if not payment_request:
		frappe.throw(f"No Gateway Payment Request for {reference_id}")

	payment_request.status = "Paid"
	payment_request.save(ignore_permissions=True)
	frappe.db.commit()  # nosemgrep: frappe-manual-commit -- bench execute does not commit
	return frappe.db.get_value("Gateway Payment Request", payment_request.name, "ref_docname")


def open_online_checkout(
	email: str, payment_mode: str, delivery_option: str | None = None, expected_total: float | None = None
) -> dict:
	validate_allow_tests()
	frappe.set_user(get_user_by_email(email) or email)
	quotation = get_cart_quotation()
	# //// Neoffice — the shop builds its own client of Stripe (PaidInNeoffice.get_client): that one is the stand-in.
	with patch.object(neoffice_stripe, "LiveStripeClient", lambda private_key: StubStripeClient()):
		checkout = open_checkout(
			quotation, payment_mode, delivery_option or quotation.custom_delivery_option, expected_total
		)
	frappe.db.commit()  # nosemgrep: frappe-manual-commit -- bench execute does not commit
	reference_id = frappe.db.get_value(
		"Gateway Payment Request", {"ref_docname": quotation.name}, "name", order_by="creation desc"
	)
	return {"order_url": checkout["order_url"], "reference_id": reference_id}


def save_stripe_gateway(base_url: str):
	validate_allow_tests()
	private_key = os.environ.get("STRIPE_TEST_SECRET_KEY", "")
	if not private_key.startswith("sk_test_"):
		frappe.throw("Set STRIPE_TEST_SECRET_KEY to a Stripe test-mode secret key.")

	save_integration(
		get_payment_integration("stripe"),
		1,
		{
			"public_key": os.environ.get("STRIPE_TEST_PUBLISHABLE_KEY"),
			"private_key": private_key,
			"webhook_secret": os.environ.get("STRIPE_WEBHOOK_SECRET"),
			"mode": "Test",
			# A bench execute has no request, so get_url() would drop the port the shopper returns to.
			"success_url": f"{base_url}{CONFIRMATION_PATH}",
			"failure_url": f"{base_url}{CHECKOUT_PATH}",
		},
	)
	frappe.db.commit()  # nosemgrep: frappe-manual-commit -- bench execute does not commit


# //// Neoffice — added function: Stripe on with keys nobody holds, for a checkout played on its stub.
def set_test_gateway(enabled: int):
	validate_allow_tests()
	values = {}
	if enabled:
		values = {
			"public_key": "pk_test_e2e",
			"private_key": "sk_test_e2e",
			"webhook_secret": "whsec_e2e",
			"mode": "Test",
			"success_url": get_url(CONFIRMATION_PATH),
			"failure_url": get_url(CHECKOUT_PATH),
		}
	with patch.object(integrations, "verify_settings", return_value=None):
		save_integration(get_payment_integration("stripe"), enabled, values)
	frappe.db.commit()  # nosemgrep: frappe-manual-commit -- bench execute does not commit


def validate_allow_tests():
	if not frappe.conf.allow_tests:
		frappe.throw("Set allow_tests in site_config.json before running e2e helpers on this site.")


def save_outgoing_email_account():
	if frappe.db.exists("Email Account", EMAIL_ACCOUNT):
		return

	email_account = frappe.new_doc("Email Account")
	email_account.email_account_name = EMAIL_ACCOUNT
	email_account.email_id = "store@e2e.commera.test"
	email_account.smtp_server = "smtp.e2e.invalid"
	email_account.no_smtp_authentication = 1
	email_account.enable_outgoing = 1
	email_account.default_outgoing = 1
	email_account.insert(ignore_permissions=True)


def save_store_switches():
	frappe.db.set_single_value(
		"Commera Settings",
		{"allow_guest_checkout": 1, "cod_enabled": 1, "onboarding_completed": 1},
	)
	frappe.db.set_single_value("System Settings", "enable_telemetry", 0)
	frappe.clear_document_cache("System Settings", "System Settings")


# //// Neoffice — with our Builder the shop wears the site's header, which shows no account nor cart until the site is
# //// set up as a shop: the store gets the shop preset, as the site wizard gives one.
def save_site_header():
	if not frappe.db.exists("DocType", "Website Header Footer Config"):
		return

	from builder.api import apply_site_type_defaults

	apply_site_type_defaults("ecommerce")


# //// Neoffice — the Customers screen lists the website's customers only: the store gets one, with an account.
def save_website_customer():
	if frappe.db.exists("Portal User", {"user": CUSTOMER_EMAIL, "parenttype": "Customer"}):
		return

	user = frappe.new_doc("User")
	user.update({"email": CUSTOMER_EMAIL, "first_name": "E2E Customer", "send_welcome_email": 0})
	user.insert(ignore_permissions=True)
	customer = frappe.new_doc("Customer")
	customer.customer_name = "E2E Website Customer"
	customer.append("portal_users", {"user": user.name})
	customer.insert(ignore_permissions=True)


# //// Neoffice — money paid online books to the company's bank account where no payments app keeps a clearing one:
# //// without it a paid cart gets no order (e28e4e47). A real shop has one; the demo company is born with none.
def save_bank_account():
	company = get_shop_company()
	if frappe.get_cached_value("Company", company, "default_bank_account"):
		return

	account = frappe.new_doc("Account")
	account.update({"account_name": "E2E Bank", "company": company, "account_type": "Bank"})
	account.parent_account = frappe.db.get_value(
		"Account", {"company": company, "account_type": "Bank", "is_group": 1}
	)
	account.insert(ignore_permissions=True)
	frappe.db.set_value("Company", company, "default_bank_account", account.name)


def save_merchant_user():
	if frappe.db.exists("User", MERCHANT_EMAIL):
		user = frappe.get_doc("User", MERCHANT_EMAIL)
	else:
		user = frappe.new_doc("User")
		user.email = MERCHANT_EMAIL
		user.first_name = "E2E Merchant"
		user.send_welcome_email = 0
		user.insert(ignore_permissions=True, set_name=MERCHANT_EMAIL)

	user.add_roles(COMMERA_ADMIN)
	update_password(MERCHANT_EMAIL, MERCHANT_PASSWORD)
