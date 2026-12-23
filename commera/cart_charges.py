import erpnext
import frappe
from frappe import _

# //// Neoffice — see get_cart_rule_options.
from frappe.model.document import Document
from frappe.utils.data import cstr, flt

from commera.discounts.allocations import get_allocations, get_discount_rows, get_price_discount_rows
from commera.shipping.base_class import RateItem
from commera.shipping.coverage import (
	get_store_shipping_rule,  # //// Neoffice — `delivers` replaces ships_to_address
)

# //// Neoffice — the VAT of a fee, and the refusal of a fee without one.
from commera.shipping.fee_vat import (
	drop_unchargeable_options,
	get_account_label,
	has_fee_vat,
	is_fee_vat_row,  # //// Neoffice
	is_vat_account,  # //// Neoffice
	split_fee_row,
)
from commera.shipping.item_specs import get_parcel_dimensions, get_shipping_specs

# //// Neoffice — see get_cart_parcels.
from commera.shipping.packing import get_packed_dimensions
from commera.shipping.pricing import get_charge_account as get_rule_account
from commera.shipping.pricing import get_charge_amount as get_option_charge_amount

# //// Neoffice — options priced by an ERP Shipping Rule.
from commera.shipping.pricing import has_delivery_options, has_rule_options, quote_services
from commera.shipping.rule_price import delivers, get_option_rows, get_option_rule
from commera.shipping.shown_total import get_judged_total  # //// Neoffice
from commera.shipping.utils import get_address_payload
from commera.tax_summary import get_tax_label, summarize_taxes
from commera.utils import (
	COD_CHARGE_DESCRIPTION,
	get_charge_account_head,
	get_cod_configuration,
	get_free_delivery,
)

# The Actual charge row the chosen option posts through, marked separately from template taxes.
DELIVERY_CHARGE_DESCRIPTION = "Delivery Charges"
CART_CHARGE_FIELD = "commera_cart_charge"
PLUGIN_FEE_FIELD = "commera_plugin_fee"
DEFAULT_ITEM_WEIGHT_KG = 0.5


def has_nothing_to_ship(quotation) -> bool:
	"""//// Neoffice — gift cards only: they travel by email."""
	from commera.commera_loyalty.sales import get_card_items

	items = quotation.get("items")
	cards = get_card_items() if items else set()
	return bool(cards) and all(row.item_code in cards for row in items)


def get_cart_shipping_options(quotation) -> dict:
	if not quotation or not quotation.items:
		return {"options": []}
	if has_nothing_to_ship(quotation):  # //// Neoffice
		return {"options": [], "nothing_to_ship": True}
	if quotation.custom_is_store_pickup:
		return {"options": [], "store_pickup": True}
	if not has_delivery_options():
		if is_delivery_unavailable(quotation):
			return {"options": [], "unavailable": True}
		return {"options": [], "connector_missing": True}
	if not quotation.shipping_address_name:
		return {"options": [], "address_missing": True}

	try:
		options = get_delivery_options(quotation)
	except Exception:
		frappe.log_error(title="Shipping options could not be quoted")
		return {"options": [], "unavailable": True}

	if not options and is_delivery_unavailable(quotation):
		return {"options": [], "unavailable": True}
	return {"options": options, "selected": quotation.custom_delivery_option}


def is_delivery_unavailable(quotation) -> bool:
	"""No delivery option is chosen, and the store's Shipping Rule does not deliver to the shipping address."""
	if quotation.custom_is_store_pickup or quotation.custom_delivery_option:
		return False
	if has_nothing_to_ship(quotation):  # //// Neoffice
		return False
	from commera.shipping.audience import is_shut_out  # //// Neoffice — see shipping/audience.py

	if is_shut_out(quotation):  # //// Neoffice — every option is kept to other shops or groups
		return True
	# //// Neoffice — every paid option was dropped for want of VAT: the cart is not delivered for free.
	if not has_fee_vat(quotation) and has_delivery_options() and get_cart_rule_options(quotation) == []:
		return True
	shipping_rule = get_store_shipping_rule()
	# //// Neoffice — with no store rule, ERP-rule options are the only price: a cart none covers is not delivered.
	if not shipping_rule:
		# No address yet is nothing to judge: None, unlike an empty list, is not a refusal.
		return has_rule_options() and get_cart_rule_options(quotation) == []
	return not delivers(quotation, shipping_rule)  # //// Neoffice — nor when the ERP cannot compute it


# //// Neoffice — the options of a cart, which may be a summary of it read without loading it.
def get_cart_rule_options(quotation) -> list[dict] | None:
	if not quotation.shipping_address_name:
		return None
	if not isinstance(quotation, Document):
		quotation = frappe.get_doc("Quotation", quotation.name)
	return get_delivery_options(quotation)


