# //// Neoffice — added file (no upstream equivalent). The loyalty program as the merchant sets it.
"""One screen over ERPNext's own Loyalty Program, the one the till and the desk credit with. The merchant says what one
unit of money earns, ERPNext keeps what one point costs. What the shop shows of it is in Commera Loyalty Settings."""

from collections import Counter

import erpnext
import frappe
from frappe import _
from frappe.query_builder.functions import Coalesce, Sum
from frappe.utils.data import add_days, cint, cstr, flt, getdate, today

from commera.commera_loyalty.earning import get_level, get_rules
from commera.commera_loyalty.levels import get_metals, get_standing
from commera.commera_loyalty.points import SETTINGS, get_cart_company, say_money

A_HUNDRED = 100  # the merchant says what a hundred points are worth: one point is less than a coin
DAYS, MONTHS = 365, 12
LEVELS_AT_MOST, POINTS_AT_MOST = 6, 1000
OF_THE_PROGRAM = {"enabled", "worth", "valid_months", "levels", "account"}


def get_settings() -> dict:
	settings, company, program = frappe.get_cached_doc(SETTINGS), get_cart_company(), get_shop_program()
	running = program is not None and not is_over(program)
	return {
		"enabled": running and bool(cint(settings.enabled)),
		# The till credits with the same program: the shop's switch alone does not say that nobody earns.
		"earned_elsewhere": running and not cint(settings.enabled),
		"program": program and program.name,
		"version": program and cstr(program.modified),
		"currency": erpnext.get_company_currency(company),
		"worth": get_worth(program) if program else 0.0,
		"valid_months": get_months(program) if program else 0,
		"levels": describe_levels(program) if program else [],
		"show_gauge": not cint(settings.hide_gauge),
		"show_to_guests": bool(cint(settings.show_to_guests)),
		"account": program and program.expense_account,
		"accounts": [] if program and program.expense_account else get_accounts(company),
	}


def get_shop_program():
	"""The program of the shop; where none was chosen, the only one its company runs."""
	name = frappe.db.get_single_value(SETTINGS, "loyalty_program")
	if not name:
		running = [
			row.name
			for row in frappe.get_all(
				"Loyalty Program", {"company": get_cart_company()}, ["name", "to_date"], limit=20
			)
			if not is_over(row)
		]
		name = running[0] if len(running) == 1 else None
	return frappe.get_doc("Loyalty Program", name) if name else None


def is_over(program) -> bool:
	return bool(program.to_date) and getdate(program.to_date) < getdate(today())


def get_worth(program) -> float:
	return flt(flt(program.conversion_factor) * A_HUNDRED, 2)


def get_months(program) -> float:
	"""ERPNext counts days, 0 for ever: the nearest month, or tenths of one where it was not set here."""
	return flt(cint(program.expiry_duration) * MONTHS / DAYS, 1)


def get_accounts(company: str) -> list[dict]:
	"""Where the value of the points can be booked: an expense of the company."""
	usable = {"company": company, "is_group": 0, "disabled": 0, "root_type": "Expense"}
	fields = ["name", "account_name", "account_number"]
	return frappe.get_all("Account", usable, fields, order_by="account_number, name")


# The levels


def describe_levels(program) -> list[dict]:
	rules, customers = get_rules(program), count_customers(program)
	return [
		{
			"id": rule.name,
			"name": rule.tier_name,
			"color": metal,
			"from": flt(rule.min_spent) if index else 0.0,
			"points": get_points(rule),
			"customers": customers[rule.name],
		}
		for index, (rule, metal) in enumerate(zip(rules, get_metals(len(rules)), strict=True))
	]


def get_points(rule) -> float:
	"""What one unit of money earns: 1.5 for a point that costs 0.666666667."""
	return flt(1 / (flt(rule.collection_factor) or 1.0), 4)


def count_customers(program) -> Counter:
	"""The customers of the program at each of its levels, by what they spent (earning.py `get_spent`)."""
	entry, customer = frappe.qb.DocType("Loyalty Point Entry"), frappe.qb.DocType("Customer")
	spent = (
		frappe.qb.from_(entry)
		.inner_join(customer)
		.on(customer.name == entry.customer)
		.select(Sum(entry.purchase_amount).as_("spent"))
		.where((entry.loyalty_program == program.name) & (customer.loyalty_program == program.name))
		.where(Coalesce(entry.redeem_against, "") == "")
		.groupby(entry.customer)
	)
	if program.company:
		spent = spent.where(entry.company == program.company)
	rows = spent.run(as_dict=True)
	at = Counter(get_level(program, row.spent).name for row in rows)
	at[get_level(program, 0).name] += frappe.db.count("Customer", {"loyalty_program": program.name}) - len(
		rows
	)
	return at


def read_levels(levels: list) -> list[dict]:
	"""What the screen sent, checked: the first level is everybody's, each other one starts above the one before."""
	if not levels or not all(isinstance(level, dict) for level in levels):
		frappe.throw(_("A program needs one level at least."))
	if len(levels) > LEVELS_AT_MOST:
		frappe.throw(_("A program has {0} levels at most.").format(LEVELS_AT_MOST))
	read, names = [], set()
	for index, level in enumerate(levels):
		name = cstr(level.get("name")).strip()
		start, points = flt(level.get("from"), 2) if index else 0.0, flt(level.get("points"), 4)
		if not name:
			frappe.throw(_("Give each level a name."))
		if name.casefold() in names:
			frappe.throw(_("Two levels have the name {0}.").format(name))
		if index and start <= read[-1]["from"]:
			frappe.throw(_("{0} starts above {1}.").format(name, say_money(read[-1]["from"])))
		if not 0 < points <= POINTS_AT_MOST:
			frappe.throw(_("Say how many points {0} gives.").format(name))
		names.add(name.casefold())
		read.append({"id": level.get("id"), "name": name, "from": start, "points": points})
	return read


