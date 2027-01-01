# //// Neoffice — added file (no upstream equivalent). What a payment method is offered to, costs and asks.
"""Each connector's settings carry its rules (note 116 § 2.3):

- the shops (the theme's Website Profile) and the customer groups it is offered to; nothing ticked means every one,
  except paying on an invoice, which is never public: then approved resellers only;
- a surcharge in percent of the total, worked out by the theme (neoffice_theme.payment_fee) on the cart, the order
  and the invoice, its VAT by the rates of the sale (LTVA art. 24);
- terms of its own, accepted before paying, and a minimum age;
- paying on an invoice only: the countries it is open to, and instalment plans (the old shop's invoice in several
  payments, note 116 lot 6): each plan carries a payment terms template, an amount range and a surcharge of its own,
  which replaces the method's while it is chosen.
"""

import frappe
from frappe import _
from frappe.query_builder.functions import Count
from frappe.utils.caching import request_cache
from frappe.utils.data import cint, cstr, flt, getdate

from commera import shop
from commera.checkout.charges import get_charge_amount, reindex_taxes
from commera.checkout.summary import get_charge_summary
from commera.commera_b2b.method_display import (
	NAME_FIELD,
	POSITION_FIELD,
	clean_name,
	get_first_name,
)
from commera.commera_b2b.offline import ACCOUNT, get_method_settings
from commera.commera_payment_gateways.connectors import (
	PROFILE_DOCTYPE,
	clear_available_payment_modes,
	get_available_payment_modes,
	get_connector_class,
)
from commera.platform.session import system_user_session

SHOPS_FIELD = "neo_shops"
GROUPS_FIELD = "neo_customer_groups"
FEE_FIELD = "neo_fee_percent"
TERMS_FIELD = "neo_terms"
MIN_AGE_FIELD = "neo_minimum_age"
FIRST_ORDER_FIELD = "neo_on_account_after_first_payment"
ACCOUNT_SETTINGS = "On Account Payment Settings"
PLANS_FIELD = "neo_installment_plans"
COUNTRIES_FIELD = "neo_allowed_countries"
# On the quotation and the order: the row of the plan the buyer chose.
PLAN_FIELD = "neo_installment_plan"
BIRTHDAY_FIELD = "birthday"
# The theme leaves a document without its payment fee when this is off.
THEME_FEE_FIELD = "apply_payment_fee"


def is_offered(quotation, method: str) -> bool:
	"""Whether the method's rules let this cart see it."""
	settings = get_method_settings(method)
	if not settings:
		return True
	shops = [row.website_profile for row in settings.get(SHOPS_FIELD) or []]
	if shops and get_shop(quotation) not in shops:
		return False
	if is_under_age(quotation, settings):
		return False
	groups = get_method_groups(settings)
	# A guest's cart names whoever typed that e-mail: it never proves the customer or their group.
	is_guest_cart = bool(quotation.get("custom_guest_cart_key"))
	if method == ACCOUNT:
		return (
			not is_guest_cart
			and is_country_allowed(quotation, settings)
			and may_pay_on_account(quotation, groups)
		)
	if not groups:
		return True
	return not is_guest_cart and bool(get_customer_lineage(quotation) & set(groups))


def has_rules(method: str) -> bool:
	"""Whether the method is kept for some shops, some customers or an age."""
	settings = get_method_settings(method)
	return bool(
		settings
		and (settings.get(SHOPS_FIELD) or get_method_groups(settings) or cint(settings.get(MIN_AGE_FIELD)))
	)


def get_shop(quotation) -> str | None:
	"""The Website Profile the cart was made on, else the one serving the request, else the default one."""
	current = getattr(frappe.local, "website_profile", None)
	return quotation.get(shop.STAMP_FIELD) or current or shop.get_default_name() or None


def get_method_groups(settings) -> list[str]:
	if rows := settings.get(GROUPS_FIELD):
		return [row.customer_group for row in rows]
	# The one group of the offline and gateway settings, until their screen offers several.
	group = settings.get("only_customer_group") or settings.get("custom_only_customer_group")
	return [group] if group else []