def get_delivery_options(quotation) -> list[dict]:
	from commera.checkout_hooks import apply_delivery_option_hooks

	options = apply_delivery_option_hooks(quotation, get_quoted_options(quotation), strict=False)
	return drop_unchargeable_options(quotation, options)  # //// Neoffice


def get_quoted_options(quotation) -> list[dict]:
	return quote_options(quotation)


def quote_options(quotation) -> list[dict]:
	"""Live-quote every enabled delivery option for this cart.

	No origin is passed: one shared origin drops every option to its backup charge across countries.
	"""
	return quote_services(
		None,
		get_address_payload(quotation.shipping_address_name),
		get_cart_parcels(quotation),
		get_cart_context(quotation),
		cod=False,
		shipping_rule=get_store_shipping_rule(),
		# //// Neoffice — the cart an ERP-rule option is priced from.
		quotation=quotation,
	)


def save_delivery_option(quotation, delivery_option: str | None) -> dict:
	from commera.checkout_state import checkout_write_lock

	with checkout_write_lock(quotation):
		return save_locked_delivery_option(quotation, delivery_option)


def save_locked_delivery_option(
	quotation, delivery_option: str | None, *, include_response: bool = True
) -> dict | None:
	from commera.checkout_state import save_cart_quotation
	from commera.plugin_events import get_handlers

	has_fee_hooks = bool(get_handlers("commera_hooks", "cart_fees"))
	if not delivery_option:
		clear_delivery_option(quotation, recalculate=False)
		save_cart_quotation(quotation)
		return get_delivery_summary(quotation) if include_response else None

	if quotation.custom_is_store_pickup:
		frappe.throw(_("This order is a store pickup, so it has no delivery option."))

	option = find_option(quotation, delivery_option)
	if option.get("phone_required") and not get_shipping_phone(quotation):
		frappe.throw(_("{0} needs a phone number on the shipping address.").format(option["title"]))
	apply_delivery_option(quotation, option, recalculate=has_fee_hooks)
	save_cart_quotation(quotation)
	quotation.flags.commera_charges_fresh = True
	return get_delivery_summary(quotation) if include_response else None


def apply_delivery_option(quotation, option: dict, *, recalculate: bool = True):
	from commera.checkout_hooks import apply_plugin_fees
	from commera.discounts.shipping import set_shipping_discount

	quotation.custom_delivery_option = option["title"]
	quotation.custom_delivery_charge = flt(option["amount"])
	quotation.custom_shipping_provider = option.get("provider")
	quotation.custom_shipping_service_code = option.get("service_code")
	set_shipping_discount(quotation, option)
	set_delivery_charge_row(quotation, flt(option["amount"]), option["title"], recalculate=recalculate)
	apply_plugin_fees(quotation)


def reprice_shipping_discount(quotation):
	# The option was priced on a prepaid cart; re-price it for the payment mode.
	if not quotation.custom_delivery_option:
		return
	from commera.discounts.shipping import apply_shipping_discounts

	option = {
		"title": quotation.custom_delivery_option,
		"amount": flt(quotation.custom_delivery_charge) + flt(quotation.custom_shipping_discount),
		"provider": quotation.custom_shipping_provider,
		"service_code": quotation.custom_shipping_service_code,
	}
	apply_delivery_option(quotation, apply_shipping_discounts(quotation, [option])[0])


def clear_delivery_option(quotation, *, recalculate: bool = True):
	from commera.discounts.shipping import set_shipping_discount

	quotation.custom_delivery_option = None
	quotation.custom_delivery_charge = 0
	quotation.custom_shipping_provider = None
	quotation.custom_shipping_service_code = None
	set_shipping_discount(quotation, None)
	remove_delivery_charge_row(quotation)
	drop_undeliverable_shipping_rule(quotation)
	if recalculate:
		quotation.calculate_taxes_and_totals()


def set_charges(quotation, *, recalculate: bool = True):
	from commera.checkout_hooks import apply_plugin_fees

	shipping_rule = frappe.get_cached_value("Commera Settings", "Commera Settings", "shipping_rule")
	if shipping_rule:
		remove_shipping_rule_row(quotation)
		# Left off where it does not deliver, so the cart still saves: payment then refuses the cart.
		# //// Neoffice — `delivers`: nor where the ERP cannot compute the rule (see rule_price.delivers).
		charged = not has_nothing_to_ship(quotation) and delivers(quotation, shipping_rule)  # //// Neoffice
		quotation.shipping_rule = shipping_rule if charged else None
		keep_shipping_rule_last(quotation)
		if recalculate:
			quotation.calculate_taxes_and_totals()
	apply_plugin_fees(quotation)


