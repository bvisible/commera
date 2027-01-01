# //// Neoffice — added file (no upstream equivalent)
"""The VAT inside a fee the buyer pays for delivery, as the store's Shipping Rule writes it on a sales document.

A fee priced by an ERP rule carries its own VAT rows. Every other fee (a rate of the shop, a carrier's quote,
cash on delivery, a plugin's fee) reached the books whole, on the charge account, with no VAT.
"""

import frappe
from frappe.utils.data import cint, cstr, flt

from commera.platform.store_config import get_store_company
from commera.shipping.coverage import get_store_shipping_rule, ships_to
from commera.shipping.pricing import (
	UNPRICEABLE,
	get_covering_band,
	get_enabled_services,
	get_rule_bands,
	get_shipping_rule,
	price_service,
)
from commera.shipping.providers import get_enabled_profiles, is_offline_provider
from commera.shipping.rates import get_open_rate_profiles
from commera.shipping.rule_price import get_option_rule
from commera.shipping.shown_total import CONSTRAINTS


def split_fee_row(quotation, row: dict) -> list[dict]:
	"""The fee without its VAT, then one row per rate: the buyer pays what was shown."""
	rates = get_fee_vat_rates(quotation)
	total_rate = sum(rate for _account, rate in rates)
	if not total_rate:
		return [row]
	precision = quotation.precision("grand_total")
	net = flt(row["tax_amount"]) / (1 + total_rate / 100)
	vat_rows = [
		{
			**row,
			"account_head": account,
			"description": f"{cstr(row['description']).strip()} - {get_account_label(account)} ({rate}%)",
			"tax_amount": flt(net * rate / 100, precision),
		}
		for account, rate in rates
	]
	amount = flt(flt(row["tax_amount"]) - sum(vat["tax_amount"] for vat in vat_rows), precision)
	return [{**row, "tax_amount": amount}, *vat_rows]


def split_quote_fee_row(quotation, row: dict) -> list[dict]:
	"""A quote's typed fee: the store rule's VAT, else the goods' own, rate by rate (taxes computed first)."""
	rows = split_fee_row(quotation, row)
	if len(rows) > 1 or is_sale_abroad(quotation):
		return rows
	goods = [
		(tax.account_head, flt(tax.tax_amount_after_discount_amount))
		for tax in quotation.taxes
		if tax.charge_type == "On Net Total" and is_vat_account(tax.account_head)
	]
	gross = flt(quotation.net_total) + sum(amount for _account, amount in goods)
	if gross <= 0:
		return rows
	precision = quotation.precision("grand_total")
	vat_rows = [
		{
			**row,
			"account_head": account,
			"description": f"{cstr(row['description']).strip()} - {get_account_label(account)}",
			"tax_amount": flt(flt(row["tax_amount"]) * amount / gross, precision),
		}
		for account, amount in goods
		if amount
	]
	net = flt(flt(row["tax_amount"]) - sum(vat["tax_amount"] for vat in vat_rows), precision)
	return [{**row, "tax_amount": net}, *vat_rows]


def is_fee_vat_row(row) -> bool:
	"""A VAT row split off a fee names its VAT account; a fee merely booked on such an account does not."""
	account = row.get("account_head")
	return is_vat_account(account) and f" - {get_account_label(account)}" in cstr(row.get("description"))


def is_vat_account(account: str | None) -> bool:
	return bool(account) and frappe.get_cached_value("Account", account, "account_type") == "Tax"


def get_fee_vat_rates(quotation) -> list[tuple[str, float]]:
	"""(VAT account, rate) pairs of the template on the store's Shipping Rule, none for a sale abroad."""
	rule_name = get_store_shipping_rule()
	if not rule_name:
		return []
	rule = frappe.get_cached_doc("Shipping Rule", rule_name)
	template = rule.get("taxable_account")  # a field of our ERPNext fork
	if not template or rule.company != quotation.company or is_sale_abroad(quotation):
		return []
	rows = frappe.get_cached_doc("Item Tax Template", template).taxes
	return [(row.tax_type, flt(row.tax_rate)) for row in rows if flt(row.tax_rate) > 0]