def get_billing_country(quotation) -> str | None:
	address = quotation.get("customer_address") or quotation.get("shipping_address_name")
	return (address and frappe.db.get_value("Address", address, "country")) or None


def is_country_allowed(quotation, settings) -> bool:
	"""Paying on an invoice is open to the countries listed, to every one when none is (the old shop's rule)."""
	countries = [row.country for row in settings.get(COUNTRIES_FIELD) or []]
	return not countries or get_billing_country(quotation) in countries


def get_customer(quotation) -> str | None:
	return quotation.get("party_name") if quotation.get("quotation_to") == "Customer" else None


def get_customer_lineage(quotation) -> set[str]:
	"""The buyer's customer group and every group above it."""
	customer = get_customer(quotation)
	return get_group_lineage(customer and frappe.db.get_value("Customer", customer, "customer_group"))


def get_group_lineage(group: str | None) -> set[str]:
	bounds = group and frappe.db.get_value("Customer Group", group, ["lft", "rgt"], as_dict=True)
	if not bounds:
		return set()
	return set(
		frappe.get_all(
			"Customer Group",
			filters={"lft": ("<=", bounds.lft), "rgt": (">=", bounds.rgt)},
			pluck="name",
		)
	)


def may_pay_on_account(quotation, groups: list[str]) -> bool:
	"""A reseller only: of a ticked group, or an approved one when none is ticked. A group whose first order is paid
	by transfer waits for one paid invoice of the customer, whatever else says yes."""
	customer = get_customer(quotation)
	if not customer:
		return False
	lineage = get_customer_lineage(quotation)
	if groups and not lineage & set(groups):
		return False
	if pays_first_order_by_transfer(lineage):
		return has_paid_invoice(customer, quotation.company)
	return bool(groups) or is_reseller(quotation)


def is_reseller(quotation) -> bool:
	"""An approved business account, or one not refused of a group the cart's shop for businesses admits."""
	customer = get_customer(quotation)
	if not customer:
		return False
	has_status = frappe.get_meta("Customer").has_field("commera_b2b_status")
	status = has_status and frappe.db.get_value("Customer", customer, "commera_b2b_status")
	if status in ("Approved", "Rejected"):
		return status == "Approved"
	groups = shop.get_reseller_groups(quotation.get(shop.STAMP_FIELD))
	return bool(groups and get_customer_lineage(quotation) & groups)


def pays_first_order_by_transfer(lineage: set[str]) -> bool:
	if not lineage or not frappe.get_meta("Customer Group").has_field(FIRST_ORDER_FIELD):
		return False
	return bool(frappe.db.exists("Customer Group", {"name": ("in", list(lineage)), FIRST_ORDER_FIELD: 1}))


def has_paid_invoice(customer: str, company: str) -> bool:
	return bool(
		frappe.db.exists(
			"Sales Invoice",
			{"customer": customer, "company": company, "docstatus": 1, "is_return": 0, "status": "Paid"},
		)
	)


# Age


def get_buyer_contact(quotation) -> str | None:
	# A guest's cart names whoever typed that e-mail: their stored birth date is neither read nor written.
	if quotation.get("custom_guest_cart_key"):
		return None
	if contact := quotation.get("contact_person"):
		return contact
	email = quotation.get("contact_email")
	return email and frappe.db.get_value("Contact Email", {"email_id": email}, "parent")


def get_buyer_age(quotation) -> int | None:
	contact = get_buyer_contact(quotation)
	if not contact or not frappe.get_meta("Contact").has_field(BIRTHDAY_FIELD):
		return None
	birthday = frappe.db.get_value("Contact", contact, BIRTHDAY_FIELD)
	return get_age(birthday) if birthday else None


def get_age(birthday) -> int:
	born, today = getdate(birthday), getdate()
	return today.year - born.year - ((today.month, today.day) < (born.month, born.day))


def is_company_buyer(quotation) -> bool:
	customer = get_customer(quotation)
	return bool(customer) and frappe.db.get_value("Customer", customer, "customer_type") == "Company"