def get_charged_preview(quotation):
	"""An unsaved copy carrying the delivery charge payment will apply, which a saved cart may lack."""
	if (
		getattr(quotation.flags, "commera_charges_fresh", False)
		or quotation.custom_is_store_pickup
		or quotation.custom_delivery_option
	):
		return quotation
	from commera.plugin_events import get_handlers

	shipping_rule = frappe.get_cached_value("Commera Settings", "Commera Settings", "shipping_rule")
	if not shipping_rule and not quotation.shipping_rule and not get_handlers("commera_hooks", "cart_fees"):
		return quotation
	preview = frappe.get_doc(quotation.as_dict())
	set_charges(preview)
	return preview


def get_priced_checkout_summary(quotation) -> dict:
	"""Show the delivery charges payment applies without writing the cart."""
	preview = get_charged_preview(quotation)
	return _get_checkout_summary(preview, is_copy=(preview is not quotation))


def get_checkout_summary(quotation) -> dict:
	"""The charges payment will apply, priced on an unsaved copy so showing them never rewrites the cart."""
	return _get_checkout_summary(quotation, is_copy=False)


# //// Neoffice — what sits on top of the goods, read in one place by the cart's summary and by the discount test
# //// cart: both give the goods on the basis their prices are written in (a tax-inclusive price holds its tax).
def get_added_charges(charge_lines: dict) -> float:
	charges = charge_lines["shipping"] + charge_lines["cod_charge"]
	charges += sum(
		line["amount"]
		for line in charge_lines["taxes"] + charge_lines["plugin_fees"]
		if not line.get("included")
	)
	charges += charge_lines["loyalty"]  # //// Neoffice — below zero: the subtotal stays before the points
	return charges


def get_goods_total(quotation) -> float:
	"""The goods after every discount, before delivery, fees and the tax their prices do not hold."""
	charge_lines = get_charge_lines(quotation.taxes, quotation.shipping_rule, quotation)
	return flt(
		flt(quotation.grand_total) - get_added_charges(charge_lines), quotation.precision("grand_total")
	)


def get_charge_summary(quotation) -> dict:
	charge_lines = get_charge_lines(quotation.taxes, quotation.shipping_rule, quotation)
	charges = get_added_charges(charge_lines)
	discount_amount = flt(quotation.discount_amount)
	# Derived rather than read: with a Grand Total discount the stored net_total is already partly discounted.
	subtotal = flt(flt(quotation.grand_total) + discount_amount - charges, quotation.precision("grand_total"))
	line_discount = sum(flt(item.get("custom_code_discount")) * flt(item.qty) for item in quotation.items)
	return {
		"subtotal": subtotal,
		"items_total": flt(subtotal + line_discount, quotation.precision("grand_total")),
		"discounts": get_price_discount_rows(quotation),
		"shipping_discounts": get_discount_rows(get_allocations(quotation), ("Shipping",)),
		"shipping": charge_lines["shipping"],
		"cod_charge": charge_lines["cod_charge"],
		"plugin_fees": charge_lines["plugin_fees"],
		"taxes": charge_lines["taxes"],
		"tax_summary": charge_lines["tax_summary"],
		"discount_amount": discount_amount,
		"rounding_adjustment": flt(quotation.rounding_adjustment),
		"total": get_charge_amount(quotation),
		**get_free_delivery(quotation),
	}


