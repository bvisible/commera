# //// Neoffice — added file (no upstream equivalent). The name a buyer reads for a way to pay, and the order they come in.
"""« Stripe » says nothing to a buyer: they pay by credit card. Each method reads under a name of its own, which the merchant can
change, and stands where the merchant put it. Both are kept beside the rules of the method (method_rules.py)."""

import frappe
from frappe import _
from frappe.utils.data import cint, cstr, strip_html

from commera.checkout.cod import COD_PAYMENT_MODE

NAME_FIELD = "neo_label"
POSITION_FIELD = "neo_position"
NAME_LENGTH = 60
# These name the company that moves the money, not what the buyer pays with. The last two take TWINT as well.
CARD_GATEWAYS = ("Stripe", "Wallee", "Payrexx")
# Until the merchant orders them: what is paid at once, then what is paid later.
FIRST_ORDER = (
	"Stripe",
	"PayPal",
	"Payrexx",
	"Wallee",
	"TWINT",
	"Transfer Before Shipping",
	"On Account",
	"Pay at Pickup",
)


def get_first_name(method: str | None) -> str:
	"""The name of a method nobody renamed, in the language of whoever reads."""
	if method == COD_PAYMENT_MODE:
		return _("Cash on Delivery")
	if method not in CARD_GATEWAYS:
		return _(method) if method else ""
	takes_cards, takes_twint = read_what_is_taken(method)
	if takes_twint:
		return _("Credit card or TWINT") if takes_cards else "TWINT"
	return _("Credit Card") if takes_cards else _("Online payment")


@frappe.request_cache
def read_what_is_taken(gateway: str) -> tuple[bool, bool]:
	"""Cards, and TWINT: a name promises only what the account says it takes. A shop with TWINT on a line of its own names it
	there; Wallee does not say."""
	from commera.commera_payment_gateways import neoffice_stripe

	if gateway == "Stripe":
		return True, bool(neoffice_stripe.find_twint())
	if gateway != "Payrexx":
		return True, False
	payrexx = frappe.get_cached_doc("Payrexx Gateway Settings")
	takes_cards = payrexx.takes_cards()
	takes_twint = "twint" in payrexx.read_methods()
	return takes_cards, takes_twint and not (takes_cards and neoffice_stripe.is_profile_on("TWINT"))


def get_own_name(settings) -> str:
	"""The merchant's name for a method. Through the translations: a shop in two languages can have it in both."""
	name = cstr(settings.get(NAME_FIELD)).strip() if settings else ""
	return _(name) if name else ""


def clean_name(name: str | None) -> str | None:
	name = " ".join(strip_html(cstr(name)).split())
	if len(name) > NAME_LENGTH:
		frappe.throw(_("The name of a payment method has {0} characters at most.").format(NAME_LENGTH))
	return name or None


def get_place(method: str, settings) -> tuple[int, int, str]:
	"""Where the merchant put a method; one that came since stands after them, in the order they start in."""
	position = cint(settings.get(POSITION_FIELD)) if settings else 0
	first = FIRST_ORDER.index(method) if method in FIRST_ORDER else len(FIRST_ORDER)
	return position or len(FIRST_ORDER) + 1000, first, method


def put_in_order(methods: list[str]) -> list[str]:
	"""The methods a buyer reads."""
	from commera.commera_b2b.offline import get_method_settings

	return sorted(methods, key=lambda method: get_place(method, get_method_settings(method)))


def sort_integrations(integrations: list[dict]) -> list[dict]:
	"""The merchant's list: in the same order, with the methods nobody connected yet, which have no profile."""
	return sorted(
		integrations, key=lambda one: get_place(one["label"], frappe.get_cached_doc(one["settings_doctype"]))
	)


def write_order(settings_doctypes: list[str]) -> None:
	from commera.commera_b2b.method_rules import write_method_rules

	for position, settings_doctype in enumerate(settings_doctypes, 1):
		write_method_rules(settings_doctype, {"position": position})