def is_under_age(quotation, settings) -> bool:
	"""A company buyer has no age; an unknown age is asked at checkout (check_age)."""
	minimum = cint(settings.get(MIN_AGE_FIELD))
	if not minimum or is_company_buyer(quotation):
		return False
	age = get_buyer_age(quotation)
	return age is not None and age < minimum


def check_age(quotation, settings, birth_date: str | None):
	"""Before the order: a method with a minimum age takes a buyer whose age is known and enough."""
	minimum = cint(settings.get(MIN_AGE_FIELD))
	if not minimum or is_company_buyer(quotation):
		return
	age = get_buyer_age(quotation)
	if age is None and birth_date:
		age = get_age(birth_date)
		if contact := get_buyer_contact(quotation):
			frappe.db.set_value(
				"Contact", contact, BIRTHDAY_FIELD, getdate(birth_date), update_modified=False
			)
	if age is None or age < minimum:
		refuse(_("This payment method needs you to be at least {0} years old.").format(minimum), quotation)


# Terms


def check_method_terms(quotation, settings, accepted: bool):
	if settings.get(TERMS_FIELD) and not accepted:
		refuse(
			_("Please accept the terms of this payment method: {0}.").format(_(settings.get(TERMS_FIELD))),
			quotation,
		)


def check_method_conditions(
	quotation, method: str, birth_date: str | None = None, accepted_method_terms: bool = False
):
	if settings := get_method_settings(method):
		if method == ACCOUNT and not is_country_allowed(quotation, settings):
			refuse(_("This payment method is not available in your country."), quotation)
		check_age(quotation, settings, birth_date)
		check_method_terms(quotation, settings, accepted_method_terms)


def refuse(message: str, quotation):
	from commera.checkout.refusals import refuse_payment

	refuse_payment(message, quotation.name)


# Surcharge


def fee_engine():
	"""The theme's fee calculation (neoffice_theme.payment_fee), or None: without it a shop offers no surcharge."""
	try:
		from neoffice_theme import payment_fee
	except ImportError:
		return None
	installed = "neoffice_theme" in frappe.get_installed_apps()
	return payment_fee if installed and hasattr(payment_fee, "DOCUMENT_PERCENT_FIELD") else None


def get_fee_percent(method: str | None, quotation=None) -> float:
	"""The surcharge of a method, or of the plan the cart chose on it: a plan is a whole offer, its percentage
	replaces the method's even when it is nil."""
	if plan := get_chosen_plan(quotation, method):
		return flt(plan.fee_percent)
	settings = method and frappe.db.exists(PROFILE_DOCTYPE, method) and get_method_settings(method)
	return flt(settings.get(FEE_FIELD)) if settings else 0.0


def remove_method_fee(quotation) -> bool:
	"""The surcharge of an earlier choice goes: the cart's percentage and the rows added for it."""
	engine = fee_engine()
	if not engine or not flt(quotation.get(engine.DOCUMENT_PERCENT_FIELD)):
		return False
	quotation.set(engine.DOCUMENT_PERCENT_FIELD, 0)
	quotation.taxes = [row for row in quotation.taxes if not row.get("is_payment_fee")]
	reindex_taxes(quotation)
	quotation.calculate_taxes_and_totals()
	return True


def forget_method_fee(quotation):
	"""A revised quote is offered again: it starts without the surcharge its buyer's earlier choice left on it."""
	if remove_method_fee(quotation) and quotation.meta.has_field(THEME_FEE_FIELD):
		quotation.set(THEME_FEE_FIELD, 0)


