# //// Neoffice — added file (no upstream equivalent). Fields of offline payments and terms of sale.

import frappe
from frappe.custom.doctype.custom_field.custom_field import create_custom_field

from commera.b2b import quote_destination
from commera.b2b.quote_access import KEY_FIELD, NEVER_SENT_FIELD
from commera.b2b.quote_party import COMPANY_FIELD, CRM_LEAD_FIELD, LEAD_FIELD, SOURCE_FIELD
from commera.b2b.quote_settings import (
	ANSWER_FIELD,
	ANSWERS,
	DEFAULT_VALIDITY_DAYS,
	ONE_DAY,
	REQUESTERS,
	REQUESTS_FIELD,
	VALIDITY_FIELD,
)
from commera.b2b.visitor_request import ADDRESSES_FIELD
from commera.commera_b2b.method_display import NAME_FIELD, POSITION_FIELD
from commera.commera_b2b.method_rules import (
	ACCOUNT_SETTINGS,
	BIRTHDAY_FIELD,
	COUNTRIES_FIELD,
	FEE_FIELD,
	FIRST_ORDER_FIELD,
	GROUPS_FIELD,
	MIN_AGE_FIELD,
	PLAN_FIELD,
	PLANS_FIELD,
	SHOPS_FIELD,
	TERMS_FIELD,
)
from commera.commera_b2b.offline import CHOICE_FIELD
from commera.commera_b2b.partner_api import SETTING as PARTNER_API_SETTING
from commera.commera_b2b.refused_accounts import REFUSAL_REASON, REFUSED_ON
from commera.commera_b2b.reseller_catalogues import CLOSED_SETTING, GROUP_FIELD
from commera.commera_b2b.terms import ACCEPTED_FIELD, SETTING
from commera.shop_notices import NOTICES_FIELD

# The order a payment or a refund was booked for: once ERPNext detaches an entry, or for one transfer paying
# several orders, its references no longer say.
SALES_ORDER_FIELD = "commera_sales_order"
# Set on an order the partner API received: the merchant tells it from the orders of the cart.
VIA_API_FIELD = "commera_via_api"
# The part of an entry a cancelled order was freed from: it stays that order's, ERPNext keeps no trace of it.
FREED_AMOUNT_FIELD = "commera_freed_amount"

# The gateway settings of upstream and of commera_swiss_payments: each one may be limited to a group too.
GATEWAY_SETTINGS = (
	"Razorpay Gateway Settings",
	"Stripe Gateway Settings",
	"Telr Gateway Settings",
	"Tabby Gateway Settings",
	"Payrexx Gateway Settings",
	"Wallee Gateway Settings",
	"Twint Gateway Settings",
)
# The settings of every connector carry the rules of their method (method_rules). Hidden until their screen exists.
METHOD_SETTINGS = (
	*GATEWAY_SETTINGS,
	"Mpesa Gateway Settings",
	"PayPal Gateway Settings",
	"Transfer Before Shipping Payment Settings",
	"On Account Payment Settings",
	"Pay at Pickup Payment Settings",
)
METHOD_RULE_FIELDS = [
	# //// Neoffice — a plain Table, not a Table MultiSelect: Frappe asks the child of a multi-select for a Link field, and the
	# only thing a shop link holds is the name of a profile the theme owns, which a bench without the theme does not have.
	{
		"fieldname": SHOPS_FIELD,
		"fieldtype": "Table",
		"options": "Commera Shop Link",
		"label": "Shops",
	},
	{
		"fieldname": GROUPS_FIELD,
		"fieldtype": "Table MultiSelect",
		"options": "Commera Customer Group Link",
		"label": "Customer Groups",
	},
	{"fieldname": FEE_FIELD, "fieldtype": "Percent", "label": "Surcharge (%)"},
	{
		"fieldname": TERMS_FIELD,
		"fieldtype": "Link",
		"options": "Terms and Conditions",
		"label": "Terms of This Method",
	},
	{"fieldname": MIN_AGE_FIELD, "fieldtype": "Int", "label": "Minimum Age"},
	{"fieldname": NAME_FIELD, "fieldtype": "Data", "label": "Name at the Checkout"},
	{"fieldname": POSITION_FIELD, "fieldtype": "Int", "label": "Position at the Checkout"},
]


# Paying on an invoice alone: the plans it offers and the countries it is open to.
ACCOUNT_FIELDS = [
	{
		"fieldname": PLANS_FIELD,
		"fieldtype": "Table",
		"options": "Commera Installment Plan",
		"label": "Installment Plans",
	},
	{
		"fieldname": COUNTRIES_FIELD,
		"fieldtype": "Table MultiSelect",
		"options": "Commera Country Link",
		"label": "Only for These Countries",
		"description": "Empty: every country.",
	},
]


