# //// Neoffice — added file (no upstream equivalent)
"""A new price for several products at once, in two steps: a preview that writes nothing and says every price before and
after, then the writing of those very prices, once. A price someone changed in between is left alone, and said."""

import frappe
from frappe import _
from frappe.utils import cstr, flt, format_date, nowdate

from commera.catalog.base_prices import get_sales_units
from commera.catalog.completeness import get_pages, get_sizes
from commera.catalog.pricing import (
	add_pricing_comment,
	get_base_price_rows_by_key,
	get_selling_price_lists,
	require_variant_pricing_permissions,
	upsert_item_prices,
)
from commera.localization.formatter import get_fraction_precision
from commera.platform.store_config import get_store_currency
from commera.webshop_catalog.storefront import get_on_request_item_codes

SET, RAISE, LOWER = "set", "raise", "lower"
MAX_RAISE = 500
MAX_PRICE = 10_000_000
PLAN_KEY = "commera:bulk_prices:{0}"
TAKEN_KEY = "commera:bulk_prices_taken:{0}"
PLAN_SECONDS = 30 * 60


def preview(products: list, mode: str, value, titles: dict) -> dict:
	"""Every price the change would write, kept under a name for `take_plan`. Writes no price."""
	change = get_change(mode, value)
	default_list, sale_list = get_selling_price_lists()
	pages = get_pages(products)
	sizes = get_sizes([page.name for own in pages.values() for page in own])
	own = {
		product: list(
			dict.fromkeys(code for page in pages.get(product, []) for code in sizes.get(page.name, []))
		)
		for product in products
	}
	codes = list({code for found in own.values() for code in found})
	rows = get_base_price_rows_by_key(codes, [default_list, sale_list])
	on_request, sales_units = get_on_request_item_codes(codes), get_sales_units(codes)
	plan, listed, aside = {}, [], []
	for product in products:
		row = {"item": product, "title": titles.get(product) or product}
		if not own[product]:
			aside.append(row | {"reason": _("It has no variant to sell.")})
			continue
		priced = [code for code in own[product] if code not in on_request]
		if not priced:
			aside.append(row | {"reason": _("Its price is on request.")})
			continue
		held = [
			rows[code, name] for code in priced for name in (default_list, sale_list) if (code, name) in rows
		]
		# Written on, a dated price takes the new one away with it on its last day.
		if ends := [found.valid_upto for found in held if found.valid_upto]:
			reason = _("One of its prices ends on {0}. Change it on its page.").format(format_date(min(ends)))
			aside.append(row | {"reason": reason})
			continue
		if unit := get_other_unit(priced, held, sales_units):
			reason = _("It is sold by {0} and priced by another unit. Change it on its page.").format(_(unit))
			aside.append(row | {"reason": reason})
			continue
		current = {
			code: {
				name: flt(rows[code, name].price_list_rate)
				for name in (default_list, sale_list)
				if (code, name) in rows
			}
			for code in priced
		}
		rates = [
			[code, name, rate]
			for code in priced
			for name, rate in change(current[code], default_list).items()
		]
		if not rates:
			aside.append(row | {"reason": _("It has no price yet.")})
			continue
		if any(rate <= 0 for *_key, rate in rates):
			aside.append(row | {"reason": _("Its price would fall to zero.")})
			continue
		after = {code: dict(held) for code, held in current.items()}
		for code, name, rate in rates:
			after[code][name] = rate
		changes = [[code, name, rate] for code, name, rate in rates if current[code].get(name) != rate]
		if changes:
			# Every price shown, the ones that stay too: a discount born since changes what the new price means.
			shown = [
				[code, name, current[code].get(name)] for code in priced for name in (default_list, sale_list)
			]
			plan[product] = {"shown": shown, "rates": changes}
		listed.append(
			row
			| {
				"before": get_range(current, default_list, sale_list),
				"after": get_range(after, default_list, sale_list),
				"crossed_before": get_crossed(current, default_list, sale_list),
				"crossed_after": get_crossed(after, default_list, sale_list),
				"loses_discount": bool(get_crossed(current, default_list, sale_list))
				and not get_crossed(after, default_list, sale_list),
				"unpriced": sum(1 for code in priced if not after[code]),
				"changes": bool(changes),
			}
		)
	name = frappe.generate_hash(length=20)
	kept = {
		"user": frappe.session.user,
		"day": nowdate(),
		"lists": [default_list, sale_list],
		"products": plan,
	}
	frappe.cache.set_value(PLAN_KEY.format(name), kept, expires_in_sec=PLAN_SECONDS)
	return {
		"preview": name if plan else None,
		"products": listed,
		"aside": aside,
		"price_lists": list(dict.fromkeys([default_list, sale_list])),
		"currency": get_store_currency(),
	}


def read_figure(value) -> float:
	"""The number asked, 0 for anything else: `flt` reads "2,5" as 25."""
	try:
		return float(value)
	except (TypeError, ValueError):
		return 0.0