def apply_method_fee(quotation, method: str | None) -> bool:
	"""Replace the cart's surcharge by the one of the chosen method. Whether the cart changed.

	The percentage travels on the document (quote, order, invoice) and the theme works the rows out, VAT by rate."""
	changed = remove_method_fee(quotation)
	percent = get_fee_percent(method, quotation)
	if percent <= 0:
		return changed
	engine = fee_engine()
	if not engine or not engine.fee_account(quotation.company):
		frappe.log_error(
			"Payment surcharge not charged",
			f"{method} has a surcharge of {percent}% that company {quotation.company} cannot book.",
		)
		return changed
	quotation.set(engine.DOCUMENT_PERCENT_FIELD, percent)
	if quotation.meta.has_field(THEME_FEE_FIELD):
		quotation.set(THEME_FEE_FIELD, 1)  # The buyer saw it: the order and its invoice carry it.
	# The buyer's own cart, elevated as save_cart_quotation does: a cart without VAT rows gets them from its
	# items, and a buyer may not read an Item.
	with system_user_session():
		engine.apply_payment_fee(quotation, force=True)
	return True


def price_with_method(quotation, method: str | None, plan=None):
	"""A copy of a document that is not re-priced itself (a sent quote), with the surcharge of `method`, or of the
	plan given."""
	priced = frappe.get_doc(quotation.as_dict())
	if plan is not None:
		priced.set(PLAN_FIELD, plan.name)
	apply_method_fee(priced, method)
	return priced


def carry_method_fee(quotation, priced) -> dict:
	"""A sent quote keeps its lines and totals: it carries the percentage, and its order gets the rows. Set in memory and
	returned to be written once no earlier payment can settle: one that does was charged with the former percentage."""
	engine = fee_engine()
	if not engine or not quotation.meta.has_field(engine.DOCUMENT_PERCENT_FIELD):
		return {}
	percent = flt(priced.get(engine.DOCUMENT_PERCENT_FIELD))
	if not percent and not flt(quotation.get(engine.DOCUMENT_PERCENT_FIELD)):
		return {}
	values = {engine.DOCUMENT_PERCENT_FIELD: percent}
	if quotation.meta.has_field(THEME_FEE_FIELD):
		values[THEME_FEE_FIELD] = cint(bool(percent))
	quotation.update(values)
	return values


def get_quote_total_with_fee(quotation) -> float:
	"""What a gateway must have charged for a sent quote: its total, plus the surcharge it carries."""
	engine = fee_engine()
	if not engine or not flt(quotation.get(engine.DOCUMENT_PERCENT_FIELD)):
		return get_charge_amount(quotation)
	priced = frappe.get_doc(quotation.as_dict())
	with system_user_session():
		engine.apply_payment_fee(priced, force=True)
	return get_charge_amount(priced)


def get_method_fee_summaries(quotation, total: float) -> dict[str, dict]:
	"""For the checkout page: what each method with a surcharge adds to `total`, priced on an unsaved copy."""
	from commera.commera_loyalty.buyer import get_state_at_checkout

	summaries = {}
	for method in get_available_payment_modes():
		if get_fee_percent(method) <= 0:
			continue
		priced = frappe.get_doc(quotation.as_dict())
		if apply_method_fee(priced, method):
			amount = get_charge_amount(priced)
			summaries[method] = {
				"amount": flt(amount - total, quotation.precision("grand_total")),
				"total": amount,
				"included_tax": get_charge_summary(priced)["tax_summary"]["included"],
				"loyalty": get_state_at_checkout(priced),
			}
	return summaries


# Instalment plans (paying on an invoice)


def get_plan_rows(settings) -> list:
	return list(settings.get(PLANS_FIELD) or []) if settings else []


def find_plan(settings, plan_id: str | None):
	return next((row for row in get_plan_rows(settings) if row.name == plan_id), None) if plan_id else None


def get_chosen_plan(quotation, method: str | None):
	"""The plan the cart or quote chose, when it still exists: only paying on an invoice has plans."""
	if method != ACCOUNT or not quotation or not quotation.get(PLAN_FIELD):
		return None
	return find_plan(get_method_settings(ACCOUNT), quotation.get(PLAN_FIELD))


def is_in_bounds(plan, amount: float) -> bool:
	minimum, maximum = flt(plan.minimum_amount), flt(plan.maximum_amount)
	return flt(amount, 2) >= minimum and (not maximum or flt(amount, 2) <= maximum)


