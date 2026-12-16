# //// Neoffice — added file (no upstream equivalent). Fields of offline payments and terms of sale.

from commera.commera_b2b.offline import CHOICE_FIELD
from commera.commera_b2b.terms import ACCEPTED_FIELD, SETTING

# The order a payment or a refund was booked for: once ERPNext detaches an entry, or for one transfer paying
# several orders, its references no longer say.
SALES_ORDER_FIELD = "commera_sales_order"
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

CUSTOM_FIELDS = {
	# Text, not a link: the entry is booked after its order is cancelled.
	"Payment Entry": [
		{
			"fieldname": SALES_ORDER_FIELD,
			"fieldtype": "Data",
			"label": "Sales Order",
			"read_only": 1,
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
		}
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
	("Quotation", "Sales Order"): [
		{
			"fieldname": ACCEPTED_FIELD,
			"fieldtype": "Datetime",
			"label": "Terms Accepted On",
			"read_only": 1,
			"insert_after": "tc_name",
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
		}
	],
}

PROPERTY_SETTERS = []