def get_charge_lines(taxes, shipping_rule: str | None, quotation=None) -> dict:
	"""Use cart provenance for checkout and retain the historical order fallback without a quotation."""
	rule = get_shipping_rule_accounts(shipping_rule)
	charge_lines = {"shipping": 0.0, "cod_charge": 0.0, "plugin_fees": [], "taxes": []}
	charge_lines["loyalty"] = 0.0  # //// Neoffice — the points' line, listed with the discounts
	tax_lines = []
	payment_line = None  # //// Neoffice
	goods_labels = {}  # //// Neoffice — how each VAT account's line reads, for the VAT a fee holds
	fee_vat = []  # //// Neoffice — (account, amount) of those VAT rows
	abbr = get_company_abbr(quotation.company) if quotation else None
	for row in taxes:
		description = cstr(row.description).strip()
		kind = get_charge_line_kind(row, rule, quotation)
		amount = flt(row.tax_amount)
		# //// Neoffice — the VAT inside a fee, not a fee that is booked on a VAT account
		if kind in ("plugin", "cod", "shipping") and is_fee_vat_row(row):
			fee_vat.append((row.get("account_head"), amount))  # //// Neoffice
		if kind == "payment":
			# //// Neoffice — the payment fee and its VAT rows read as one line for the buyer.
			if payment_line is None:
				payment_line = {"description": description, "amount": amount}
				charge_lines["plugin_fees"].append(payment_line)
			else:
				payment_line["amount"] = flt(payment_line["amount"] + amount, 2)
			# //// Neoffice — its VAT is in what the buyer pays for it, so it is read with the goods' VAT too.
			if is_vat_account(row.get("account_head")):
				fee_vat.append((row.get("account_head"), amount))  # //// Neoffice
		elif kind == "plugin":
			fees = charge_lines["plugin_fees"]
			# //// Neoffice — the VAT row of a fee reads with it, as one line for the buyer.
			if fees and row.account_head and description.startswith(f"{fees[-1]['description']} - "):
				fees[-1]["amount"] = flt(fees[-1]["amount"] + amount, 2)
			else:
				fees.append({"description": description, "amount": amount})
		elif kind == "cod":
			charge_lines["cod_charge"] += amount
		elif kind == "shipping":
			charge_lines["shipping"] += amount
		elif kind == "loyalty":  # //// Neoffice
			charge_lines["loyalty"] += amount
		else:
			# //// Neoffice — the buyer reads the rate alone here too: "VAT 8.1% - Due" is the account's name
			label = tax_label(get_tax_label(description, row.get("account_head"), abbr))
			included = bool(row.get("included_in_print_rate"))
			if included:
				after_discount = row.get("tax_amount_after_discount_amount")
				# //// Neoffice — an order is read without its cart, and its discount counts all the same
				if after_discount is not None and (quotation is None or flt(quotation.discount_amount)):
					amount = flt(after_discount)
			tax_lines.append({"label": label, "amount": amount, "included": included})
			goods_labels.setdefault(row.get("account_head"), (label, tax_label(description)))  # //// Neoffice
			# //// Neoffice — the buyer reads the rate alone in `taxes`: no "(included)", no account suffix, no
			# empty line, one line per rate. Upstream lists each row under its own label with "(included)" and
			# keeps the buyer-facing grouping in `tax_summary`; both are returned.
			add_tax_line(charge_lines["taxes"], tax_label(description), amount, included)
	# //// Neoffice — a fee's VAT is in what the buyer pays for it: read with the goods' VAT, as included.
	for account, amount in fee_vat:
		name = tax_label(get_account_label(account))
		label, described = goods_labels.get(account) or (name, name)
		tax_lines.append({"label": label, "amount": amount, "included": True})
		add_tax_line(charge_lines["taxes"], described, amount, True)
	# //// Neoffice — one line per rate in the buyer's disclosure too (rows of one rate read as one)
	one_line_per_rate = []
	for line in tax_lines:
		add_tax_line(one_line_per_rate, line["label"], line["amount"], line["included"])
	charge_lines["tax_summary"] = summarize_taxes(
		[
			{"label": line["description"], "amount": line["amount"], "included": line.get("included", False)}
			for line in one_line_per_rate
		]
	)
	return charge_lines


# //// Neoffice — the VAT lines a buyer reads
def tax_label(description) -> str:
	"""The rate alone: an account name such as "2200 - VAT 8.1% - Due" reads "VAT 8.1%"."""
	name = cstr(description).strip()
	# //// Neoffice — a Swiss chart names its accounts by their number first
	named_rates = (part for part in name.split(" - ") if "%" in part and any(map(str.isalpha, part)))
	return next(named_rates, name)


def add_tax_line(lines: list[dict], label: str, amount: float, included: bool) -> None:
	"""None for a rate that takes nothing, one line for the rows of one rate."""
	if not flt(amount, 2):
		return
	for line in lines if "%" in label else []:
		if line["description"] == label and line.get("included", False) == included:
			line["amount"] = flt(line["amount"] + amount, 2)
			return
	lines.append({"description": label, "amount": amount, **({"included": True} if included else {})})


# //// Neoffice — end


def get_charge_amount(quotation) -> float:
	return flt(quotation.grand_total if quotation.is_rounded_total_disabled() else quotation.rounded_total)


def get_order_charge_lines(sales_order: str, shipping_rule: str | None) -> dict:
	return get_charge_lines(read_order_taxes([sales_order]).get(cstr(sales_order), []), shipping_rule)


def read_order_taxes(order_names: list) -> dict[str, list]:
	taxes_by_order = {}
	# //// Neoffice — the mark of a payment fee row is the theme's field: read where the theme is.
	fee_mark = (
		["is_payment_fee"] if frappe.get_meta("Sales Taxes and Charges").has_field("is_payment_fee") else []
	)
	for row in frappe.get_all(
		"Sales Taxes and Charges",
		filters={"parent": ["in", [cstr(name) for name in order_names]], "parenttype": "Sales Order"},
		fields=[
			"parent",
			"description",
			"charge_type",
			"account_head",
			"cost_center",
			"tax_amount",
			"tax_amount_after_discount_amount",  # //// Neoffice — the VAT an order's buyer pays
			"included_in_print_rate",
			PLUGIN_FEE_FIELD,
			CART_CHARGE_FIELD,
			*fee_mark,  # //// Neoffice — tells a payment fee row from a tax
		],
		order_by="idx asc",
	):
		taxes_by_order.setdefault(cstr(row.parent), []).append(row)
	return taxes_by_order