def method_rule_fields(insert_after: str, extra: list[dict] | None = None) -> list[dict]:
	fields, previous = [], insert_after
	for field in [*METHOD_RULE_FIELDS, *(extra or [])]:
		fields.append({**field, "hidden": 1, "insert_after": previous})
		previous = field["fieldname"]
	return fields


CUSTOM_FIELDS = {
	# Text, not a link: the entry is booked after its order is cancelled.
	"Payment Entry": [
		{
			"fieldname": SALES_ORDER_FIELD,
			"fieldtype": "Data",
			"label": "Sales Order",
			"read_only": 1,
			"search_index": 1,  # the page of an order and the merchant's home look for its payments
			"no_copy": 1,
			"print_hide": 1,
			"depends_on": f"eval:doc.{SALES_ORDER_FIELD}",
			"insert_after": "reference_date",
		},
		{
			"fieldname": FREED_AMOUNT_FIELD,
			"fieldtype": "Currency",
			"options": "paid_from_account_currency",
			"label": "Freed by a Cancelled Order",
			"read_only": 1,
			"no_copy": 1,
			"print_hide": 1,
			"depends_on": f"eval:doc.{FREED_AMOUNT_FIELD}",
			"insert_after": SALES_ORDER_FIELD,
		},
	],
	"Commera Settings": [
		{
			"fieldname": SETTING,
			"fieldtype": "Link",
			"options": "Terms and Conditions",
			"label": "Terms of Sale at Checkout",
			"description": "When set, the buyer accepts these terms before paying; the order keeps them.",
			"insert_after": "allow_guest_checkout",
		},
		{
			"fieldname": PARTNER_API_SETTING,
			"fieldtype": "Check",
			"label": "Partner API",
			"description": "Lets the customers you give an access read your catalogue, their own prices and your stock at /partner/v1, with a key of their own.",
			"default": "0",
			"insert_after": SETTING,
		},
		{
			"fieldname": CLOSED_SETTING,
			"fieldtype": "Check",
			"label": "Resellers Make No Catalogue",
			"description": "When set, no reseller makes a catalogue of your products, and their links and feeds stop. Which groups may is chosen on each group.",
			"default": "0",
			"insert_after": PARTNER_API_SETTING,
		},
		{
			"fieldname": ADDRESSES_FIELD,
			"fieldtype": "Small Text",
			"label": "Business Account Requests Are Sent To",
			"description": "The email addresses told of each request, separated by commas. Leave it empty to use the address of the contact form.",
			"insert_after": "b2b_default_price_list",
		},
		{
			"fieldname": NOTICES_FIELD,
			"fieldtype": "Small Text",
			"label": "Notices to the Shop Are Sent To",
			"description": "The email addresses told of what happens in the shop, separated by commas. Leave it empty to use the address of the contact form.",
			"insert_after": "customer_emails",
		},
		# Who may ask for a quote, the answer announced, how long a quote holds (b2b/quote_settings.py).
		{
			"fieldname": REQUESTS_FIELD,
			"fieldtype": "Select",
			"options": "\n".join(REQUESTERS),
			"label": "Quotes Can Be Asked By",
			"description": "Quote requests from the cart, from a product whose price is on request and from one that is sold out.",
			"default": REQUESTERS[0],
			"insert_after": "allow_guest_checkout",
		},
		{
			"fieldname": ANSWER_FIELD,
			"fieldtype": "Select",
			"options": "\n".join(ANSWERS),
			"label": "Announced Answer to a Quote Request",
			"default": ONE_DAY,
			"insert_after": REQUESTS_FIELD,
		},
		{
			"fieldname": VALIDITY_FIELD,
			"fieldtype": "Int",
			"label": "A Quote Is Valid For (Days)",
			"default": str(DEFAULT_VALIDITY_DAYS),
			"insert_after": ANSWER_FIELD,
		},
	],
	# The answer to a customer who asked for a business account, when it was no (account_requests.py).
	"Customer": [
		{
			"fieldname": REFUSED_ON,
			"fieldtype": "Datetime",
			"label": "Wholesale Account Refused On",
			"insert_after": "commera_b2b_requested_shop",
			"no_copy": 1,
			"read_only": 1,
		},
		{
			"fieldname": REFUSAL_REASON,
			"fieldtype": "Small Text",
			"label": "Why the Wholesale Account Was Refused",
			"insert_after": REFUSED_ON,
			"no_copy": 1,
			"read_only": 1,
		},
	],
	"Customer Group": [
		{
			"fieldname": FIRST_ORDER_FIELD,
			"fieldtype": "Check",
			"label": "First Order by Transfer, Then on Invoice",
			"hidden": 1,
			"insert_after": "payment_terms",
		},
		{
			"fieldname": "neo_wholesale",
			"fieldtype": "Check",
			"label": "On the Wholesale Page",
			"hidden": 1,
			"insert_after": FIRST_ORDER_FIELD,
		},
		{
			"fieldname": GROUP_FIELD,
			"fieldtype": "Check",
			"label": "They Make Their Own Catalogues",
			"hidden": 1,
			"insert_after": "neo_wholesale",
		},
	],
	GATEWAY_SETTINGS: [
		{
			"fieldname": "custom_only_customer_group",
			"fieldtype": "Link",
			"options": "Customer Group",
			"label": "Only for Customer Group",
			"description": "Empty: every customer. Filled: this group and its sub-groups.",
			"insert_after": "enabled",
		}
	],
	**{
		doctype: method_rule_fields("enabled", ACCOUNT_FIELDS if doctype == ACCOUNT_SETTINGS else None)
		for doctype in METHOD_SETTINGS
	},
	("Quotation", "Sales Order"): [
		{
			"fieldname": ACCEPTED_FIELD,
			"fieldtype": "Datetime",
			"label": "Terms Accepted On",
			"read_only": 1,
			"insert_after": "tc_name",
		},
		{
			"fieldname": PLAN_FIELD,
			"fieldtype": "Data",
			"label": "Installment Plan",
			"hidden": 1,
			"insert_after": ACCEPTED_FIELD,
		},
	],
	"Sales Order": [
		{
			"fieldname": VIA_API_FIELD,
			"fieldtype": "Check",
			"label": "Received By The Partner API",
			"read_only": 1,
			"no_copy": 1,
			"in_standard_filter": 1,
			"insert_after": "po_no",
		}
	],
	"Quotation": [
		{
			"fieldname": CHOICE_FIELD,
			"fieldtype": "Data",
			"label": "Offline Payment Method",
			"hidden": 1,
			"no_copy": 1,
			"insert_after": "tc_name",
		},
		# A quote asked in the shop (b2b/quote_party.py, b2b/quote_access.py): who asked, and the key of its link.
		{
			"fieldname": KEY_FIELD,
			"fieldtype": "Data",
			"label": "Quote Access Key",
			"hidden": 1,
			"no_copy": 1,
			"read_only": 1,
			"print_hide": 1,
			"report_hide": 1,
			"insert_after": CHOICE_FIELD,
		},
		*(
			{
				"fieldname": fieldname,
				"fieldtype": "Data",
				"label": label,
				"hidden": 1,
				"read_only": 1,
				"print_hide": 1,
				"insert_after": previous,
			}
			for fieldname, label, previous in (
				(COMPANY_FIELD, "Company of the Request", KEY_FIELD),
				(SOURCE_FIELD, "Source of the Request", COMPANY_FIELD),
				(LEAD_FIELD, "Lead of the Request", SOURCE_FIELD),
				(CRM_LEAD_FIELD, "CRM Lead of the Request", LEAD_FIELD),
			)
		),
		# The address the buyer gave and the quote was not made for, and what it was made for (b2b/quote_destination.py).
		*(
			{
				"fieldname": fieldname,
				"fieldtype": "Data",
				"label": label,
				"hidden": 1,
				"no_copy": 1,
				"read_only": 1,
				"print_hide": 1,
				"report_hide": 1,
				"insert_after": previous,
			}
			for fieldname, label, previous in (
				(quote_destination.SHIPPING_FIELD, "Delivery Address Asked For", CRM_LEAD_FIELD),
				(
					quote_destination.BILLING_FIELD,
					"Billing Address Asked For",
					quote_destination.SHIPPING_FIELD,
				),
				(
					quote_destination.PRICED_FIELD,
					"Country It Was Priced For",
					quote_destination.BILLING_FIELD,
				),
			)
		),
		{
			"fieldname": NEVER_SENT_FIELD,
			"fieldtype": "Check",
			"label": "Discarded Before It Was Sent",
			"hidden": 1,
			"no_copy": 1,
			"read_only": 1,
			"print_hide": 1,
			"report_hide": 1,
			"insert_after": quote_destination.PRICED_FIELD,
		},
	],
}

# Upstream's switch of the wholesale quotes, read no more (b2b/settings.py): a form would show a choice without effect.
PROPERTY_SETTERS = [
	{
		"doctype": "Commera Settings",
		"fieldname": "b2b_allow_quotes",
		"property": "hidden",
		"value": "1",
		"property_type": "Check",
	}
]


def ensure_birthday_field():
	"""The buyer's birth date on the Contact, kept when another app (the webshop) already made it."""
	if frappe.get_meta("Contact").has_field(BIRTHDAY_FIELD):
		return
	create_custom_field(
		"Contact",
		{
			"fieldname": BIRTHDAY_FIELD,
			"label": "Birthday",
			"fieldtype": "Date",
			"insert_after": "designation",
		},
	)