def get_total_without_fee(quotation) -> float:
	"""What the goods and their taxes come to before any surcharge: the range of a plan is read on it, whatever the
	buyer chose before."""
	if not any(row.get("is_payment_fee") for row in quotation.get("taxes") or []):
		return get_charge_amount(quotation)
	priced = frappe.get_doc(quotation.as_dict())
	priced.taxes = [row for row in priced.taxes if not row.get("is_payment_fee")]
	reindex_taxes(priced)
	priced.calculate_taxes_and_totals()
	return get_charge_amount(priced)


def get_schedule(template: str, total: float) -> list[dict]:
	"""When each part falls due, the last part taking what rounding left."""
	terms = frappe.get_all(
		"Payment Terms Template Detail",
		filters={"parent": template},
		fields=[
			"payment_term",
			"description",
			"invoice_portion",
			"due_date_based_on",
			"credit_days",
			"credit_months",
		],
		order_by="idx",
	)
	schedule, left = [], flt(total, 2)
	for index, term in enumerate(terms):
		amount = left if index == len(terms) - 1 else flt(total * flt(term.invoice_portion) / 100, 2)
		left = flt(left - amount, 2)
		schedule.append({**term, "amount": amount})
	return schedule


def get_installment_plans(quotation) -> list[dict]:
	"""The plans this cart or quote may choose, with what each costs and when it falls due. Names and numbers only."""
	settings = get_method_settings(ACCOUNT)
	if not get_plan_rows(settings) or not is_offered(quotation, ACCOUNT):
		return []
	base = get_total_without_fee(quotation)
	plans = []
	for row in get_plan_rows(settings):
		if not is_in_bounds(row, base):
			continue
		total = get_charge_amount(price_with_method(quotation, ACCOUNT, row))
		plans.append(
			{
				"id": row.name,
				"title": row.title,
				"description": row.description or "",
				"minimum_amount": flt(row.minimum_amount),
				"maximum_amount": flt(row.maximum_amount),
				"fee_percent": flt(row.fee_percent),
				"fee_amount": flt(total - base, quotation.precision("grand_total")),
				"total": total,
				"schedule": get_schedule(row.payment_terms_template, total),
			}
		)
	return plans


def choose_installment_plan(quotation, method: str | None, plan_id: str | None):
	"""The plan the buyer picked for `method`, checked and kept on the cart or quote; none clears the earlier one."""
	row = check_installment_plan(quotation, method, plan_id)
	remember_installment_plan(quotation, row)
	return row


def check_installment_plan(quotation, method: str | None, plan_id: str | None):
	"""The plan the buyer picked for `method`, refused when it does not hold."""
	if not plan_id:
		return None
	if method != ACCOUNT:
		refuse(_("Instalments are for paying on an invoice."), quotation)
	row = find_plan(get_method_settings(ACCOUNT), plan_id)
	if not row:
		refuse(_("This installment plan does not exist any more. Choose another."), quotation)
	if not is_in_bounds(row, get_total_without_fee(quotation)):
		refuse(_("This installment plan does not apply to an order of this amount."), quotation)
	return row


def remember_installment_plan(quotation, row):
	value = row.name if row else ""
	if cstr(quotation.get(PLAN_FIELD)) == value:
		return
	if quotation.name and quotation.meta.has_field(PLAN_FIELD):
		frappe.db.set_value("Quotation", quotation.name, PLAN_FIELD, value, update_modified=False)
	quotation.set(PLAN_FIELD, value)


def check_plans(doc):
	"""validate of the settings of paying on an invoice: each plan is a complete offer."""
	titles = set()
	for row in doc.get(PLANS_FIELD) or []:
		title = cstr(row.get("title")).strip()
		if not title or title in titles:
			frappe.throw(_("Each installment plan needs a title of its own."))
		titles.add(title)
		if not row.get("payment_terms_template"):
			frappe.throw(_("The plan {0} needs payment terms.").format(title))
		minimum, maximum = flt(row.get("minimum_amount")), flt(row.get("maximum_amount"))
		if minimum < 0 or maximum < 0 or (maximum and minimum > maximum):
			frappe.throw(_("The amounts of the plan {0} do not make a range.").format(title))
		check_fee_percent(flt(row.get("fee_percent")))