def clear_pickup_charges(quotation):
	quotation.taxes = [
		row for row in quotation.taxes if get_cart_charge_kind(row, quotation) in (None, "plugin")
	]
	quotation.shipping_rule = None
	reindex_taxes(quotation)
	quotation.calculate_taxes_and_totals()


def get_cod_charge(quotation) -> float:
	"""The fee and its threshold are in company currency, as a Shipping Rule's amounts are."""
	applicable_below, cod_charge = get_cod_configuration()
	conversion_rate = flt(quotation.conversion_rate) or 1.0
	base_amount = flt(get_charge_amount(quotation) * conversion_rate, quotation.precision("base_grand_total"))
	if not applicable_below or not cod_charge or flt(applicable_below) < base_amount:
		return 0.0
	return flt(flt(cod_charge) / conversion_rate, quotation.precision("tax_amount", "taxes"))


# //// Neoffice — a fee for paying on delivery waits for the VAT of a Shipping Rule.
def is_cod_chargeable(quotation) -> bool:
	if not quotation or has_fee_vat():
		return True
	# Only then is the cart read: it can be a summary of it, and a sale abroad needs no VAT.
	if not isinstance(quotation, Document):
		quotation = frappe.get_doc("Quotation", quotation.name)
	return has_fee_vat(quotation) or not get_cod_charge(quotation)


def add_cod_charge(quotation, cod_charge: float, account_head: str | None):
	quotation.taxes = [row for row in quotation.taxes if get_cart_charge_kind(row, quotation) != "cod"]
	reindex_taxes(quotation)
	# //// Neoffice — the fee and, on rows of its own, the VAT it includes.
	for row in split_fee_row(
		quotation,
		{
			"doctype": "Sales Taxes and Charges",
			"description": COD_CHARGE_DESCRIPTION,
			CART_CHARGE_FIELD: "cod",
			"charge_type": "Actual",
			"account_head": account_head,
			# As saving fills it, so the cart preview prices the same rows as the placed order.
			"cost_center": erpnext.get_default_cost_center(quotation.company),
			"tax_amount": cod_charge,
			# ERPNext's validate_inclusive_tax refuses an inclusive Actual charge; pinned against a site default of 1.
			"included_in_print_rate": 0,
		},
	):
		quotation.append("taxes", row)  # //// Neoffice
	keep_shipping_rule_last(quotation)
	quotation.calculate_taxes_and_totals()


def set_delivery_charge_row(quotation, amount: float, title: str, *, recalculate: bool = True):
	"""Replace the delivery fee with an Actual charge row for the chosen option.

	The Shipping Rule's row is dropped first: clearing only the link leaves its tax row and double-charges.
	"""
	remove_shipping_rule_row(quotation)
	quotation.shipping_rule = None
	remove_delivery_charge_row(quotation)

	if amount > 0:
		# //// Neoffice — an ERP-rule option posts the rows its rule writes: its account, and its VAT.
		# A fee no rule priced carries the VAT of the store's rule.
		rows = get_option_rows(quotation, title, amount) or split_fee_row(
			quotation,
			{  # //// Neoffice — the fee's row, now split by split_fee_row into fee and VAT rows
				"description": f"{DELIVERY_CHARGE_DESCRIPTION} - {title}",
				"account_head": get_charge_account(get_store_shipping_rule()),
				"tax_amount": amount,
			},
		)
		# //// Neoffice — one row, or the rows of the ERP rule.
		for row in rows:
			quotation.append(
				"taxes",
				{
					"doctype": "Sales Taxes and Charges",
					CART_CHARGE_FIELD: "delivery",
					"charge_type": "Actual",
					# ERPNext refuses an inclusive Actual charge, and a site default of 1 would fail checkout.
					"included_in_print_rate": 0,
					**row,
				},
			)

	if recalculate:
		quotation.calculate_taxes_and_totals()


def remove_delivery_charge_row(quotation):
	quotation.taxes = [row for row in quotation.taxes if get_cart_charge_kind(row, quotation) != "delivery"]
	reindex_taxes(quotation)


def remove_shipping_rule_row(quotation):
	"""Remove only the row Commera added, even if a template uses the same account."""
	quotation.taxes = [
		row for row in quotation.taxes if get_cart_charge_kind(row, quotation) != "shipping_rule"
	]
	reindex_taxes(quotation)


