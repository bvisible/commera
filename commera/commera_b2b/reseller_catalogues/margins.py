# //// Neoffice — added file (no upstream equivalent). A reseller's selling price: what they pay, a margin, a rounding.
"""What they pay without VAT, plus a margin, plus the VAT when their prices include it, rounded last. No database here: the
browser sends a percentage and a rounding, never a price. Amounts are Decimals, and half a step goes up, as a till rounds."""

from decimal import ROUND_HALF_UP, Decimal, InvalidOperation

ROUNDINGS = ("0.05", "0.10", "1.00", "none")
MIN_PERCENT, MAX_PERCENT = Decimal(0), Decimal(300)
CENT = Decimal("0.01")

# What a margin of its own can name, from what decides first.
PRODUCT, CATEGORY, BRAND = "Style Attribute Variant", "Item Group", "Brand"
KINDS = (PRODUCT, CATEGORY, BRAND)
MAX_RULES = 200
MAX_NAME = 140


class MarginRefused(ValueError):
	"""`reason` is a code that refusals.py words; `index` the row it is about."""

	def __init__(self, reason, index=None):
		super().__init__(reason)
		self.reason, self.index = reason, index


def to_decimal(value) -> Decimal:
	"""A finite Decimal of a number or a text. A float goes through str(): 0.1 stays 0.1."""
	try:
		number = Decimal(str(value).strip())
	except InvalidOperation:
		raise ValueError("not a number") from None
	if not number.is_finite():
		raise ValueError("not a finite number")
	return number


def clean_percent(value) -> Decimal:
	# Typed on a page: « 12,5 » is what a French keyboard writes.
	percent = to_decimal(value.replace(",", ".") if isinstance(value, str) else value)
	if not MIN_PERCENT <= percent <= MAX_PERCENT:
		raise ValueError("out of range")
	return percent


def round_price(amount: Decimal, rounding: str) -> Decimal:
	if rounding not in ROUNDINGS:
		raise ValueError("unknown rounding")
	if rounding == "none":
		return amount.quantize(CENT, ROUND_HALF_UP)
	step = Decimal(rounding)
	return ((amount / step).quantize(Decimal(1), ROUND_HALF_UP) * step).quantize(CENT)


def get_selling_price(
	cost: Decimal | None, percent, rounding: str, vat_rate, with_vat: bool
) -> Decimal | None:
	"""`cost`: what the reseller pays without VAT. None when the shop has no price for them: nothing to sell at."""
	if cost is None:
		return None
	price = to_decimal(cost) * (1 + clean_percent(percent) / 100)
	if with_vat:
		price *= 1 + to_decimal(vat_rate) / 100
	return round_price(price, rounding)


def get_gain(cost: Decimal | None, selling: Decimal | None, vat_rate, with_vat: bool) -> Decimal | None:
	"""What the reseller keeps on one piece, without VAT."""
	if cost is None or selling is None:
		return None
	net = selling / (1 + to_decimal(vat_rate) / 100) if with_vat else selling
	return (net - to_decimal(cost)).quantize(CENT, ROUND_HALF_UP)


def clean_rules(raw) -> list[dict]:
	"""[{kind, target, percent}] checked: a known kind, a name, a percentage in range, and one rule for a name (two would
	leave the printed price to the order of the rows)."""
	if raw in (None, ""):
		return []
	if not isinstance(raw, list | tuple):
		raise MarginRefused("not_a_list")
	if len(raw) > MAX_RULES:
		raise MarginRefused("too_many")
	clean, seen = [], set()
	for index, row in enumerate(raw):
		if not isinstance(row, dict) or row.get("kind") not in KINDS:
			raise MarginRefused("bad_kind", index)
		target = row.get("target")
		if not isinstance(target, str) or not target.strip() or len(target.strip()) > MAX_NAME:
			raise MarginRefused("bad_target", index)
		target = target.strip()
		try:
			percent = float(clean_percent(row.get("percent")))
		except ValueError:
			raise MarginRefused("bad_percent", index) from None
		if (row["kind"], target) in seen:
			raise MarginRefused("twice", index)
		seen.add((row["kind"], target))
		clean.append({"kind": row["kind"], "target": target, "percent": percent})
	return clean


class Margins:
	"""The margin of each product: its own, else that of its category (or of the nearest one above that has a margin),
	else that of its brand, else the one for all the rest."""

	def __init__(self, rules, default, get_lineage=None):
		self.default = float(default or 0)
		self.get_lineage = get_lineage or (lambda group: [group] if group else [])
		self.by_kind = {kind: {} for kind in KINDS}
		for rule in rules or ():
			self.by_kind[rule["kind"]][rule["target"]] = float(rule["percent"])

	def find(
		self, product: str | None, group: str | None, brand: str | None
	) -> tuple[float, str | None, str | None]:
		"""(the percentage, the kind and the name it comes from; None and None for the general margin)."""
		if product in self.by_kind[PRODUCT]:
			return self.by_kind[PRODUCT][product], PRODUCT, product
		for name in self.get_lineage(group):
			if name in self.by_kind[CATEGORY]:
				return self.by_kind[CATEGORY][name], CATEGORY, name
		if brand and brand in self.by_kind[BRAND]:
			return self.by_kind[BRAND][brand], BRAND, brand
		return self.default, None, None
