# //// Neoffice — added file (no upstream equivalent)
"""The fields of ours on a delivery option of the shop and on a Shipping Rule of the ERP (customizations.py reads them)."""

NEO_FIELDS = {
	# An ERP selling rule is a delivery option of the shop, priced by the rule itself.
	"Shipping Service": [
		{
			"fieldname": "custom_shipping_rule",
			"fieldtype": "Link",
			"label": "Shipping Rule",
			"insert_after": "backup_charge",
			"options": "Shipping Rule",
			"description": "The ERP Shipping Rule prices this option: weight, size, amount, countries and VAT.",
		},
		# The shops and customer groups an option is offered to; none means every one.
		{
			"fieldname": "neo_shops",
			# A plain Table: a Table MultiSelect needs a Link field in its child (commera_b2b/customizations.py).
			"fieldtype": "Table",
			"label": "Shops",
			"insert_after": "custom_shipping_rule",
			"options": "Commera Shop Link",
			"hidden": 1,
		},
		{
			"fieldname": "neo_customer_groups",
			"fieldtype": "Table MultiSelect",
			"label": "Customer Groups",
			"insert_after": "neo_shops",
			"options": "Commera Customer Group Link",
			"hidden": 1,
		},
		# The buyers of this option come to the shop: it is no delivery any more (shipping/collected.py).
		{
			"fieldname": "commera_collected_at",
			"fieldtype": "Link",
			"label": "Collected in Store at",
			"insert_after": "neo_customer_groups",
			"options": "Warehouse",
			"read_only": 1,
			"depends_on": "commera_collected_at",
			"description": "The buyers collect their order at this place: the option is not offered as a delivery.",
		},
	],
	# The merchant keeps a rule out of the shop without disabling it in the ERP.
	"Shipping Rule": [
		{
			"fieldname": "custom_offer_in_shop",
			"fieldtype": "Check",
			"label": "Offer in the Online Shop",
			"insert_after": "disabled",
			"default": "1",
		},
	],
}