def keep_shipping_rule_last(quotation):
	"""ERPNext's Shipping Rule sets the last Actual row on its account. Add the rule's own row if missing and move
	it last, so a COD fee, app fee or template tax on that account keeps its amount."""
	if not quotation.shipping_rule:
		return
	shipping_rows = [
		row for row in quotation.taxes if get_cart_charge_kind(row, quotation) == "shipping_rule"
	]
	if not shipping_rows:
		existing_rows = quotation.taxes
		quotation.taxes = []
		try:
			frappe.get_cached_doc("Shipping Rule", quotation.shipping_rule).apply(quotation)
			shipping_rows = quotation.taxes
			for row in shipping_rows:
				row.set(CART_CHARGE_FIELD, "shipping_rule")
		finally:
			quotation.taxes = existing_rows
	quotation.taxes = [row for row in quotation.taxes if row not in shipping_rows] + shipping_rows
	reindex_taxes(quotation)


def is_cart_charge(row, quotation) -> bool:
	return bool(get_cart_charge_kind(row, quotation))


def get_cart_charge_kind(row, quotation) -> str | None:
	"""Recognize saved legacy charges without claiming the applied template's rows."""
	if row.get(PLUGIN_FEE_FIELD):
		return "plugin"
	# //// Neoffice — the rows of a payment fee (neoffice_theme.payment_fee): the method's surcharge or the terms' fee.
	if row.get("is_payment_fee"):
		return "payment"
	if marker := row.get(CART_CHARGE_FIELD):
		return None if marker == "tax_template" else marker
	if is_applied_template_row(row, quotation):
		return None
	if row.charge_type != "Actual":
		return None
	description = cstr(row.description).strip()
	from commera.checkout_hooks import get_plugin_fee_rows
	from commera.plugin_events import get_handlers

	fees = get_plugin_fee_rows(quotation, get_handlers("commera_hooks", "cart_fees"), strict=False)
	if any(row.account_head == fee["account_head"] and description == fee["description"] for fee in fees):
		return "plugin"
	rule_name = quotation.shipping_rule or get_store_shipping_rule()
	rule = get_shipping_rule_accounts(rule_name)
	if rule and row.account_head == rule.account:
		label = frappe.get_cached_value("Shipping Rule", rule_name, "label")
		if description == cstr(label).strip():
			return "shipping_rule"
	charge_account = frappe.get_cached_value("Commera Settings", "Commera Settings", "charge_account_head")
	if row.account_head == (get_rule_account(get_store_shipping_rule()) or charge_account):
		if description.startswith(f"{DELIVERY_CHARGE_DESCRIPTION} - "):
			return "delivery"
	if row.account_head == charge_account and description == COD_CHARGE_DESCRIPTION.strip():
		return "cod"
	return None


def is_applied_template_row(row, quotation) -> bool:
	"""Consume each template match once, in quotation order, excluding marked charges."""
	from commera.cart_taxes import get_template_rows

	remaining = get_template_rows(quotation.taxes_and_charges)
	for candidate in quotation.taxes:
		if candidate.get(PLUGIN_FEE_FIELD) or candidate.get(CART_CHARGE_FIELD) not in (
			None,
			"",
			"tax_template",
		):
			continue
		for index, tax in enumerate(remaining):
			if matches_tax_row(candidate, tax):
				remaining.pop(index)
				if candidate is row:
					return True
				break
		if candidate is row:
			return False
	return False


def matches_tax_row(row, tax) -> bool:
	amount = "tax_amount" if row.charge_type == "Actual" else "rate"
	return all(
		row.get(key) == tax.get(key) for key in ("account_head", "charge_type", "description")
	) and flt(row.get(amount)) == flt(tax.get(amount))


def get_charge_line_kind(row, rule, quotation=None) -> str:
	description = cstr(row.description).strip()
	if row.get(
		"is_payment_fee"
	):  # //// Neoffice — the payment method's surcharge, on a cart, an order, an invoice
		return "payment"
	kind = get_cart_charge_kind(row, quotation) if quotation else row.get(CART_CHARGE_FIELD)
	if kind == "loyalty":  # //// Neoffice — the shopper's points (commera_loyalty)
		return "loyalty"
	if kind == "plugin" or (quotation is None and row.get(PLUGIN_FEE_FIELD)):
		return "plugin"
	if kind == "cod" or (quotation is None and description == COD_CHARGE_DESCRIPTION.strip()):
		return "cod"
	if kind in ("delivery", "shipping_rule") or (
		quotation is None
		and (description.startswith(DELIVERY_CHARGE_DESCRIPTION) or is_shipping_rule_row(row, rule))
	):
		return "shipping"
	return "tax"


def get_shipping_rule_accounts(shipping_rule: str | None):
	if not shipping_rule:
		return None
	return frappe.get_cached_value("Shipping Rule", shipping_rule, ["account", "cost_center"], as_dict=True)


def is_shipping_rule_row(row, rule) -> bool:
	return bool(
		rule
		and row.charge_type == "Actual"
		and row.account_head == rule.account
		and row.cost_center == rule.cost_center
	)