def set_levels(program, levels: list[dict]):
	"""A factor whose points did not change is kept as it is: 0.3333 point a franc is a point for 3 francs."""
	kept = {rule.name: rule for rule in program.collection_rules if rule.name}
	program.set("collection_rules", [])
	for index, level in enumerate(levels, 1):
		rule = program.append("collection_rules", kept.pop(level["id"], None) or {})
		if not rule.collection_factor or get_points(rule) != level["points"]:
			rule.collection_factor = flt(1 / level["points"], 9)
		rule.update({"idx": index, "tier_name": level["name"], "min_spent": level["from"]})
	single, several = "Single Tier Program", "Multiple Tier Program"
	program.loyalty_program_type = several if len(levels) > 1 else single


def preview_gauge(levels: list) -> dict | None:
	"""What a buyer on his way to the last level reads, with the levels as they are being written."""
	levels = read_levels(levels)
	if len(levels) < 2:
		return None
	rules = [
		frappe._dict(tier_name=level["name"], min_spent=level["from"], collection_factor=1 / level["points"])
		for level in levels
	]
	below, top = rules[-2].min_spent, rules[-1].min_spent
	spent = max(flt(below + (top - below) * 0.84, -1), below)
	return {
		"spent": say_money(spent),
		"standing": get_standing(frappe._dict(collection_rules=rules), spent),
	}


# What the merchant saves


def save_settings(values: dict) -> dict:
	settings = frappe.get_doc(SETTINGS)
	program = get_shop_program()
	if sent := OF_THE_PROGRAM & set(values):
		if not program and not cint(values.get("enabled")) and sent != {"enabled"}:
			frappe.throw(_("Switch the loyalty points on to save them."))
		# Sent back as it was read, the switch says nothing to a program the till alone credits with.
		same = program and bool(cint(values.get("enabled"))) == get_settings()["enabled"]
		if program or cint(values.get("enabled")):
			changes = {key: value for key, value in values.items() if not (same and key == "enabled")}
			program = write_program(program or start_program(values), changes, settings)
	if "enabled" in values:
		settings.enabled = cint(values["enabled"]) if program else 0
	if program:
		settings.loyalty_program = program.name
	if "show_gauge" in values:
		settings.hide_gauge = int(not cint(values["show_gauge"]))
	if "show_to_guests" in values:
		settings.show_to_guests = cint(values["show_to_guests"])
	settings.save()
	return get_settings()


def start_program(values: dict):
	"""The first program of a shop. Every customer is in it: he joins with his first purchase."""
	if not values.get("levels"):
		frappe.throw(_("A program needs one level at least."))
	company = get_cart_company()
	return frappe.get_doc(
		{
			"doctype": "Loyalty Program",
			"loyalty_program_name": get_free_name(_("Loyalty points")),
			"from_date": today(),
			"auto_opt_in": 1,
			"company": company,
			"cost_center": frappe.get_cached_value("Company", company, "cost_center"),
		}
	)


def get_free_name(name: str) -> str:
	taken = set(frappe.get_all("Loyalty Program", {"name": ["like", f"{name}%"]}, pluck="name"))
	return next(free for free in (name, *(f"{name} {n}" for n in range(2, 1000))) if free not in taken)


def write_program(program, values: dict, settings):
	if "levels" in values:
		# The levels are written as a whole: one added meanwhile, at the desk or in another window, would go with them.
		if program.modified and values.get("version") != cstr(program.modified):
			frappe.throw(
				_("The program was changed in the meantime. Reload the page, then change its levels.")
			)
		set_levels(program, read_levels(values["levels"]))
	if "worth" in values and flt(values["worth"], 2) != get_worth(program):
		program.conversion_factor = flt(flt(values["worth"], 2) / A_HUNDRED, 9)
	if "valid_months" in values and flt(values["valid_months"], 1) != get_months(program):
		program.expiry_duration = max(round(flt(values["valid_months"], 1) * DAYS / MONTHS), 0)
	if values.get("account"):
		if values["account"] not in {account["name"] for account in get_accounts(program.company)}:
			frappe.throw(_("Choose an expense account of the company."))
		program.expense_account = values["account"]
	if "enabled" in values:
		# Off, nobody earns, at the till either; what was earned stays. ERPNext reads the date alone.
		if not cint(values["enabled"]) and not is_over(program):
			settings.program_end, program.to_date = program.to_date, add_days(today(), -1)
		elif cint(values["enabled"]) and is_over(program):
			end, settings.program_end = settings.program_end, None
			program.to_date = end if end and getdate(end) >= getdate(today()) else None
	if flt(program.conversion_factor) <= 0:
		frappe.throw(_("Say what 100 points are worth."))
	if not program.expense_account:
		frappe.throw(_("Choose the account that bears the value of the points."))
	program.save(ignore_permissions=True)
	return program
