# //// Neoffice — added file (no upstream equivalent): what a shop discount needs beyond the ERP's own fields, on the
# //// ERP's Pricing Rule and Coupon Code (discounts/records.py).
RECORD_TYPES = "eval:doc.custom_applied_by_shop"


def field(name: str, fieldtype: str, label: str, **extra) -> dict:
	return {"fieldname": f"custom_shop_{name}", "fieldtype": fieldtype, "label": label, **extra}


def number(name: str, fieldtype: str, label: str, **extra) -> dict:
	return field(name, fieldtype, label, non_negative=1, **extra)


def counter(name: str, fieldtype: str, label: str) -> dict:
	return field(name, fieldtype, label, read_only=1, no_copy=1, default="0")


def of_type(*discount_types: str) -> str:
	return f"eval:{list(discount_types)}.includes(doc.custom_shop_discount_type)"


def chained(after: str, fields: list[dict]) -> list[dict]:
	"""Each field placed after the one before it."""
	for row in fields:
		row["insert_after"], after = after, row["fieldname"]
	return fields


SETTINGS = [
	field("section", "Section Break", "Online Shop", depends_on=RECORD_TYPES, collapsible=0),
	field("method", "Select", "Method", options="Code\nAutomatic", default="Code"),
	field(
		"discount_type",
		"Select",
		"Discount Type",
		options="\nAmount Off Products\nAmount Off Order\nBuy X Get Y\nFree Shipping",
	),
	number(
		"maximum_discount",
		"Currency",
		"Maximum Discount",
		options="currency",
		description="Caps a percentage discount for the whole order. 0 means no cap.",
	),
	field(
		"fixed_applies_to",
		"Select",
		"Fixed Amount Comes Off",
		options="Each Item\nOnce Per Order",
		default="Each Item",
	),
	field("column_value", "Column Break", ""),
	field(
		"tiered",
		"Check",
		"Spend Tiers",
		depends_on=of_type("Amount Off Order"),
		description="The best tier the subtotal reaches replaces the single value.",
	),
	field(
		"tiers", "Table", "Tiers", options="Commera Discount Tier", depends_on="eval:doc.custom_shop_tiered"
	),
	field(
		"section_targets",
		"Section Break",
		"Products",
		depends_on=of_type("Amount Off Products", "Buy X Get Y"),
	),
	field(
		"applies_to",
		"Select",
		"Applies To",
		options="All Products\nSpecific Products\nSpecific Collections\nSpecific Brands",
		default="All Products",
	),
	field(
		"exclude_sale_items",
		"Check",
		"Skip Items Already On Sale",
		description="An item whose sale price is below its regular price gets no extra discount and does not count towards an order discount.",
	),
	field(
		"targets",
		"Table",
		"Targets",
		options="Commera Discount Target",
		description="Applies To and Excluded rows for product discounts; Buys and Gets rows for Buy X Get Y.",
	),
	field("section_buy_x_get_y", "Section Break", "Buy X Get Y", depends_on=of_type("Buy X Get Y")),
	field("buy_requirement", "Select", "Customer Buys", options="Quantity\nAmount", default="Quantity"),
	number("buy_value", "Float", "Buy Quantity Or Amount"),
	number(
		"uses_per_order",
		"Int",
		"Maximum Uses Per Order",
		description="0 means as many times as the cart allows.",
	),
	field("column_get", "Column Break", ""),
	number("get_quantity", "Int", "Customer Gets Quantity", default="1"),
	field(
		"get_value_type",
		"Select",
		"Discount on Those Items",
		options="Free\nPercentage\nFixed Amount",
		default="Free",
	),
	number("get_value", "Float", "Get Value"),
	field("section_shipping", "Section Break", "Delivery", depends_on=of_type("Free Shipping")),
	field(
		"delivery_options",
		"Small Text",
		"Delivery Options",
		description="Delivery option titles, one per line. Empty means every option.",
	),
	field("column_shipping", "Column Break", ""),
	number("shipping_percentage", "Float", "Off The Delivery Charge (%)", default="100"),
	number(
		"maximum_shipping_rate",
		"Currency",
		"Skip Rates Above",
		options="currency",
		description="0 means no limit.",
	),
	field("section_conditions", "Section Break", "Conditions", depends_on=RECORD_TYPES),
	field(
		"payment_condition",
		"Select",
		"Payment",
		options="Any\nPrepaid\nCash On Delivery",
		default="Any",
	),
	field(
		"eligibility",
		"Select",
		"Customers",
		options="Everyone\nFirst Order\nCustomer Groups\nSpecific Customers",
		default="Everyone",
	),
	field(
		"customer_groups",
		"Table MultiSelect",
		"Customer Groups",
		options="Commera Discount Customer Group",
		depends_on="eval:doc.custom_shop_eligibility == 'Customer Groups'",
	),
	field(
		"customers",
		"Table MultiSelect",
		"Specific Customers",
		options="Commera Discount Customer",
		depends_on="eval:doc.custom_shop_eligibility == 'Specific Customers'",
	),
	field("column_combinations", "Column Break", ""),
	field("combines_with_product", "Check", "Combines With Product Discounts"),
	field("combines_with_order", "Check", "Combines With Order Discounts"),
	field("combines_with_shipping", "Check", "Combines With Shipping Discounts", default="1"),
	field("section_limits", "Section Break", "Limits", depends_on=RECORD_TYPES),
	number("usage_limit", "Int", "Total Uses", description="0 means no limit."),
	field(
		"once_per_customer",
		"Check",
		"Once Per Customer",
		description="Matched by customer, email or phone.",
	),
	number(
		"budget",
		"Currency",
		"Budget",
		options="currency",
		description="Stops once this much discount is given. 0 means no budget.",
	),
	field("column_limits", "Column Break", ""),
	counter("times_used", "Int", "Times Used"),
	counter("discount_given", "Currency", "Discount Given"),
	counter("sales", "Currency", "Sales With The Discount"),
	field("section_reporting", "Section Break", "Reporting And Accounting", depends_on=RECORD_TYPES),
	# Upstream links to UTM Campaign, which the fleet's Frappe 15 does not have.
	field("campaign", "Data", "Campaign"),
	field("column_reporting", "Column Break", ""),
	field(
		"discount_account",
		"Link",
		"Discount Account",
		options="Account",
		description="Posted here when Selling Settings > Enable Discount Accounting is on.",
	),
]

CUSTOM_FIELDS = {
	"Pricing Rule": [
		{
			"fieldname": "custom_applied_by_shop",
			"fieldtype": "Check",
			"label": "Applied by the Online Shop",
			"insert_after": "title",
			"read_only": 1,
			"in_standard_filter": 1,
			"description": 'The online shop applies this rule to sales documents, and the ERP\'s own engine skips it. What it applies to is set in the "Online Shop" section; "Apply On" only mirrors it.',
		},
		*chained("promotional_scheme", SETTINGS),
	],
	"Coupon Code": [
		{
			"fieldname": "custom_shop_generated",
			"fieldtype": "Check",
			"label": "Generated by the Online Shop",
			"insert_after": "used",
			"read_only": 1,
			"description": "A generated code works once.",
		},
		{
			"fieldname": "custom_shop_retired",
			"fieldtype": "Check",
			"label": "Replaced in the Online Shop",
			"insert_after": "custom_shop_generated",
			"read_only": 1,
			"no_copy": 1,
			"description": "The discount has another code now. This one is kept for the orders that used it.",
		},
	],
}

PROPERTY_SETTERS = []