def reprice_selected_option(quotation) -> bool:
	"""Re-apply the stored delivery option to the cart, as it stands now.

	Returns whether an option was applied, so the caller can fall back to the flat Shipping Rule.
	"""
	if not quotation.custom_delivery_option:
		return False

	from commera.checkout_hooks import apply_delivery_option_hooks
	from commera.checkout_state import CheckoutPriceChangedError
	from commera.shipping.audience import is_kept_from  # //// Neoffice

	options = get_quoted_options(quotation)
	# //// Neoffice — an ERP-rule option outside its brackets is gone: it has no stored price to fall back on.
	# //// Neoffice — nor has an option now kept to other shops or groups.
	if (
		not any(option["title"] == quotation.custom_delivery_option for option in options)
		and not get_option_rule(quotation.custom_delivery_option)
		and not is_kept_from(quotation, quotation.custom_delivery_option)
	):
		# No longer quotable for this address, so fall back to its stored price rather than lose the charge.
		amount = get_option_charge_amount(
			quotation.custom_delivery_option,
			get_cart_context(quotation),
			# Before its shipping discount, which the hooks below take off again.
			quoted_amount=flt(quotation.custom_delivery_charge) + flt(quotation.custom_shipping_discount),
			shipping_rule=get_store_shipping_rule(),
		)
		options = [
			*options,
			{
				"title": quotation.custom_delivery_option,
				"amount": amount,
				"provider": quotation.custom_shipping_provider,
				"service_code": quotation.custom_shipping_service_code,
			},
		]

	options = apply_delivery_option_hooks(quotation, options, strict=bool(quotation.flags.strict_plugin_fees))
	options = drop_unchargeable_options(quotation, options)  # //// Neoffice
	for option in options:
		if option["title"] == quotation.custom_delivery_option:
			apply_delivery_option(quotation, option)
			return True

	frappe.throw(
		_("Your delivery option is no longer available. Please choose another one."),
		title=_("Delivery Option Changed"),
		exc=CheckoutPriceChangedError,
	)


def copy_delivery_option_to_order(quotation_name: str, sales_order) -> None:
	"""Carry the paid-for delivery choice onto the Sales Order, so fulfilment books that exact service."""
	choice = frappe.db.get_value(
		"Quotation",
		quotation_name,
		[
			"custom_delivery_option",
			"custom_delivery_charge",
			"custom_shipping_provider",
			"custom_shipping_service_code",
		],
		as_dict=True,
	)
	if not (choice and choice.custom_delivery_option):
		return

	sales_order.custom_delivery_option = choice.custom_delivery_option
	sales_order.custom_delivery_charge = flt(choice.custom_delivery_charge)
	sales_order.custom_shipping_provider = choice.custom_shipping_provider
	sales_order.custom_shipping_service_code = choice.custom_shipping_service_code


def reindex_taxes(quotation):
	for index, row in enumerate(quotation.taxes, start=1):
		row.idx = index


def get_charge_account(shipping_rule: str | None) -> str:
	"""The store Shipping Rule's account when it has one, else the store's charge account head."""
	return get_rule_account(shipping_rule) or get_charge_account_head()


def get_delivery_summary(quotation) -> dict:
	return {
		"delivery_option": quotation.custom_delivery_option,
		"delivery_charge": flt(quotation.custom_delivery_charge),
		"grand_total": get_charge_amount(quotation),
		"currency": quotation.currency,
		"checkout_summary": get_priced_checkout_summary(quotation),
	}


def drop_undeliverable_shipping_rule(quotation):
	"""A new address can be outside the rule's countries, and ERPNext's Shipping Rule throws on every
	recalculation then. Checkout refuses payment instead: see is_delivery_unavailable."""
	if quotation.shipping_rule and not delivers(quotation, quotation.shipping_rule):  # //// Neoffice
		remove_shipping_rule_row(quotation)
		quotation.shipping_rule = None


def get_cart_context(quotation) -> dict:
	items = get_cart_items(quotation)
	customer = quotation.party_name if quotation.quotation_to == "Customer" else None
	return {
		"currency": quotation.currency,
		"conversion_rate": flt(quotation.conversion_rate) or 1.0,
		"base_net_total": flt(quotation.base_net_total),
		"judged_total": get_judged_total(quotation),  # //// Neoffice — see shipping/shown_total.py
		"net_total": flt(quotation.net_total),
		"grand_total": flt(quotation.grand_total),
		"discount_amount": flt(quotation.discount_amount),
		"weight": get_items_weight(items),
		"declared_value": flt(quotation.net_total),
		"items": items,
		"customer": customer,
		"customer_group": frappe.get_cached_value("Customer", customer, "customer_group")
		if customer
		else None,
		"locale": frappe.local.lang,
	}


