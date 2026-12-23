# //// Neoffice — added file (no upstream equivalent). Where a buyer stands in the levels of the loyalty program.
"""The gauge of the shop. The levels are ERPNext's and the sums are those `earning.py` credits with: nothing is counted
here, only placed on a line and put into words."""

from frappe import _
from frappe.utils.data import flt

from commera.commera_loyalty.earning import get_rules
from commera.commera_loyalty.points import get_cart_company, say_money, say_points

BRONZE, SILVER, GOLD, PLATINUM, DIAMOND = "#B87A4B", "#A7A9AC", "#D3A63C", "#7F93A8", "#5BA3B5"
METALS = (BRONZE, SILVER, GOLD, PLATINUM, DIAMOND)


def get_metals(count: int) -> list[str]:
	"""One metal a level: gold is the top of a short program, finer ones come above it in a long one."""
	first = max(3 - count, 0)
	return [METALS[min(first + index, len(METALS) - 1)] for index in range(count)]


def get_share(steps: list[float], spent: float) -> float:
	"""How far along the line, in percent. Every level is the same length, filled in proportion inside it."""
	at = get_step(steps, spent)
	if at == len(steps) - 1:
		return 100.0
	inside = max(spent - steps[at], 0) / ((steps[at + 1] - steps[at]) or 1)
	return flt((at + min(inside, 1)) / (len(steps) - 1) * 100, 2)


def get_step(steps: list[float], spent: float) -> int:
	return max(index for index, step in enumerate(steps) if index == 0 or flt(spent, 2) >= flt(step, 2))


def get_standing(program, spent: float, added: float = 0, before: float | None = None) -> dict | None:
	"""The gauge of a buyer who spent `spent`, None for a program of one level. `added` is an order that is not billed
	yet; `before` is where he stood before the one that just was."""
	rules = get_rules(program)
	if len(rules) < 2:
		return None
	steps = [0.0, *[flt(rule.min_spent) for rule in rules[1:]]]
	metals = get_metals(len(rules))
	after = flt(spent + added, 2)
	at, to = get_step(steps, spent), get_step(steps, after)
	start = spent if before is None else before
	above = rules[to + 1] if to + 1 < len(rules) else None
	return {
		"levels": [
			{
				"name": rule.tier_name,
				"color": metals[index],
				"starts_at": say_money(steps[index], rounded=True) if index else _("from the first purchase"),
				"reached": index <= at,
			}
			for index, rule in enumerate(rules)
		],
		"name": rules[at].tier_name,
		"color": metals[at],
		"earns": get_rate(rules[at]),
		"is_top": at == len(rules) - 1,
		"share_before": get_share(steps, start),
		"share": get_share(steps, spent),
		"share_after": get_share(steps, after),
		"moved_up": get_step(steps, start) < at,
		# The level the order brings the buyer to, only when it is another one.
		"reaches": rules[to].tier_name if to > at else None,
		"left": say_money(steps[to + 1] - after) if above else None,
		"next": above.tier_name if above else None,
		"next_earns": get_rate(above) if above else None,
	}


def get_rate(rule) -> dict:
	"""What a level earns, in words: 1.5 points for CHF 1.00, or 1 point for CHF 10.00."""
	factor = flt(rule.collection_factor) or 1.0
	if factor > 1:
		return {"spent": say_money(factor), "points": say_points(1)}
	return {"spent": say_money(1), "points": say_points(flt(1 / factor, 2))}
