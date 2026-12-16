# //// Neoffice — added file (no upstream equivalent). Fields of offline payments and terms of sale.

from commera.commera_b2b.offline import CHOICE_FIELD
from commera.commera_b2b.terms import ACCEPTED_FIELD, SETTING

# The order a refund was booked for: an entry that names no order cannot tell the orders of one transfer apart.
REFUNDED_ORDER_FIELD = "commera_refunded_order"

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
			"fieldname": REFUNDED_ORDER_FIELD,
			"fieldtype": "Data",
			"label": "Refunded Order",
			"read_only": 1,
			"no_copy": 1,
			"print_hide": 1,
			"depends_on": f"eval:doc.{REFUNDED_ORDER_FIELD}",
			"insert_after": "reference_date",
		}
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