def get_items_weight(items: list[RateItem]) -> float:
	return flt(sum(item.qty * (item.weight or DEFAULT_ITEM_WEIGHT_KG) for item in items), 3)


def get_cart_items(quotation, specs: dict | None = None) -> list[RateItem]:
	if not quotation.items:
		return []
	specs = specs if specs is not None else get_cart_specs(quotation)
	return [get_rate_item(item, specs.get(cstr(item.item_code))) for item in quotation.items]


def get_cart_specs(quotation) -> dict[str, dict]:
	return get_shipping_specs({cstr(item.item_code) for item in quotation.items})


def get_rate_item(item, specs) -> RateItem:
	return RateItem(
		item_code=item.item_code,
		item_name=cstr(item.item_name),
		product=(specs and specs["variant_of"]) or item.item_code,
		qty=abs(flt(item.qty)),
		weight=specs["weight"] if specs else 0.0,
		rate=flt(item.rate),
	)


def get_cart_parcels(quotation) -> list[dict]:
	specs = get_cart_specs(quotation)
	return [
		{
			**get_parcel_dimensions(list(specs.values())),
			# //// Neoffice — the parcel the ERP packs the cart into, when every line has its size.
			**get_packed_dimensions(quotation, specs),
			"weight": get_items_weight(get_cart_items(quotation, specs)) or DEFAULT_ITEM_WEIGHT_KG,
			"count": 1,
		}
	]


def get_shipping_phone(quotation) -> str | None:
	address = quotation.shipping_address_name or quotation.customer_address
	return (address and frappe.db.get_value("Address", address, "phone")) or quotation.contact_mobile


def find_option(quotation, delivery_option: str) -> dict:
	for option in get_delivery_options(quotation):
		if option["title"] == delivery_option:
			return option
	frappe.throw(_("Delivery option {0} is not available for this address.").format(delivery_option))


def get_company_abbr(company: str | None) -> str | None:
	return frappe.get_cached_value("Company", company, "abbr") if company else None


def has_payment_conditioned_discounts(quotation) -> bool:
	from commera.discounts.selection import get_candidates

	return any((s.discount.payment_condition or "Any") != "Any" for s in get_candidates(quotation))


def _get_checkout_summary(quotation, *, is_copy: bool = False) -> dict:
	preview = quotation

	def ensure_copy():
		nonlocal preview, is_copy
		if not is_copy:
			preview = frappe.get_doc(preview.as_dict())
			is_copy = True

	if preview.custom_is_store_pickup:
		ensure_copy()
		clear_pickup_charges(preview)
	# //// Neoffice — a surcharge left by an earlier choice is not the page's total; each method shows its own.
	from commera.commera_b2b.method_rules import (
		get_installment_plans,
		get_method_fee_summaries,
		remove_method_fee,
	)
	from commera.commera_loyalty.buyer import get_state_at_checkout  # //// Neoffice — see `loyalty` below

	if any(row.get("is_payment_fee") for row in preview.taxes):
		ensure_copy()
		remove_method_fee(preview)
	summary = get_charge_summary(preview)
	# //// Neoffice — the loyalty points this total takes and earns, its delivery and fees counted as the invoice will.
	summary["loyalty"] = get_state_at_checkout(preview)
	# //// Neoffice — what each method with a surcharge adds to the total.
	method_fees = get_method_fee_summaries(preview, summary["total"])

	# A prepaid-only discount drops off, and a cash-on-delivery one comes on, before the fee is judged.
	payment_conditioned = has_payment_conditioned_discounts(preview)
	if payment_conditioned:
		from commera.discounts.pricing import refresh_code_discounts

		ensure_copy()
		preview.flags.commera_payment_kind = "cod"
		reprice_shipping_discount(preview)
		refresh_code_discounts(preview)
	cod_charge = get_cod_charge(preview)
	if cod_charge:
		ensure_copy()
		account_head = frappe.get_cached_value("Commera Settings", "Commera Settings", "charge_account_head")
		add_cod_charge(preview, cod_charge, account_head)
	if payment_conditioned or cod_charge:
		summary["cash_on_delivery"] = get_charge_summary(preview)
		summary["cash_on_delivery"]["loyalty"] = get_state_at_checkout(preview)  # //// Neoffice
	else:
		summary["cash_on_delivery"] = dict(summary)
	from commera.discounts.selection import get_discount_codes

	if get_discount_codes(preview):
		from commera.commera_ecommerce.doctype.commera_cart.commera_cart import get_code_states

		summary["cash_on_delivery"]["discount_codes"] = get_code_states(preview)
	summary["method_fees"] = method_fees  # //// Neoffice
	summary["installment_plans"] = get_installment_plans(preview)  # //// Neoffice — an invoice paid in parts
	return summary
