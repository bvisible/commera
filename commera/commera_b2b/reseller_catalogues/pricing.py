# //// Neoffice — added file (no upstream equivalent). What a reseller pays for each item, and what they sell it at.
"""Read on the reseller's own price list, never the shop's public price. The VAT is each item's own (a book at 2.6 %, a cup at
8.1 %), as the shop's cart takes it: one rate for everything would print a wrong price on half a catalogue."""

from decimal import Decimal

import frappe
from frappe.utils import flt

from commera import shop
from commera.commera_b2b.reseller_catalogues import choice
from commera.commera_b2b.reseller_catalogues.margins import (
	Margins,
	get_gain,
	get_selling_price,
	to_decimal,
)
from commera.localization.market_prices import MarketPrices
from commera.platform.store_config import get_store_company
from commera.shipping.free_delivery import get_group_rates, get_page_template, read_rates
from commera.taxes.service import are_prices_tax_inclusive

SWISS_RATE = 8.1
SALES_TEMPLATE = "Sales Taxes and Charges Template"


def get_standard_rate(company: str | None) -> float:
	"""The VAT of an item that has none of its own. A shop that charges none does not tell: the rate of its country then."""
	if company and (template := get_page_template(company)):
		return sum(rate for _account, rate in get_template_rates(template))
	country = frappe.get_cached_value("Company", company, "country") if company else None
	return SWISS_RATE if country in (None, "Switzerland", "Liechtenstein") else 0.0


def get_template_rates(template: str) -> list[tuple[str, float]]:
	rows = frappe.get_cached_doc(SALES_TEMPLATE, template).taxes
	return [(row.account_head, flt(row.rate)) for row in rows if row.charge_type == "On Net Total"]


def get_vat_rates(codes: list[str], company: str | None) -> dict[str, float]:
	"""{item: the percentage its price holds}: its own tax template, else the nearest of its groups, else the shop's.
	`free_delivery.get_tax_rate` for a whole catalogue: only an item that has a row of its own is read alone."""
	standard = get_standard_rate(company)
	template = get_page_template(company) if company else None
	if not template or not codes:
		return dict.fromkeys(codes, standard)
	rows = get_template_rates(template)
	groups = dict(
		frappe.get_all("Item", filters={"name": ["in", codes]}, fields=["name", "item_group"], as_list=True)
	)
	with_own = set(
		frappe.get_all(
			"Item Tax", filters={"parenttype": "Item", "parent": ["in", codes]}, pluck="parent", distinct=True
		)
	)
	rates = {}
	for code in codes:
		own = read_rates("Item", code, company) if code in with_own else None
		if own is None:
			own = get_group_rates(groups[code], company) if groups.get(code) else {}
		rates[code] = sum(flt(own.get(account, rate)) for account, rate in rows)
	return rates


def is_vat_on_items(company: str | None) -> bool:
	"""A shop may hold its rates on its items alone: its own template then says 0 for the account theirs fill."""
	template = get_page_template(company) if company else None
	accounts = [account for account, _rate in get_template_rates(template)] if template else []
	theirs = frappe.get_all("Item Tax Template", filters={"company": company, "disabled": 0}, pluck="name")
	filters = {"parent": ["in", theirs], "tax_type": ["in", accounts], "tax_rate": [">", 0]}
	return bool(accounts and theirs and frappe.db.exists("Item Tax Template Detail", filters))


class Pricing:
	"""The prices of one reseller in the shop of the request (`in_shop`), read as the reseller: the shop's taxes depend on
	who buys."""

	def __init__(self, customer: str, profile, shop_name: str | None = None):
		self.lists = MarketPrices.of(None).for_buyer(
			frappe.get_cached_doc("Customer", customer), shop.get_price_list(), shop_name or None
		)
		self.currency = self.lists.currency
		self.company = get_store_company()
		self.holds_vat = are_prices_tax_inclusive(self.company)
		self.standard_rate = get_standard_rate(self.company)
		self.rounding = profile.rounding
		# nothing to add where the shop charges this buyer none: the page then does not offer it
		self.charges_vat = bool(self.standard_rate) or is_vat_on_items(self.company)
		self.with_vat = bool(profile.with_vat and self.charges_vat)
		self.margins = Margins(profile.margins, profile.margin_percent, choice.get_lineage_reader())

	def read(self, codes: list[str]) -> dict[str, tuple[Decimal | None, float]]:
		"""{item: (what the reseller pays without VAT, its VAT)}; None for one no list of theirs prices."""
		sale, compare_at = self.lists.get_shown_rates(codes)
		rates = get_vat_rates(codes, self.company)
		found = {}
		for code in codes:
			price = self.lists.price(sale.get(code), compare_at.get(code))
			cost = to_decimal(price) if price else None  # a list that holds 0 prices nothing
			if cost is not None and self.holds_vat:
				cost /= 1 + to_decimal(rates[code]) / 100
			found[code] = (cost, rates[code])
		return found

	def sell(self, page, cost: Decimal | None, rate: float) -> dict:
		"""The price of one item of `page`, with where its margin comes from."""
		percent, kind, target = self.margins.find(page["name"], page["item_group"], page["brand"])
		selling = get_selling_price(cost, percent, self.rounding, rate, self.with_vat)
		return {
			"cost": cost,
			"vat_rate": rate,
			"percent": percent,
			"source": kind,
			"source_name": target,
			"selling": selling,
			"gain": get_gain(cost, selling, rate, self.with_vat),
		}