# The merchant's screen: the rules alone, never a setting of the gateway.

# The rules a merchant may set, and the old single-group fields that a saved list replaces.
RULE_KEYS = ("name", "position", "shops", "customer_groups", "fee_percent", "terms", "minimum_age")
# Paying on an invoice alone: the plans and the countries it is open to.
ACCOUNT_RULE_KEYS = ("installment_plans", "allowed_countries")
PLAN_COLUMNS = (
	"title",
	"payment_terms_template",
	"minimum_amount",
	"maximum_amount",
	"fee_percent",
	"description",
)
SINGLE_GROUP_FIELDS = ("only_customer_group", "custom_only_customer_group")


def read_method_rules(settings_doctype: str) -> dict:
	"""What a method is offered to, costs and asks, and what there is to choose from. Names only."""
	settings = frappe.get_cached_doc(settings_doctype)
	rules = {
		"name": settings.get(NAME_FIELD) or "",
		"first_name": get_first_name(get_connector_class(settings_doctype).label),
		"position": cint(settings.get(POSITION_FIELD)),
		"shops": [row.website_profile for row in settings.get(SHOPS_FIELD) or []],
		"customer_groups": get_method_groups(settings),
		"fee_percent": flt(settings.get(FEE_FIELD)),
		"terms": settings.get(TERMS_FIELD) or "",
		"minimum_age": cint(settings.get(MIN_AGE_FIELD)),
		"surcharge_available": bool(fee_engine()),
		"options": {
			"shops": get_names("Website Profile") if frappe.db.exists("DocType", "Website Profile") else [],
			"customer_groups": get_names("Customer Group", {"parent_customer_group": ("!=", "")}),
			"terms": get_names("Terms and Conditions", {"selling": 1, "disabled": 0}),
			"customers": count_customers_by_group(),
			# The text itself is written in the ERP: the way there is shown to who may open it.
			"can_edit_terms": bool(frappe.has_permission("Terms and Conditions", ptype="write")),
		},
	}
	if settings_doctype == ACCOUNT_SETTINGS:
		rules["installment_plans"] = [
			{"id": row.name, **{column: row.get(column) for column in PLAN_COLUMNS}}
			for row in get_plan_rows(settings)
		]
		rules["allowed_countries"] = [row.country for row in settings.get(COUNTRIES_FIELD) or []]
		rules["options"]["payment_terms_templates"] = get_names("Payment Terms Template")
		rules["options"]["countries"] = get_names("Country")
	return rules


@request_cache
def count_customers_by_group() -> dict[str, int]:
	"""How many customers each group holds itself; a group without any is absent."""
	customer = frappe.qb.DocType("Customer")
	rows = (
		frappe.qb.from_(customer)
		.select(customer.customer_group, Count(customer.name))
		.where((customer.disabled == 0) & customer.customer_group.isnotnull())
		.groupby(customer.customer_group)
	).run()
	return {group: customers for group, customers in rows if group}


def get_names(doctype: str, filters: dict | None = None) -> list[str]:
	return frappe.get_all(doctype, filters=filters, pluck="name", order_by="name")