def get_change(mode: str, value):
	"""What a size's rates become: a function of the rates it has, by price list."""
	value = read_figure(value)
	if mode == SET:
		rate = to_cash(value) if 0 < value <= MAX_PRICE else 0
		if rate <= 0:
			frappe.throw(_("Enter a price above zero."))
		# The price is what a shopper pays: a discounted price beside it takes the same rate, and the crossed-out one goes.
		return lambda rates, default_list: {name: rate for name in {default_list, *rates}}
	if mode not in (RAISE, LOWER):
		frappe.throw(_("Choose how the price changes."))
	most = MAX_RAISE if mode == RAISE else 99
	if not 0 < value <= most:
		frappe.throw(_("Enter a percentage above 0, and {0} at most.").format(most))
	factor = 1 + value / 100 if mode == RAISE else 1 - value / 100
	# Rounded to a coin, a small raise must not end below the price it raises.
	side = max if mode == RAISE else min
	return lambda rates, _default_list: {
		name: side(rate, to_cash(rate * factor)) for name, rate in rates.items()
	}


def get_other_unit(codes: list, rows: list, sales_units: dict) -> str | None:
	"""The unit the product is sold by when its price is not written, or would not be, in that unit."""
	priced = {cstr(row.item_code) for row in rows}
	differs = {cstr(row.item_code) for row in rows if flt(row.rate) != flt(row.price_list_rate)}
	return next(
		(
			sales_units[code]
			for code in codes
			if code in sales_units and (code in differs or code not in priced)
		),
		None,
	)


def to_cash(amount: float) -> float:
	"""The amount in the currency's own coins: CHF 21.37 is asked as CHF 21.35."""
	currency = get_store_currency()
	precision = get_fraction_precision(currency)
	coin = flt(frappe.get_cached_value("Currency", currency, "smallest_currency_fraction_value"))
	return flt(round(flt(amount, 6) / coin + 1e-9) * coin, precision) if coin > 0 else flt(amount, precision)


def get_paid(rates: dict, default_list: str, sale_list: str) -> float | None:
	return rates.get(sale_list, rates.get(default_list))


def get_range(rates_by_code: dict, default_list: str, sale_list: str) -> list | None:
	"""The lowest and the highest price a shopper pays; None when no size has one."""
	paid = [get_paid(rates, default_list, sale_list) for rates in rates_by_code.values()]
	paid = [rate for rate in paid if rate is not None]
	return [min(paid), max(paid)] if paid else None


def get_crossed(rates_by_code: dict, default_list: str, sale_list: str) -> list | None:
	"""The lowest and the highest crossed-out price; None when no size shows one."""
	crossed = [
		rates[default_list]
		for rates in rates_by_code.values()
		if rates.get(default_list, 0) > (get_paid(rates, default_list, sale_list) or 0)
	]
	return [min(crossed), max(crossed)] if crossed else None


def take_plan(name: str) -> dict:
	"""The preview, once: a second press, or a request sent again, finds it taken."""
	plan = frappe.cache.get_value(PLAN_KEY.format(name), use_local_cache=False) if name else None
	if (
		not plan
		or plan["user"] != frappe.session.user
		or plan["day"] != nowdate()
		or plan["lists"] != list(get_selling_price_lists())
	):
		frappe.throw(_("This preview is out of date. Look at the prices again."))
	taken = frappe.cache.make_key(TAKEN_KEY.format(name))
	# nosemgrep: frappe-cache-breaks-multitenancy  # the key is site-prefixed by make_key; set_value has no nx
	if not frappe.cache.set(name=taken, value=1, nx=True, ex=PLAN_SECONDS * 2):
		frappe.throw(_("These prices are already being changed."))
	return plan


def write_product_prices(product: str, values: dict) -> bool:
	"""The prices previewed for the product, unless one of them is no longer the one that was shown."""
	from commera.catalog.bulk_products import Aside

	require_variant_pricing_permissions(product)
	plan = values["plan"][product]
	rates = {(code, price_list): rate for code, price_list, rate in plan["rates"]}
	codes = list({code for code, *_rest in plan["shown"]})
	if get_on_request_item_codes(codes):
		raise Aside(_("Its price is on request."))
	rows = get_base_price_rows_by_key(codes, list({price_list for _code, price_list, _rate in plan["shown"]}))
	wanted = {}
	for code, price_list, shown in plan["shown"]:
		row, rate = rows.get((code, price_list)), rates.get((code, price_list))
		now = flt(row.price_list_rate) if row else None
		if now != shown and (rate is None or now != rate):
			raise Aside(_("Its price was changed since the preview."))
		if rate is not None and now != rate:
			wanted[code, price_list] = rate
	if not wanted:
		return False
	counts = upsert_item_prices(wanted, item_template=product)
	add_pricing_comment(product, counts)
	return True