def has_fee_vat(quotation=None) -> bool:
	"""Whether a fee no ERP rule priced can be charged: the books know its VAT, or the sale bears none."""
	if quotation and is_sale_abroad(quotation):
		return True
	# A stock ERPNext's Shipping Rule writes no VAT on anyone's delivery: there is nothing to ask for.
	if not frappe.get_meta("Shipping Rule").has_field("taxable_account"):
		return True
	rule_name = get_store_shipping_rule()
	if not rule_name:
		return False
	rule = frappe.get_cached_doc("Shipping Rule", rule_name)
	# A guest's cart is read as a summary with no company: the store's own answers for it.
	company = (quotation and quotation.get("company")) or frappe.db.get_single_value(
		"Commera Settings", "company"
	)
	return bool(rule.get("taxable_account")) and rule.company == company


def waits_for_vat(title: str, amount) -> bool:
	"""An option an ERP rule priced brings its own VAT and a free one needs none; the others need the store's."""
	return flt(amount) > 0 and not get_option_rule(title)


def drop_unchargeable_options(quotation, options: list[dict]) -> list[dict]:
	if has_fee_vat(quotation):
		return options
	return [row for row in options if not waits_for_vat(row["title"], row.get("amount"))]


def get_fee_vat_gap() -> dict | None:
	"""For the shop's admin: the rule to complete, while the checkout keeps back a price for want of it."""
	if has_fee_vat() or not any(waits_for_vat(title, amount) for title, amount in get_prices_on_offer()):
		return None
	return {"rule": get_store_shipping_rule()}


def get_prices_on_offer() -> list[tuple[str, float]]:
	"""(option, amount) at each step of the store's rule, by the checkout's own pricing. A carrier names its price to a
	cart alone: any amount stands for it."""
	bands_by_option = get_rule_bands(get_shipping_rule(get_store_shipping_rule()))
	carriers = {name for name in get_enabled_profiles() if not is_offline_provider(name)}
	prices = [(profile, 1.0) for profile in get_open_rate_profiles()]
	for option in get_enabled_services():
		bands = bands_by_option.get(option["name"], [])
		quote = {"amount": 1.0} if option.get("provider") in carriers else None
		edges = {0.0, *(flt(edge) for band in bands for edge in (band.from_value, band.to_value))}
		for value in {edge + 0.01 for edge in edges} | (edges - {0.0}):
			priced = price_service(option, quote, {}, get_covering_band(bands, value))
			if priced is not UNPRICEABLE:
				prices.append((option["title"], priced[0]))
	return prices


def get_rules_without_vat(names: list[str]) -> set[str]:
	"""For the shop's admin: the ERP rules among these that ask buyers a price and write no VAT on it. They stay offered."""
	# The taxes import the cart's charges, which import this module.
	from commera.taxes.service import is_store_tax_enabled

	company = get_store_company()
	if not names or not frappe.get_meta("Shipping Rule").has_field("taxable_account"):
		return set()
	# A company without VAT writes none on its goods either.
	if not is_store_tax_enabled(company):
		return set()
	# What prices an option at checkout (rule_price.get_shop_rule).
	in_use = {"shipping_rule_type": "Selling", "disabled": 0, "company": company, "custom_offer_in_shop": 1}
	filters = {**in_use, "name": ["in", names], "taxable_account": ["is", "not set"]}
	home = frappe.get_cached_value("Company", company, "country")
	bare = frappe.get_all("Shipping Rule", filters, pluck="name")
	return {name for name in bare if ships_to(name, home) and asks_a_price(name)}


def asks_a_price(rule_name: str) -> bool:
	rule = frappe.get_cached_doc("Shipping Rule", rule_name)
	if rule.calculate_based_on == "Fixed":
		return flt(rule.shipping_amount) > 0
	table = "condition_multiple_constraints" if rule.calculate_based_on == CONSTRAINTS else "conditions"
	bands = rule.get(table) or []
	return any(flt(row.shipping_amount) > 0 and not cint(row.get("free_shipping")) for row in bands)


def is_sale_abroad(quotation) -> bool:
	"""Transport that goes with an export is exempt, as our fork's Shipping Rule has it (maintenance#969)."""
	category = quotation.get("tax_category")
	if not category or not frappe.get_meta("Tax Category").has_field("vat_foreign"):
		return False
	return bool(frappe.db.get_value("Tax Category", category, "vat_foreign"))


def get_account_label(account: str) -> str:
	return cstr(frappe.get_cached_value("Account", account, "account_name")) or account