def write_method_rules(settings_doctype: str, rules: dict):
	"""Write the rules given and only those. The settings are not saved as a document: no key of the gateway is
	read or written, and its controller does not run."""
	keys = RULE_KEYS + (ACCOUNT_RULE_KEYS if settings_doctype == ACCOUNT_SETTINGS else ())
	if unknown := set(rules) - set(keys):
		frappe.throw(_("{0} has no field {1}").format(settings_doctype, ", ".join(sorted(unknown))))
	values = {}
	if "fee_percent" in rules:
		values[FEE_FIELD] = flt(rules["fee_percent"])
		validate_method_rules(frappe._dict(values))
	if "name" in rules:
		values[NAME_FIELD] = clean_name(rules["name"])
	if "position" in rules:
		values[POSITION_FIELD] = max(cint(rules["position"]), 0)
	if "terms" in rules:
		check_exist("Terms and Conditions", [rules["terms"]] if rules["terms"] else [])
		values[TERMS_FIELD] = rules["terms"] or None
	if "minimum_age" in rules:
		values[MIN_AGE_FIELD] = max(cint(rules["minimum_age"]), 0)
	if "shops" in rules:
		check_exist("Website Profile", rules["shops"] or [])
		replace_rows(settings_doctype, SHOPS_FIELD, "Commera Shop Link", "website_profile", rules["shops"])
	if "customer_groups" in rules:
		groups = rules["customer_groups"]
		check_exist("Customer Group", groups or [])
		replace_rows(settings_doctype, GROUPS_FIELD, "Commera Customer Group Link", "customer_group", groups)
		meta = frappe.get_meta(settings_doctype)
		values.update({field: None for field in SINGLE_GROUP_FIELDS if meta.has_field(field)})
	if "allowed_countries" in rules:
		check_exist("Country", rules["allowed_countries"] or [])
		replace_rows(
			settings_doctype, COUNTRIES_FIELD, "Commera Country Link", "country", rules["allowed_countries"]
		)
	if "installment_plans" in rules:
		replace_plans(settings_doctype, rules["installment_plans"] or [])
	for fieldname, value in values.items():
		frappe.db.set_single_value(settings_doctype, fieldname, value)
	frappe.clear_document_cache(settings_doctype, settings_doctype)
	if "position" in rules:
		clear_available_payment_modes()


def replace_plans(settings_doctype: str, plans: list[dict]):
	"""The plans as given. A plan keeps its identity (a cart may have chosen it) while its title stays."""
	check_plans(frappe._dict({PLANS_FIELD: plans}))
	check_exist("Payment Terms Template", [plan.get("payment_terms_template") for plan in plans])
	parent = {"parent": settings_doctype, "parenttype": settings_doctype, "parentfield": PLANS_FIELD}
	kept = {
		row.title: row.name
		for row in frappe.get_all("Commera Installment Plan", filters=parent, fields=["name", "title"])
	}
	frappe.db.delete("Commera Installment Plan", parent)
	for idx, plan in enumerate(plans, 1):
		title = cstr(plan.get("title")).strip()
		frappe.get_doc(
			{
				"doctype": "Commera Installment Plan",
				"name": kept.get(title) or frappe.generate_hash(length=10),
				"idx": idx,
				**parent,
				**{column: plan.get(column) for column in PLAN_COLUMNS},
				"title": title,
			}
		).db_insert()


def check_exist(doctype: str, names: list):
	for name in names:
		if not frappe.db.exists(doctype, name):
			raise frappe.DoesNotExistError(f"{doctype} {name}")


def replace_rows(settings_doctype: str, fieldname: str, child_doctype: str, key: str, values: list | None):
	parent = {"parent": settings_doctype, "parenttype": settings_doctype, "parentfield": fieldname}
	frappe.db.delete(child_doctype, parent)
	for idx, value in enumerate(dict.fromkeys(values or []), 1):
		frappe.get_doc({"doctype": child_doctype, "idx": idx, key: value, **parent}).db_insert()


# Settings


def validate_method_rules(doc, method=None):
	"""validate of every connector settings (hooks.py): a surcharge needs a sensible percentage and an account."""
	check_fee_percent(flt(doc.get(FEE_FIELD)))
	check_plans(doc)


def check_fee_percent(percent: float):
	if not percent:
		return
	if percent < 0 or percent > 100:
		frappe.throw(_("A surcharge is a percentage between 0 and 100."))
	engine = fee_engine()
	if not engine:
		frappe.throw(_("Surcharges are not available on this site."))
	company = frappe.db.get_single_value("Commera Settings", "company") or frappe.defaults.get_global_default(
		"company"
	)
	if company and not engine.fee_account(company):
		frappe.throw(_("Set the account of payment surcharges first: Company, Default accounts."))
